from __future__ import annotations

import base64
import hashlib
import io
import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import mutagen
from mutagen.asf import ASFByteArrayAttribute
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from PIL import Image

from .db import get_db_path

MAX_ARTWORK_DIM = 800
MAX_ARTWORK_BYTES = 500 * 1024  # 500 KB Control4 Media Graphics ceiling per image
DEFAULT_JPEG_QUALITY = 85

_MIME_TO_EXT: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
}


@dataclass(frozen=True)
class ArtworkInspection:
    has_artwork: bool
    width: Optional[int] = None
    height: Optional[int] = None
    size_bytes: int = 0
    mime: Optional[str] = None
    needs_optimization: bool = False


@dataclass(frozen=True)
class ArtworkOptimizationResult:
    optimized: bool
    backup_path: Optional[str] = None
    original_mime: Optional[str] = None
    original_bytes: int = 0
    new_bytes: int = 0
    original_dimensions: Optional[tuple[int, int]] = None
    new_dimensions: Optional[tuple[int, int]] = None
    skipped_reason: Optional[str] = None


def get_rollback_art_dir(backup_dir: Optional[Path] = None) -> Path:
    if backup_dir is not None:
        return backup_dir
    env_dir = os.environ.get("MUSIC_CURATOR_ROLLBACK_ART_DIR")
    if env_dir and env_dir.strip():
        return Path(env_dir.strip())
    db_path = get_db_path()
    if str(db_path) == ":memory:":
        return Path("/tmp/music_curator_rollback_art")
    return db_path.parent / "rollback_art"


def _ensure_within_dir(candidate: Path, base_dir: Path) -> Path:
    base_resolved = base_dir.resolve()
    cand_resolved = candidate.resolve()
    try:
        cand_resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise PermissionError(
            f"Artwork path {cand_resolved} escapes rollback directory {base_resolved}"
        ) from exc
    return cand_resolved


def _parse_asf_picture(raw: bytes) -> tuple[Optional[str], Optional[bytes]]:
    """Parse WM/Picture binary blob: 1-byte type, 4-byte size, UTF-16LE mime, UTF-16LE desc, image bytes."""
    if len(raw) < 9:
        return None, None
    try:
        _pic_type = raw[0]
        pic_size = struct.unpack("<I", raw[1:5])[0]
        offset = 5
        # Read null-terminated UTF-16LE MIME string
        mime_end = raw.find(b"\x00\x00", offset)
        if mime_end == -1:
            return None, None
        # Ensure even boundary for UTF-16LE
        if (mime_end - offset) % 2 != 0:
            mime_end += 1
        mime = raw[offset:mime_end].decode("utf-16-le", errors="ignore") or "image/jpeg"
        offset = mime_end + 2
        desc_end = raw.find(b"\x00\x00", offset)
        if desc_end == -1:
            return None, None
        if (desc_end - offset) % 2 != 0:
            desc_end += 1
        offset = desc_end + 2
        data = raw[offset : offset + pic_size] if pic_size > 0 else raw[offset:]
        return mime, data if data else None
    except Exception:
        return None, None


def _pack_asf_picture(image_bytes: bytes, mime: str = "image/jpeg", desc: str = "Cover") -> bytes:
    mime_encoded = mime.encode("utf-16-le") + b"\x00\x00"
    desc_encoded = desc.encode("utf-16-le") + b"\x00\x00"
    header = struct.pack("<BI", 3, len(image_bytes))
    return header + mime_encoded + desc_encoded + image_bytes


def extract_embedded_artwork(file_path: Path) -> tuple[Optional[bytes], Optional[str]]:
    """Extract primary embedded cover art bytes and MIME type across supported audio formats."""
    ext = file_path.suffix.lower()
    try:
        audio = mutagen.File(str(file_path), easy=False)
    except Exception:
        audio = None

    if audio is None:
        if ext in {".mp3", ".aac"}:
            try:
                id3 = ID3(str(file_path))
                apics = id3.getall("APIC")
                if apics:
                    pic = next((a for a in apics if getattr(a, "type", 3) == 3), apics[0])
                    return bytes(pic.data), str(getattr(pic, "mime", "image/jpeg") or "image/jpeg")
            except ID3NoHeaderError:
                return None, None
        return None, None

    # FLAC
    if isinstance(audio, FLAC) or ext == ".flac":
        pics = getattr(audio, "pictures", None) or []
        if pics:
            front = next((p for p in pics if getattr(p, "type", 3) == 3), pics[0])
            return bytes(front.data), str(front.mime or "image/jpeg")
        return None, None

    tags = getattr(audio, "tags", None)
    if tags is None:
        return None, None

    # MP3 / DSF / ID3-tagged AAC
    if ext in {".mp3", ".dsf", ".aac"} or hasattr(tags, "getall"):
        try:
            apics = tags.getall("APIC")
            if apics:
                pic = next((a for a in apics if getattr(a, "type", 3) == 3), apics[0])
                return bytes(pic.data), str(getattr(pic, "mime", "image/jpeg") or "image/jpeg")
        except Exception:
            pass
        return None, None

    # MP4 / M4A
    if isinstance(audio, MP4) or ext == ".m4a":
        covr = tags.get("covr")
        if covr:
            first = covr[0]
            mime = "image/png" if getattr(first, "imageformat", None) == MP4Cover.FORMAT_PNG else "image/jpeg"
            return bytes(first), mime
        return None, None

    # Ogg Vorbis / Opus (METADATA_BLOCK_PICTURE)
    if ext == ".ogg":
        raw_pics = tags.get("metadata_block_picture") or tags.get("METADATA_BLOCK_PICTURE")
        if raw_pics:
            try:
                pic = Picture(base64.b64decode(raw_pics[0]))
                return bytes(pic.data), str(pic.mime or "image/jpeg")
            except Exception:
                return None, None
        return None, None

    # WMA / ASF
    if ext == ".wma":
        wm_pics = tags.get("WM/Picture")
        if wm_pics:
            val = wm_pics[0]
            raw = bytes(val.value) if hasattr(val, "value") else bytes(val)
            mime, data = _parse_asf_picture(raw)
            if data:
                return data, mime or "image/jpeg"
        return None, None

    return None, None


def write_embedded_artwork(file_path: Path, image_bytes: bytes, mime: str = "image/jpeg") -> bool:
    """Replace embedded cover art in the audio file with the provided bytes and MIME type."""
    ext = file_path.suffix.lower()
    mime_clean = (mime or "image/jpeg").lower()

    with Image.open(io.BytesIO(image_bytes)) as img:
        width, height = img.size

    audio = mutagen.File(str(file_path), easy=False)

    # FLAC
    if isinstance(audio, FLAC) or ext == ".flac":
        flac_audio = audio if isinstance(audio, FLAC) else FLAC(str(file_path))
        flac_audio.clear_pictures()
        pic = Picture()
        pic.type = 3
        pic.mime = mime_clean
        pic.desc = "Front Cover"
        pic.width = width
        pic.height = height
        pic.depth = 24
        pic.data = image_bytes
        flac_audio.add_picture(pic)
        flac_audio.save()
        return True

    # MP3 / DSF / AAC (ID3v2)
    if ext in {".mp3", ".dsf", ".aac"} or (audio is not None and hasattr(getattr(audio, "tags", None), "getall")):
        if audio is None:
            try:
                id3 = ID3(str(file_path))
            except ID3NoHeaderError:
                id3 = ID3()
            id3.delall("APIC")
            id3.add(APIC(encoding=3, mime=mime_clean, type=3, desc="Front Cover", data=image_bytes))
            id3.save(str(file_path), v2_version=4)
            return True

        if audio.tags is None:
            audio.add_tags()
        audio.tags.delall("APIC")
        audio.tags.add(APIC(encoding=3, mime=mime_clean, type=3, desc="Front Cover", data=image_bytes))
        if ext == ".mp3":
            audio.save(v2_version=4)
        else:
            audio.save()
        return True

    # M4A / MP4
    if isinstance(audio, MP4) or ext == ".m4a":
        mp4_audio = audio if isinstance(audio, MP4) else MP4(str(file_path))
        if mp4_audio.tags is None:
            mp4_audio.add_tags()
        img_fmt = MP4Cover.FORMAT_PNG if "png" in mime_clean else MP4Cover.FORMAT_JPEG
        mp4_audio.tags["covr"] = [MP4Cover(image_bytes, imageformat=img_fmt)]
        mp4_audio.save()
        return True

    # Ogg
    if ext == ".ogg" and audio is not None:
        if audio.tags is None:
            audio.add_tags()
        pic = Picture()
        pic.type = 3
        pic.mime = mime_clean
        pic.desc = "Front Cover"
        pic.width = width
        pic.height = height
        pic.depth = 24
        pic.data = image_bytes
        encoded = base64.b64encode(pic.write()).decode("ascii")
        audio.tags["metadata_block_picture"] = [encoded]
        audio.save()
        return True

    # WMA / ASF
    if ext == ".wma" and audio is not None:
        if audio.tags is None:
            audio.add_tags()
        packed = _pack_asf_picture(image_bytes, mime=mime_clean)
        audio.tags["WM/Picture"] = [ASFByteArrayAttribute(packed)]
        audio.save()
        return True

    return False


def inspect_embedded_artwork(
    file_path: Path,
    *,
    max_dim: int = MAX_ARTWORK_DIM,
    max_bytes: int = MAX_ARTWORK_BYTES,
) -> ArtworkInspection:
    data, mime = extract_embedded_artwork(file_path)
    if not data:
        return ArtworkInspection(has_artwork=False)

    size_bytes = len(data)
    width: Optional[int] = None
    height: Optional[int] = None
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
    except Exception:
        return ArtworkInspection(
            has_artwork=True,
            size_bytes=size_bytes,
            mime=mime,
            needs_optimization=size_bytes > max_bytes,
        )

    needs_opt = (width > max_dim) or (height > max_dim) or (size_bytes > max_bytes)
    return ArtworkInspection(
        has_artwork=True,
        width=width,
        height=height,
        size_bytes=size_bytes,
        mime=mime,
        needs_optimization=needs_opt,
    )


def backup_artwork_bytes(
    raw_bytes: bytes,
    mime: Optional[str] = None,
    *,
    backup_dir: Optional[Path] = None,
) -> Path:
    """Persist original embedded artwork bytes into /data/rollback_art (content-addressed)."""
    target_dir = get_rollback_art_dir(backup_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(raw_bytes).hexdigest()
    ext = _MIME_TO_EXT.get((mime or "").lower(), ".bin")
    dest = _ensure_within_dir(target_dir / f"{digest}{ext}", target_dir)
    if not dest.exists():
        tmp_dest = target_dir / f".{digest}.{os.getpid()}.tmp"
        tmp_dest.write_bytes(raw_bytes)
        os.replace(tmp_dest, dest)
    return dest


def optimize_image_bytes(
    raw_bytes: bytes,
    *,
    max_dim: int = MAX_ARTWORK_DIM,
    max_bytes: int = MAX_ARTWORK_BYTES,
    quality: int = DEFAULT_JPEG_QUALITY,
) -> tuple[bytes, int, int]:
    """Resize and re-encode image to Control4-safe baseline JPEG (<= 800x800, <= 500 KB)."""
    with Image.open(io.BytesIO(raw_bytes)) as src_img:
        img = src_img.copy()

    # Flatten transparency onto white background for clean JPEG conversion
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[3])
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")

    if img.width > max_dim or img.height > max_dim:
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

    out_bytes = b""
    current_quality = max(55, min(95, quality))
    for attempt_q in (current_quality, 80, 75, 70, 65, 60):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=attempt_q, optimize=True, progressive=False)
        out_bytes = buf.getvalue()
        if len(out_bytes) <= max_bytes:
            break

    # Final safety guard if an unusually noisy image still exceeds max_bytes
    if len(out_bytes) > max_bytes and (img.width > 600 or img.height > 600):
        img.thumbnail((600, 600), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=75, optimize=True, progressive=False)
        out_bytes = buf.getvalue()

    return out_bytes, img.width, img.height


def optimize_embedded_artwork(
    file_path: Path,
    *,
    backup_dir: Optional[Path] = None,
    max_dim: int = MAX_ARTWORK_DIM,
    max_bytes: int = MAX_ARTWORK_BYTES,
    quality: int = DEFAULT_JPEG_QUALITY,
) -> ArtworkOptimizationResult:
    """
    Inspect embedded cover art. If it exceeds Control4's safe cap (800x800 or 500 KB),
    snapshot original bytes into /data/rollback_art first, then write the downscaled JPEG.
    """
    raw_bytes, mime = extract_embedded_artwork(file_path)
    if not raw_bytes:
        return ArtworkOptimizationResult(
            optimized=False,
            skipped_reason="No embedded cover art present",
        )

    orig_len = len(raw_bytes)
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            orig_w, orig_h = img.size
    except Exception as exc:
        return ArtworkOptimizationResult(
            optimized=False,
            original_mime=mime,
            original_bytes=orig_len,
            skipped_reason=f"Unreadable embedded image: {exc}",
        )

    if orig_w <= max_dim and orig_h <= max_dim and orig_len <= max_bytes:
        return ArtworkOptimizationResult(
            optimized=False,
            original_mime=mime,
            original_bytes=orig_len,
            new_bytes=orig_len,
            original_dimensions=(orig_w, orig_h),
            new_dimensions=(orig_w, orig_h),
            skipped_reason="Already within Control4 cover art ceiling",
        )

    # Mandatory snapshot before modifying embedded artwork
    backup_path = backup_artwork_bytes(raw_bytes, mime, backup_dir=backup_dir)
    optimized_bytes, new_w, new_h = optimize_image_bytes(
        raw_bytes,
        max_dim=max_dim,
        max_bytes=max_bytes,
        quality=quality,
    )

    wrote = write_embedded_artwork(file_path, optimized_bytes, mime="image/jpeg")
    if not wrote:
        return ArtworkOptimizationResult(
            optimized=False,
            backup_path=backup_path.as_posix(),
            original_mime=mime,
            original_bytes=orig_len,
            skipped_reason="Format does not support embedded artwork writing",
        )

    return ArtworkOptimizationResult(
        optimized=True,
        backup_path=backup_path.as_posix(),
        original_mime=mime or "image/jpeg",
        original_bytes=orig_len,
        new_bytes=len(optimized_bytes),
        original_dimensions=(orig_w, orig_h),
        new_dimensions=(new_w, new_h),
    )


def restore_embedded_artwork(
    file_path: Path,
    backup_path: str | Path,
    *,
    original_mime: Optional[str] = None,
    backup_dir: Optional[Path] = None,
) -> bool:
    """Restore exact original embedded artwork from its /data/rollback_art snapshot."""
    art_root = get_rollback_art_dir(backup_dir)
    resolved_backup = _ensure_within_dir(Path(backup_path), art_root)
    if not resolved_backup.is_file():
        raise FileNotFoundError(f"Artwork backup file missing: {resolved_backup}")
    raw_bytes = resolved_backup.read_bytes()
    mime = original_mime
    if not mime:
        ext = resolved_backup.suffix.lower()
        mime = "image/png" if ext == ".png" else "image/jpeg"
    return write_embedded_artwork(file_path, raw_bytes, mime=mime)
