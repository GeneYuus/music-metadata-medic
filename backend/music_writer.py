from __future__ import annotations

import base64
import hashlib
import logging
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

try:
    import mutagen  # type: ignore[import-not-found]
    from mutagen.asf import ASF, ASFUnicodeAttribute  # type: ignore[import-not-found]
    from mutagen.dsf import DSF  # type: ignore[import-not-found]
    from mutagen.flac import FLAC  # type: ignore[import-not-found]
    from mutagen.id3 import (  # type: ignore[import-not-found]
        ID3,
        ID3NoHeaderError,
        TALB,
        TDRC,
        TIT2,
        TPE1,
        TPE2,
        TPOS,
        TRCK,
        TXXX,
        TYER,
    )
    from mutagen.mp4 import MP4, MP4FreeForm  # type: ignore[import-not-found]

    HAS_MUTAGEN = True
except ImportError:  # pragma: no cover - stdlib-only environment fallback
    mutagen = None  # type: ignore[assignment]
    ASF = None  # type: ignore[assignment]
    ASFUnicodeAttribute = None  # type: ignore[assignment]
    DSF = None  # type: ignore[assignment]
    FLAC = None  # type: ignore[assignment]
    ID3 = None  # type: ignore[assignment]
    ID3NoHeaderError = Exception  # type: ignore[assignment]
    TALB = TDRC = TIT2 = TPE1 = TPE2 = TPOS = TRCK = TXXX = TYER = None  # type: ignore[assignment]
    MP4 = MP4FreeForm = None  # type: ignore[assignment]
    HAS_MUTAGEN = False

from .scanner import SUPPORTED_EXTENSIONS

logger = logging.getLogger("media_medic.music_writer")

TagWriteStatus = Literal[
    "ok",
    "skipped_appledouble",
    "skipped_format_mismatch",
    "skipped_unsupported",
    "error",
]

# Maximum tag-header blob size (256 KB) cached for byte-exact rollback without bloating SQLite
MAX_HEADER_SNAPSHOT_BYTES = 256 * 1024

# Stale MusicBrainz release/album-artist identifiers stripped when album or album_artist changes
VORBIS_MB_STRIP_KEYS: frozenset[str] = frozenset(
    {
        "musicbrainz_albumid",
        "musicbrainz_releasegroupid",
        "musicbrainz_albumartistid",
    }
)

ID3_MB_STRIP_DESCS: frozenset[str] = frozenset(
    {
        "musicbrainz album id",
        "musicbrainz release group id",
        "musicbrainz album artist id",
        "musicbrainz_albumid",
        "musicbrainz_releasegroupid",
        "musicbrainz_albumartistid",
    }
)

MP4_MB_STRIP_KEYS: frozenset[str] = frozenset(
    {
        "----:com.apple.itunes:musicbrainz album id",
        "----:com.apple.itunes:musicbrainz release group id",
        "----:com.apple.itunes:musicbrainz album artist id",
        "----:com.apple.itunes:musicbrainz_albumid",
        "----:com.apple.itunes:musicbrainz_releasegroupid",
        "----:com.apple.itunes:musicbrainz_albumartistid",
    }
)

ASF_MB_STRIP_KEYS: frozenset[str] = frozenset(
    {
        "musicbrainz/album id",
        "musicbrainz/release group id",
        "musicbrainz/album artist id",
        "musicbrainz_albumid",
        "musicbrainz_releasegroupid",
        "musicbrainz_albumartistid",
    }
)

# Extension -> acceptable detected magic container types
_EXPECTED_MAGIC_BY_EXT: dict[str, frozenset[str]] = {
    ".flac": frozenset({"flac"}),
    ".mp3": frozenset({"mp3"}),
    ".m4a": frozenset({"m4a"}),
    ".mp4": frozenset({"m4a"}),
    ".aac": frozenset({"aac", "mp3", "m4a"}),
    ".ogg": frozenset({"ogg"}),
    ".wma": frozenset({"wma"}),
    ".dsf": frozenset({"dsf"}),
    ".wav": frozenset({"riff"}),
}

_ASF_GUID = b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c"


@dataclass
class TagWriteResult:
    path: str
    status: TagWriteStatus
    format_detected: Optional[str] = None
    extension: str = ""
    written_fields: dict[str, Any] = field(default_factory=dict)
    stripped_mb_ids: dict[str, list[str]] = field(default_factory=dict)
    id3_version: Optional[str] = None
    warning_code: Optional[str] = None
    message: Optional[str] = None
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "status": self.status,
            "ok": self.ok,
            "format_detected": self.format_detected,
            "extension": self.extension,
            "written_fields": self.written_fields,
            "stripped_mb_ids": self.stripped_mb_ids,
            "id3_version": self.id3_version,
            "warning_code": self.warning_code,
            "message": self.message,
            "error": self.error,
        }


def is_appledouble_path(file_path: Path | str) -> bool:
    name = Path(file_path).name
    return name.startswith("._") or name in {".DS_Store", "Thumbs.db", "desktop.ini"}


def detect_magic_container(file_path: Path | str) -> Optional[str]:
    """
    Inspect leading magic bytes before opening with mutagen to guard against
    misnamed containers (e.g. M4A/MP4 saved with an .mp3 extension).
    """
    p = Path(file_path)
    try:
        with p.open("rb") as fh:
            header = fh.read(32)
    except OSError:
        return None

    if len(header) < 4:
        return None

    if header.startswith(b"fLaC"):
        return "flac"
    if header.startswith(b"ID3"):
        return "mp3"
    if len(header) >= 8 and header[4:8] == b"ftyp":
        return "m4a"
    if header.startswith(b"OggS"):
        return "ogg"
    if header.startswith(b"RIFF"):
        return "riff"
    if header.startswith(b"DSD "):
        return "dsf"
    if len(header) >= 16 and header[:16] == _ASF_GUID:
        return "wma"
    # Raw MPEG / ADTS frame sync (0xFF 0xFB, 0xFF 0xFA, 0xFF 0xF3, 0xFF 0xF2, 0xFF 0xF1, 0xFF 0xF9)
    if header[0] == 0xFF and (header[1] & 0xE0) == 0xE0:
        layer_bits = (header[1] >> 1) & 0x03
        if layer_bits == 0:
            return "aac"
        return "mp3"

    return None


def _is_format_mismatch(ext: str, detected: Optional[str]) -> bool:
    if detected is None:
        return False
    expected = _EXPECTED_MAGIC_BY_EXT.get(ext.lower())
    if expected is None:
        return False
    return detected not in expected


def _should_strip_mb_ids(tags: dict[str, Any], strip_mb_ids: bool) -> bool:
    if not strip_mb_ids:
        return False
    return "album" in tags or "album_artist" in tags


def _clean_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _parse_int_prefix(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    s = str(value).strip()
    if not s:
        return None
    head = s.split("/", 1)[0].strip()
    try:
        return int(head)
    except ValueError:
        return None


def _format_part_string(num: Any, total: Any = None) -> Optional[str]:
    if num is None:
        return None
    s_num = str(num).strip()
    if not s_num:
        return None
    if "/" in s_num:
        return s_num
    if total is not None and str(total).strip():
        return f"{s_num}/{str(total).strip()}"
    return s_num


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    tmp_path = target.parent / f".{target.name}.{os.getpid()}.mmtmp"
    try:
        with tmp_path.open("wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp_path), str(target))
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


# ---------------------------------------------------------------------------
# Pure-Python ID3v2.3 & FLAC VorbisComment codecs (for header snapshots and
# stdlib-only test environments without mutagen installed)
# ---------------------------------------------------------------------------


def _decode_synchsafe(raw: bytes) -> int:
    return ((raw[0] & 0x7F) << 21) | ((raw[1] & 0x7F) << 14) | ((raw[2] & 0x7F) << 7) | (raw[3] & 0x7F)


def _encode_synchsafe(size: int) -> bytes:
    return bytes(
        [
            (size >> 21) & 0x7F,
            (size >> 14) & 0x7F,
            (size >> 7) & 0x7F,
            size & 0x7F,
        ]
    )


def _split_mp3_id3_header(raw: bytes) -> tuple[bytes, bytes, Optional[str]]:
    if len(raw) >= 10 and raw[:3] == b"ID3":
        major = raw[3]
        minor = raw[4]
        body_size = _decode_synchsafe(raw[6:10])
        total_header = min(len(raw), 10 + body_size)
        return raw[:total_header], raw[total_header:], f"2.{major}" if minor == 0 else f"2.{major}.{minor}"
    return b"", raw, None


def _decode_id3_text_bytes(encoding: int, data: bytes) -> str:
    if encoding == 0:
        return data.split(b"\x00", 1)[0].decode("latin-1", errors="replace").strip()
    if encoding == 1:
        # UTF-16 with BOM
        raw_str = data.decode("utf-16", errors="replace")
        return raw_str.split("\x00", 1)[0].strip()
    if encoding == 2:
        raw_str = data.decode("utf-16-be", errors="replace")
        return raw_str.split("\x00", 1)[0].strip()
    return data.split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()


def _decode_id3_txxx_bytes(encoding: int, data: bytes) -> tuple[str, str]:
    if encoding in {1, 2}:
        codec = "utf-16" if encoding == 1 else "utf-16-be"
        # Split on double null aligned to 2 bytes
        sep = -1
        for i in range(0, len(data) - 1, 2):
            if data[i : i + 2] == b"\x00\x00":
                sep = i
                break
        if sep >= 0:
            desc = data[:sep].decode(codec, errors="replace").strip("\x00").strip()
            val = data[sep + 2 :].decode(codec, errors="replace").strip("\x00").strip()
            return desc, val
        return data.decode(codec, errors="replace").strip("\x00").strip(), ""
    codec = "latin-1" if encoding == 0 else "utf-8"
    parts = data.split(b"\x00", 1)
    desc = parts[0].decode(codec, errors="replace").strip()
    val = parts[1].split(b"\x00", 1)[0].decode(codec, errors="replace").strip() if len(parts) > 1 else ""
    return desc, val


def _parse_id3_frames_stdlib(header: bytes) -> dict[str, list[str]]:
    frames: dict[str, list[str]] = {}
    if len(header) < 10 or header[:3] != b"ID3":
        return frames
    major = header[3]
    pos = 10
    end = len(header)
    while pos + 10 <= end:
        fid_bytes = header[pos : pos + 4]
        if fid_bytes == b"\x00\x00\x00\x00" or not all(32 <= b < 127 for b in fid_bytes):
            break
        fid = fid_bytes.decode("ascii", errors="replace")
        if major == 4:
            fsize = _decode_synchsafe(header[pos + 4 : pos + 8])
        else:
            fsize = struct.unpack(">I", header[pos + 4 : pos + 8])[0]
        pos += 10
        if fsize <= 0 or pos + fsize > end:
            break
        body = header[pos : pos + fsize]
        pos += fsize
        if fid == "TXXX" and len(body) >= 1:
            desc, val = _decode_id3_txxx_bytes(body[0], body[1:])
            key = f"TXXX:{desc}"
            frames.setdefault(key, []).append(val)
        elif fid.startswith("T") and len(body) >= 1:
            val = _decode_id3_text_bytes(body[0], body[1:])
            frames.setdefault(fid, []).append(val)
    return frames


def _encode_id3v23_text_frame(frame_id: str, text: str) -> bytes:
    try:
        encoded = text.encode("latin-1")
        body = b"\x00" + encoded
    except UnicodeEncodeError:
        body = b"\x01" + text.encode("utf-16")
    return frame_id.encode("ascii") + struct.pack(">I", len(body)) + b"\x00\x00" + body


def _encode_id3v23_txxx_frame(desc: str, value: str) -> bytes:
    try:
        body = b"\x00" + desc.encode("latin-1") + b"\x00" + value.encode("latin-1")
    except UnicodeEncodeError:
        body = b"\x01" + desc.encode("utf-16") + b"\x00\x00" + value.encode("utf-16")
    return b"TXXX" + struct.pack(">I", len(body)) + b"\x00\x00" + body


def _build_id3v23_header_bytes(frames: dict[str, list[str]]) -> bytes:
    chunks: list[bytes] = []
    for key, values in frames.items():
        if not values:
            continue
        if key.startswith("TXXX:"):
            desc = key[5:]
            for v in values:
                chunks.append(_encode_id3v23_txxx_frame(desc, str(v)))
        elif len(key) == 4 and key.startswith("T"):
            chunks.append(_encode_id3v23_text_frame(key, str(values[0])))
    body = b"".join(chunks)
    if not body:
        return b""
    return b"ID3" + bytes([3, 0, 0]) + _encode_synchsafe(len(body)) + body


def _split_flac_blocks(raw: bytes) -> tuple[list[tuple[int, bytes]], bytes]:
    if len(raw) < 8 or raw[:4] != b"fLaC":
        raise ValueError("Invalid FLAC stream header")
    pos = 4
    blocks: list[tuple[int, bytes]] = []
    while pos + 4 <= len(raw):
        hdr = raw[pos]
        is_last = bool(hdr & 0x80)
        btype = hdr & 0x7F
        blen = (raw[pos + 1] << 16) | (raw[pos + 2] << 8) | raw[pos + 3]
        pos += 4
        if pos + blen > len(raw):
            raise ValueError("Truncated FLAC metadata block")
        blocks.append((btype, raw[pos : pos + blen]))
        pos += blen
        if is_last:
            break
    return blocks, raw[pos:]


def _parse_vorbis_comment_block(block_data: bytes) -> tuple[str, list[tuple[str, str]]]:
    if len(block_data) < 8:
        return "media-medic", []
    vlen = struct.unpack("<I", block_data[0:4])[0]
    pos = 4
    vendor = block_data[pos : pos + vlen].decode("utf-8", errors="replace")
    pos += vlen
    if pos + 4 > len(block_data):
        return vendor, []
    count = struct.unpack("<I", block_data[pos : pos + 4])[0]
    pos += 4
    comments: list[tuple[str, str]] = []
    for _ in range(count):
        if pos + 4 > len(block_data):
            break
        clen = struct.unpack("<I", block_data[pos : pos + 4])[0]
        pos += 4
        raw_entry = block_data[pos : pos + clen].decode("utf-8", errors="replace")
        pos += clen
        if "=" in raw_entry:
            k, v = raw_entry.split("=", 1)
            comments.append((k, v))
    return vendor, comments


def _encode_vorbis_comment_block(vendor: str, comments: list[tuple[str, str]]) -> bytes:
    vbytes = vendor.encode("utf-8")
    out = bytearray()
    out.extend(struct.pack("<I", len(vbytes)))
    out.extend(vbytes)
    out.extend(struct.pack("<I", len(comments)))
    for k, v in comments:
        entry = f"{k}={v}".encode("utf-8")
        out.extend(struct.pack("<I", len(entry)))
        out.extend(entry)
    return bytes(out)


def _assemble_flac_bytes(blocks: list[tuple[int, bytes]], audio_frames: bytes) -> bytes:
    out = bytearray(b"fLaC")
    last_idx = len(blocks) - 1
    for idx, (btype, bdata) in enumerate(blocks):
        hdr = (0x80 if idx == last_idx else 0x00) | (btype & 0x7F)
        blen = len(bdata)
        out.append(hdr)
        out.extend(bytes([(blen >> 16) & 0xFF, (blen >> 8) & 0xFF, blen & 0xFF]))
        out.extend(bdata)
    out.extend(audio_frames)
    return bytes(out)


# ---------------------------------------------------------------------------
# Mutagen & Stdlib Multi-Format Tag Helpers
# ---------------------------------------------------------------------------


def _set_or_del_vorbis_upper(tags: Any, upper_key: str, value: Optional[str]) -> None:
    target_lower = upper_key.lower()
    for existing in list(tags.keys()):
        if str(existing).lower() == target_lower:
            del tags[existing]
    cleaned = _clean_text(value)
    if cleaned is not None:
        tags[upper_key] = [cleaned]


def _strip_vorbis_mb_ids(tags: Any) -> dict[str, list[str]]:
    stripped: dict[str, list[str]] = {}
    for key in list(tags.keys()):
        if str(key).lower() in VORBIS_MB_STRIP_KEYS:
            val = tags.get(key)
            vals = [str(v) for v in val] if isinstance(val, list) else ([str(val)] if val is not None else [])
            stripped[str(key)] = vals
            del tags[key]
    return stripped


def _set_or_del_id3_text(tags: Any, frame_id: str, frame_cls: Any, value: Optional[str]) -> None:
    tags.delall(frame_id)
    cleaned = _clean_text(value)
    if cleaned is not None:
        # Encoding 3 (UTF-8) is cleanly downgraded to UTF-16 by mutagen when saving v2_version=3
        tags.add(frame_cls(encoding=3, text=[cleaned]))


def _strip_id3_mb_ids(tags: Any) -> dict[str, list[str]]:
    stripped: dict[str, list[str]] = {}
    for key in list(tags.keys()):
        key_str = str(key)
        if key_str.upper().startswith("TXXX:"):
            desc = key_str.split(":", 1)[1].strip().lower()
            if desc in ID3_MB_STRIP_DESCS:
                frame = tags.get(key)
                text_attr = getattr(frame, "text", None)
                vals = [str(v) for v in text_attr] if isinstance(text_attr, list) else ([str(text_attr)] if text_attr is not None else [])
                stripped[key_str] = vals
                del tags[key]
    return stripped


def _write_id3_fields_mutagen(
    tags: Any,
    fields: dict[str, Any],
    *,
    strip_mb_ids: bool,
) -> dict[str, list[str]]:
    stripped: dict[str, list[str]] = {}
    if _should_strip_mb_ids(fields, strip_mb_ids):
        stripped = _strip_id3_mb_ids(tags)

    if "artist" in fields:
        _set_or_del_id3_text(tags, "TPE1", TPE1, _clean_text(fields["artist"]))
    if "album_artist" in fields:
        for k in [k for k in list(tags.keys()) if str(k).lower() in {"txxx:albumartist", "txxx:album_artist"}]:
            del tags[k]
        _set_or_del_id3_text(tags, "TPE2", TPE2, _clean_text(fields["album_artist"]))
    if "album" in fields:
        _set_or_del_id3_text(tags, "TALB", TALB, _clean_text(fields["album"]))
    if "title" in fields:
        _set_or_del_id3_text(tags, "TIT2", TIT2, _clean_text(fields["title"]))
    if "track_no" in fields:
        trck = _format_part_string(fields["track_no"], fields.get("track_total"))
        _set_or_del_id3_text(tags, "TRCK", TRCK, trck)
    if "disc_no" in fields:
        tpos = _format_part_string(fields["disc_no"], fields.get("disc_total"))
        _set_or_del_id3_text(tags, "TPOS", TPOS, tpos)
    if "year" in fields:
        yr = _clean_text(fields["year"])
        tags.delall("TDRC")
        tags.delall("TYER")
        if yr is not None:
            tags.add(TYER(encoding=3, text=[yr[:4]]))
            tags.add(TDRC(encoding=3, text=[yr]))
    return stripped


def _strip_mp4_mb_ids(tags: Any) -> dict[str, list[str]]:
    stripped: dict[str, list[str]] = {}
    for key in list(tags.keys()):
        key_str = str(key)
        if key_str.lower() in MP4_MB_STRIP_KEYS:
            val = tags.get(key)
            vals: list[str] = []
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, (bytes, bytearray)):
                        vals.append(bytes(item).decode("utf-8", errors="replace"))
                    else:
                        vals.append(str(item))
            elif val is not None:
                vals.append(str(val))
            stripped[key_str] = vals
            del tags[key]
    return stripped


def _strip_asf_mb_ids(tags: Any) -> dict[str, list[str]]:
    stripped: dict[str, list[str]] = {}
    for key in list(tags.keys()):
        if str(key).lower() in ASF_MB_STRIP_KEYS:
            val = tags.get(key)
            vals = val if isinstance(val, list) else [val]
            stripped[str(key)] = [str(getattr(v, "value", v)) for v in vals if v is not None]
            del tags[key]
    return stripped


def _write_mp3_stdlib(
    file_path: Path,
    fields: dict[str, Any],
    *,
    strip_mb_ids: bool,
) -> tuple[dict[str, list[str]], str]:
    raw = file_path.read_bytes()
    header, audio_payload, _ = _split_mp3_id3_header(raw)
    frames = _parse_id3_frames_stdlib(header)

    stripped: dict[str, list[str]] = {}
    if _should_strip_mb_ids(fields, strip_mb_ids):
        for key in list(frames.keys()):
            if key.upper().startswith("TXXX:"):
                desc = key.split(":", 1)[1].strip().lower()
                if desc in ID3_MB_STRIP_DESCS:
                    stripped[key] = list(frames[key])
                    del frames[key]

    def _set(fid: str, val: Optional[str]) -> None:
        if val is None:
            frames.pop(fid, None)
        else:
            frames[fid] = [val]

    if "artist" in fields:
        _set("TPE1", _clean_text(fields["artist"]))
    if "album_artist" in fields:
        for k in [k for k in list(frames.keys()) if k.lower() in {"txxx:albumartist", "txxx:album_artist"}]:
            del frames[k]
        _set("TPE2", _clean_text(fields["album_artist"]))
    if "album" in fields:
        _set("TALB", _clean_text(fields["album"]))
    if "title" in fields:
        _set("TIT2", _clean_text(fields["title"]))
    if "track_no" in fields:
        _set("TRCK", _format_part_string(fields["track_no"], fields.get("track_total")))
    if "disc_no" in fields:
        _set("TPOS", _format_part_string(fields["disc_no"], fields.get("disc_total")))
    if "year" in fields:
        yr = _clean_text(fields["year"])
        frames.pop("TDRC", None)
        _set("TYER", yr[:4] if yr else None)

    new_header = _build_id3v23_header_bytes(frames)
    _atomic_write_bytes(file_path, new_header + audio_payload)
    return stripped, "2.3"


def _write_flac_stdlib(
    file_path: Path,
    fields: dict[str, Any],
    *,
    strip_mb_ids: bool,
) -> dict[str, list[str]]:
    raw = file_path.read_bytes()
    blocks, audio_frames = _split_flac_blocks(raw)

    vendor = "media-medic"
    comments: list[tuple[str, str]] = []
    vc_idx: Optional[int] = None
    for idx, (btype, bdata) in enumerate(blocks):
        if btype == 4:
            vendor, comments = _parse_vorbis_comment_block(bdata)
            vc_idx = idx
            break

    stripped: dict[str, list[str]] = {}
    if _should_strip_mb_ids(fields, strip_mb_ids):
        kept: list[tuple[str, str]] = []
        for k, v in comments:
            if k.lower() in VORBIS_MB_STRIP_KEYS:
                stripped.setdefault(k, []).append(v)
            else:
                kept.append((k, v))
        comments = kept

    def _set_vorbis(upper_key: str, value: Optional[str], extra_drop: frozenset[str] = frozenset()) -> None:
        nonlocal comments
        drop = {upper_key.lower()} | {d.lower() for d in extra_drop}
        comments = [(k, v) for k, v in comments if k.lower() not in drop]
        cleaned = _clean_text(value)
        if cleaned is not None:
            comments.append((upper_key, cleaned))

    if "artist" in fields:
        _set_vorbis("ARTIST", _clean_text(fields["artist"]))
    if "album_artist" in fields:
        _set_vorbis(
            "ALBUMARTIST",
            _clean_text(fields["album_artist"]),
            extra_drop=frozenset({"album_artist", "album artist"}),
        )
    if "album" in fields:
        _set_vorbis("ALBUM", _clean_text(fields["album"]))
    if "title" in fields:
        _set_vorbis("TITLE", _clean_text(fields["title"]))
    if "track_no" in fields:
        _set_vorbis("TRACKNUMBER", _format_part_string(fields["track_no"], fields.get("track_total")))
    if "disc_no" in fields:
        _set_vorbis("DISCNUMBER", _format_part_string(fields["disc_no"], fields.get("disc_total")))
    if "year" in fields:
        _set_vorbis("DATE", _clean_text(fields["year"]))

    new_vc = _encode_vorbis_comment_block(vendor, comments)
    if vc_idx is not None:
        blocks[vc_idx] = (4, new_vc)
    else:
        blocks.append((4, new_vc))

    _atomic_write_bytes(file_path, _assemble_flac_bytes(blocks, audio_frames))
    return stripped


# ---------------------------------------------------------------------------
# Public Pass 3 Contract: write_audio_tags + Snapshot & Exact Rollback Restore
# ---------------------------------------------------------------------------


def write_audio_tags(
    file_path: Path | str,
    tags: dict[str, Any],
    *,
    strip_mb_ids: bool = True,
) -> TagWriteResult:
    """
    Safe Multi-Format Tag Writer (MM Pass 3):
      - Always coerces `file_path = Path(file_path)` on entry.
      - Rejects `._*` AppleDouble files immediately with `status="skipped_appledouble"`.
      - Inspects leading magic bytes before opening with mutagen; skips & logs
        `FORMAT_MISMATCH` without modifying misnamed containers (e.g. M4A-as-MP3).
      - Saves MP3s strictly as ID3v2.3 (`v2_version=3`) for Control4 SMB compatibility.
      - Writes uppercase canonical VorbisComment keys for FLAC/Ogg and MP4 atoms for M4A.
      - Strips stale MusicBrainz Album / Release Group / Album Artist IDs whenever
        `album` or `album_artist` is modified (`strip_mb_ids=True`).
    """
    p = Path(file_path)
    ext = p.suffix.lower()

    if is_appledouble_path(p):
        return TagWriteResult(
            path=p.as_posix(),
            status="skipped_appledouble",
            extension=ext,
            message="Skipped macOS AppleDouble/metadata sidecar file",
        )

    if ext not in SUPPORTED_EXTENSIONS:
        return TagWriteResult(
            path=p.as_posix(),
            status="skipped_unsupported",
            extension=ext,
            message=f"Unsupported audio format for tag writing: {ext or '(none)'}",
        )

    if not p.is_file():
        return TagWriteResult(
            path=p.as_posix(),
            status="error",
            extension=ext,
            error=f"Audio file not found on disk: {p}",
        )

    detected = detect_magic_container(p)
    if _is_format_mismatch(ext, detected):
        logger.warning(
            "FORMAT_MISMATCH: skipping tag write for %s (extension=%s, magic=%s)",
            p.as_posix(),
            ext,
            detected,
        )
        return TagWriteResult(
            path=p.as_posix(),
            status="skipped_format_mismatch",
            format_detected=detected,
            extension=ext,
            warning_code="FORMAT_MISMATCH",
            message=(
                f"FORMAT_MISMATCH: file extension '{ext}' conflicts with detected "
                f"container header '{detected}'; skipped safely without modification."
            ),
        )

    fields = dict(tags or {})
    stripped_mb: dict[str, list[str]] = {}
    id3_version: Optional[str] = None

    try:
        if not HAS_MUTAGEN:
            if ext == ".mp3":
                stripped_mb, id3_version = _write_mp3_stdlib(
                    p, fields, strip_mb_ids=strip_mb_ids
                )
            elif ext == ".flac":
                stripped_mb = _write_flac_stdlib(
                    p, fields, strip_mb_ids=strip_mb_ids
                )
            else:
                return TagWriteResult(
                    path=p.as_posix(),
                    status="error",
                    format_detected=detected,
                    extension=ext,
                    error=f"mutagen is required to write {ext} tags in this runtime",
                )
            return TagWriteResult(
                path=p.as_posix(),
                status="ok",
                format_detected=detected or ext.lstrip("."),
                extension=ext,
                written_fields=fields,
                stripped_mb_ids=stripped_mb,
                id3_version=id3_version,
            )

        # AAC raw ADTS files with ID3v2.3 tags
        if ext == ".aac" and detected != "m4a":
            try:
                id3 = ID3(str(p))
            except ID3NoHeaderError:
                id3 = ID3()
            stripped_mb = _write_id3_fields_mutagen(id3, fields, strip_mb_ids=strip_mb_ids)
            id3.update_to_v23()
            id3.save(str(p), v2_version=3)
            return TagWriteResult(
                path=p.as_posix(),
                status="ok",
                format_detected=detected or "aac",
                extension=ext,
                written_fields=fields,
                stripped_mb_ids=stripped_mb,
                id3_version="2.3",
            )

        audio = mutagen.File(str(p), easy=False)
        if audio is None:
            if ext == ".mp3":
                try:
                    id3 = ID3(str(p))
                except ID3NoHeaderError:
                    id3 = ID3()
                stripped_mb = _write_id3_fields_mutagen(id3, fields, strip_mb_ids=strip_mb_ids)
                id3.update_to_v23()
                id3.save(str(p), v2_version=3)
                return TagWriteResult(
                    path=p.as_posix(),
                    status="ok",
                    format_detected=detected or "mp3",
                    extension=ext,
                    written_fields=fields,
                    stripped_mb_ids=stripped_mb,
                    id3_version="2.3",
                )
            return TagWriteResult(
                path=p.as_posix(),
                status="error",
                format_detected=detected,
                extension=ext,
                error=f"Mutagen could not open audio file: {p}",
            )

        # FLAC (VorbisComment uppercase canonical keys)
        if isinstance(audio, FLAC) or ext == ".flac":
            if audio.tags is None:
                audio.add_tags()
            if _should_strip_mb_ids(fields, strip_mb_ids):
                stripped_mb = _strip_vorbis_mb_ids(audio.tags)
            if "artist" in fields:
                _set_or_del_vorbis_upper(audio.tags, "ARTIST", _clean_text(fields["artist"]))
            if "album_artist" in fields:
                _set_or_del_vorbis_upper(audio.tags, "ALBUM_ARTIST", None)
                _set_or_del_vorbis_upper(audio.tags, "ALBUM ARTIST", None)
                _set_or_del_vorbis_upper(audio.tags, "ALBUMARTIST", _clean_text(fields["album_artist"]))
            if "album" in fields:
                _set_or_del_vorbis_upper(audio.tags, "ALBUM", _clean_text(fields["album"]))
            if "title" in fields:
                _set_or_del_vorbis_upper(audio.tags, "TITLE", _clean_text(fields["title"]))
            if "track_no" in fields:
                trck = _format_part_string(fields["track_no"], fields.get("track_total"))
                _set_or_del_vorbis_upper(audio.tags, "TRACKNUMBER", trck)
            if "disc_no" in fields:
                disc = _format_part_string(fields["disc_no"], fields.get("disc_total"))
                _set_or_del_vorbis_upper(audio.tags, "DISCNUMBER", disc)
            if "year" in fields:
                _set_or_del_vorbis_upper(audio.tags, "DATE", _clean_text(fields["year"]))
            audio.save()
            return TagWriteResult(
                path=p.as_posix(),
                status="ok",
                format_detected=detected or "flac",
                extension=ext,
                written_fields=fields,
                stripped_mb_ids=stripped_mb,
            )

        # MP3 / DSF (ID3v2.3 for MP3 Control4 SMB compatibility)
        if ext in {".mp3", ".dsf"} or isinstance(audio, DSF):
            if audio.tags is None:
                audio.add_tags()
            stripped_mb = _write_id3_fields_mutagen(audio.tags, fields, strip_mb_ids=strip_mb_ids)
            if ext == ".mp3":
                if hasattr(audio.tags, "update_to_v23"):
                    audio.tags.update_to_v23()
                audio.save(v2_version=3)
                id3_version = "2.3"
            else:
                audio.save()
            return TagWriteResult(
                path=p.as_posix(),
                status="ok",
                format_detected=detected or ext.lstrip("."),
                extension=ext,
                written_fields=fields,
                stripped_mb_ids=stripped_mb,
                id3_version=id3_version,
            )

        # M4A / MP4 (MP4Tags)
        if isinstance(audio, MP4) or ext == ".m4a":
            if audio.tags is None:
                audio.add_tags()
            if _should_strip_mb_ids(fields, strip_mb_ids):
                stripped_mb = _strip_mp4_mb_ids(audio.tags)
            text_map = {
                "artist": "\xa9ART",
                "album_artist": "aART",
                "album": "\xa9alb",
                "title": "\xa9nam",
            }
            for logical_key, mp4_key in text_map.items():
                if logical_key in fields:
                    val = _clean_text(fields[logical_key])
                    if val is not None:
                        audio.tags[mp4_key] = [val]
                    elif mp4_key in audio.tags:
                        del audio.tags[mp4_key]
            if "year" in fields:
                yr = _clean_text(fields["year"])
                if yr is not None:
                    audio.tags["\xa9day"] = [yr]
                elif "\xa9day" in audio.tags:
                    del audio.tags["\xa9day"]
            if "track_no" in fields:
                tno = _parse_int_prefix(fields["track_no"])
                if tno is not None:
                    existing_total = _parse_int_prefix(fields.get("track_total")) or 0
                    if existing_total == 0 and "trkn" in audio.tags and audio.tags["trkn"]:
                        try:
                            existing_total = int(audio.tags["trkn"][0][1])
                        except Exception:
                            existing_total = 0
                    audio.tags["trkn"] = [(int(tno), existing_total)]
                elif "trkn" in audio.tags:
                    del audio.tags["trkn"]
            if "disc_no" in fields:
                dno = _parse_int_prefix(fields["disc_no"])
                if dno is not None:
                    existing_total = _parse_int_prefix(fields.get("disc_total")) or 0
                    if existing_total == 0 and "disk" in audio.tags and audio.tags["disk"]:
                        try:
                            existing_total = int(audio.tags["disk"][0][1])
                        except Exception:
                            existing_total = 0
                    audio.tags["disk"] = [(int(dno), existing_total)]
                elif "disk" in audio.tags:
                    del audio.tags["disk"]
            audio.save()
            return TagWriteResult(
                path=p.as_posix(),
                status="ok",
                format_detected=detected or "m4a",
                extension=ext,
                written_fields=fields,
                stripped_mb_ids=stripped_mb,
            )

        # Ogg (VorbisComment uppercase canonical keys)
        if ext == ".ogg":
            if audio.tags is None:
                audio.add_tags()
            if _should_strip_mb_ids(fields, strip_mb_ids):
                stripped_mb = _strip_vorbis_mb_ids(audio.tags)
            if "artist" in fields:
                _set_or_del_vorbis_upper(audio.tags, "ARTIST", _clean_text(fields["artist"]))
            if "album_artist" in fields:
                _set_or_del_vorbis_upper(audio.tags, "ALBUM_ARTIST", None)
                _set_or_del_vorbis_upper(audio.tags, "ALBUM ARTIST", None)
                _set_or_del_vorbis_upper(audio.tags, "ALBUMARTIST", _clean_text(fields["album_artist"]))
            if "album" in fields:
                _set_or_del_vorbis_upper(audio.tags, "ALBUM", _clean_text(fields["album"]))
            if "title" in fields:
                _set_or_del_vorbis_upper(audio.tags, "TITLE", _clean_text(fields["title"]))
            if "track_no" in fields:
                trck = _format_part_string(fields["track_no"], fields.get("track_total"))
                _set_or_del_vorbis_upper(audio.tags, "TRACKNUMBER", trck)
            if "disc_no" in fields:
                disc = _format_part_string(fields["disc_no"], fields.get("disc_total"))
                _set_or_del_vorbis_upper(audio.tags, "DISCNUMBER", disc)
            if "year" in fields:
                _set_or_del_vorbis_upper(audio.tags, "DATE", _clean_text(fields["year"]))
            audio.save()
            return TagWriteResult(
                path=p.as_posix(),
                status="ok",
                format_detected=detected or "ogg",
                extension=ext,
                written_fields=fields,
                stripped_mb_ids=stripped_mb,
            )

        # WMA / ASF
        if isinstance(audio, ASF) or ext == ".wma":
            if audio.tags is None:
                audio.add_tags()
            if _should_strip_mb_ids(fields, strip_mb_ids):
                stripped_mb = _strip_asf_mb_ids(audio.tags)
            asf_map = {
                "artist": "Author",
                "album_artist": "WM/AlbumArtist",
                "album": "WM/AlbumTitle",
                "title": "Title",
                "track_no": "WM/TrackNumber",
                "disc_no": "WM/PartOfSet",
                "year": "WM/Year",
            }
            for logical_key, asf_key in asf_map.items():
                if logical_key in fields:
                    val = _clean_text(fields[logical_key])
                    if val is not None:
                        audio.tags[asf_key] = [ASFUnicodeAttribute(val)]
                    elif asf_key in audio.tags:
                        del audio.tags[asf_key]
            audio.save()
            return TagWriteResult(
                path=p.as_posix(),
                status="ok",
                format_detected=detected or "wma",
                extension=ext,
                written_fields=fields,
                stripped_mb_ids=stripped_mb,
            )

        return TagWriteResult(
            path=p.as_posix(),
            status="skipped_unsupported",
            format_detected=detected,
            extension=ext,
            message=f"No writer handler available for {p}",
        )
    except Exception as exc:
        logger.exception("Failed writing audio tags for %s", p.as_posix())
        return TagWriteResult(
            path=p.as_posix(),
            status="error",
            format_detected=detected,
            extension=ext,
            error=str(exc),
        )


def read_audio_tags_snapshot(file_path: Path | str) -> dict[str, Any]:
    """
    Read a complete pre-write tag snapshot (logical tags, all raw tags including
    MusicBrainz identifiers, and bounded header bytes for byte-exact rollback).
    """
    p = Path(file_path)
    ext = p.suffix.lower()
    detected = detect_magic_container(p)
    snapshot: dict[str, Any] = {
        "format": detected or ext.lstrip("."),
        "extension": ext,
        "artist": None,
        "album_artist": None,
        "album": None,
        "title": None,
        "track_no": None,
        "disc_no": None,
        "year": None,
        "raw_tags": {},
        "mb_ids": {},
        "id3_version": None,
        "header_snapshot_kind": None,
        "header_snapshot_b64": None,
        "payload_sha256": None,
    }

    if not p.is_file() or is_appledouble_path(p) or _is_format_mismatch(ext, detected):
        return snapshot

    # Capture bounded header snapshot for MP3 & FLAC so rollback can restore byte-for-byte
    try:
        raw_bytes = p.read_bytes()
        if ext == ".mp3" and detected == "mp3":
            hdr, payload, id3_ver = _split_mp3_id3_header(raw_bytes)
            snapshot["id3_version"] = id3_ver
            if len(hdr) <= MAX_HEADER_SNAPSHOT_BYTES:
                snapshot["header_snapshot_kind"] = "mp3_id3"
                snapshot["header_snapshot_b64"] = base64.b64encode(hdr).decode("ascii")
                snapshot["payload_sha256"] = hashlib.sha256(payload).hexdigest()
        elif ext == ".flac" and detected == "flac":
            blocks, audio_frames = _split_flac_blocks(raw_bytes)
            header_len = len(raw_bytes) - len(audio_frames)
            if header_len <= MAX_HEADER_SNAPSHOT_BYTES:
                snapshot["header_snapshot_kind"] = "flac_meta"
                snapshot["header_snapshot_b64"] = base64.b64encode(raw_bytes[:header_len]).decode("ascii")
                snapshot["payload_sha256"] = hashlib.sha256(audio_frames).hexdigest()
    except Exception:
        pass

    raw_tags: dict[str, Any] = {}
    mb_ids: dict[str, list[str]] = {}

    if not HAS_MUTAGEN:
        try:
            raw_bytes = p.read_bytes()
            if ext == ".mp3" and detected == "mp3":
                hdr, _, _ = _split_mp3_id3_header(raw_bytes)
                frames = _parse_id3_frames_stdlib(hdr)
                raw_tags = dict(frames)
                snapshot["artist"] = _clean_text((frames.get("TPE1") or [None])[0])
                snapshot["album_artist"] = _clean_text((frames.get("TPE2") or [None])[0])
                snapshot["album"] = _clean_text((frames.get("TALB") or [None])[0])
                snapshot["title"] = _clean_text((frames.get("TIT2") or [None])[0])
                snapshot["track_no"] = _parse_int_prefix((frames.get("TRCK") or [None])[0])
                snapshot["disc_no"] = _parse_int_prefix((frames.get("TPOS") or [None])[0])
                yr_raw = (frames.get("TYER") or frames.get("TDRC") or [None])[0]
                snapshot["year"] = _parse_int_prefix(str(yr_raw)[:4] if yr_raw else None)
                for k, v in frames.items():
                    if k.upper().startswith("TXXX:") and k.split(":", 1)[1].strip().lower() in ID3_MB_STRIP_DESCS:
                        mb_ids[k] = list(v)
            elif ext == ".flac" and detected == "flac":
                blocks, _ = _split_flac_blocks(raw_bytes)
                for btype, bdata in blocks:
                    if btype == 4:
                        _, comments = _parse_vorbis_comment_block(bdata)
                        for k, v in comments:
                            raw_tags.setdefault(k, []).append(v)
                            kl = k.lower()
                            if kl in VORBIS_MB_STRIP_KEYS:
                                mb_ids.setdefault(k, []).append(v)
                        lower_map = {k.lower(): vals for k, vals in raw_tags.items()}
                        snapshot["artist"] = _clean_text((lower_map.get("artist") or [None])[0])
                        snapshot["album_artist"] = _clean_text(
                            (lower_map.get("albumartist") or lower_map.get("album_artist") or [None])[0]
                        )
                        snapshot["album"] = _clean_text((lower_map.get("album") or [None])[0])
                        snapshot["title"] = _clean_text((lower_map.get("title") or [None])[0])
                        snapshot["track_no"] = _parse_int_prefix((lower_map.get("tracknumber") or [None])[0])
                        snapshot["disc_no"] = _parse_int_prefix((lower_map.get("discnumber") or [None])[0])
                        yr_raw = (lower_map.get("date") or lower_map.get("year") or [None])[0]
                        snapshot["year"] = _parse_int_prefix(str(yr_raw)[:4] if yr_raw else None)
                        break
        except Exception:
            pass
        snapshot["raw_tags"] = raw_tags
        snapshot["mb_ids"] = mb_ids
        return snapshot

    # Mutagen-backed full tag snapshot
    try:
        audio = mutagen.File(str(p), easy=False)
    except Exception:
        audio = None

    if audio is None or getattr(audio, "tags", None) is None:
        return snapshot

    tags = audio.tags
    if ext in {".mp3", ".dsf", ".aac"} and hasattr(tags, "getall"):
        if hasattr(tags, "version") and isinstance(tags.version, tuple) and len(tags.version) >= 2:
            snapshot["id3_version"] = f"{tags.version[0]}.{tags.version[1]}"
        for key in list(tags.keys()):
            kstr = str(key)
            if kstr.startswith("APIC"):
                continue
            frame = tags.get(key)
            if frame is None:
                continue
            text_attr = getattr(frame, "text", None)
            if isinstance(text_attr, list):
                vals = [str(v) for v in text_attr]
            elif text_attr is not None:
                vals = [str(text_attr)]
            else:
                vals = [str(frame)]
            raw_tags[kstr] = vals
            if kstr.upper().startswith("TXXX:") and kstr.split(":", 1)[1].strip().lower() in ID3_MB_STRIP_DESCS:
                mb_ids[kstr] = vals
        snapshot["artist"] = _clean_text((raw_tags.get("TPE1") or [None])[0])
        snapshot["album_artist"] = _clean_text((raw_tags.get("TPE2") or [None])[0])
        snapshot["album"] = _clean_text((raw_tags.get("TALB") or [None])[0])
        snapshot["title"] = _clean_text((raw_tags.get("TIT2") or [None])[0])
        snapshot["track_no"] = _parse_int_prefix((raw_tags.get("TRCK") or [None])[0])
        snapshot["disc_no"] = _parse_int_prefix((raw_tags.get("TPOS") or [None])[0])
        yr_raw = (raw_tags.get("TYER") or raw_tags.get("TDRC") or [None])[0]
        snapshot["year"] = _parse_int_prefix(str(yr_raw)[:4] if yr_raw else None)
    elif isinstance(audio, MP4) or ext == ".m4a":
        for key, val in tags.items():
            kstr = str(key)
            if kstr == "covr":
                continue
            if kstr.lower() in MP4_MB_STRIP_KEYS:
                mb_vals: list[str] = []
                for item in val if isinstance(val, list) else [val]:
                    if isinstance(item, (bytes, bytearray)):
                        mb_vals.append(bytes(item).decode("utf-8", errors="replace"))
                    else:
                        mb_vals.append(str(item))
                mb_ids[kstr] = mb_vals
                raw_tags[kstr] = mb_vals
            elif isinstance(val, list):
                cleaned_list = []
                for item in val:
                    if isinstance(item, tuple):
                        cleaned_list.append(list(item))
                    elif isinstance(item, (bytes, bytearray)):
                        continue
                    else:
                        cleaned_list.append(item)
                raw_tags[kstr] = cleaned_list
            elif not isinstance(val, (bytes, bytearray)):
                raw_tags[kstr] = val
        snapshot["artist"] = _clean_text((raw_tags.get("\xa9ART") or [None])[0])
        snapshot["album_artist"] = _clean_text((raw_tags.get("aART") or [None])[0])
        snapshot["album"] = _clean_text((raw_tags.get("\xa9alb") or [None])[0])
        snapshot["title"] = _clean_text((raw_tags.get("\xa9nam") or [None])[0])
        trkn = raw_tags.get("trkn")
        if isinstance(trkn, list) and trkn and isinstance(trkn[0], list) and trkn[0]:
            snapshot["track_no"] = _parse_int_prefix(trkn[0][0])
        disk = raw_tags.get("disk")
        if isinstance(disk, list) and disk and isinstance(disk[0], list) and disk[0]:
            snapshot["disc_no"] = _parse_int_prefix(disk[0][0])
        yr_raw = (raw_tags.get("\xa9day") or [None])[0]
        snapshot["year"] = _parse_int_prefix(str(yr_raw)[:4] if yr_raw else None)
    elif isinstance(audio, ASF) or ext == ".wma":
        for key, val in tags.items():
            kstr = str(key)
            if kstr == "WM/Picture":
                continue
            vals = val if isinstance(val, list) else [val]
            serialized = []
            for item in vals:
                inner = getattr(item, "value", item)
                if isinstance(inner, (bytes, bytearray)):
                    continue
                serialized.append(str(inner))
            if serialized:
                raw_tags[kstr] = serialized
                if kstr.lower() in ASF_MB_STRIP_KEYS:
                    mb_ids[kstr] = serialized
        snapshot["artist"] = _clean_text((raw_tags.get("Author") or [None])[0])
        snapshot["album_artist"] = _clean_text((raw_tags.get("WM/AlbumArtist") or [None])[0])
        snapshot["album"] = _clean_text((raw_tags.get("WM/AlbumTitle") or [None])[0])
        snapshot["title"] = _clean_text((raw_tags.get("Title") or [None])[0])
        snapshot["track_no"] = _parse_int_prefix((raw_tags.get("WM/TrackNumber") or [None])[0])
        snapshot["disc_no"] = _parse_int_prefix((raw_tags.get("WM/PartOfSet") or [None])[0])
        yr_raw = (raw_tags.get("WM/Year") or [None])[0]
        snapshot["year"] = _parse_int_prefix(str(yr_raw)[:4] if yr_raw else None)
    else:
        for key in list(tags.keys()):
            kstr = str(key)
            if kstr.lower() == "metadata_block_picture":
                continue
            val = tags.get(key)
            vals = [str(v) for v in val] if isinstance(val, list) else ([str(val)] if val is not None else [])
            raw_tags[kstr] = vals
            if kstr.lower() in VORBIS_MB_STRIP_KEYS:
                mb_ids[kstr] = vals
        lower_map = {k.lower(): v for k, v in raw_tags.items()}
        snapshot["artist"] = _clean_text((lower_map.get("artist") or [None])[0])
        snapshot["album_artist"] = _clean_text(
            (lower_map.get("albumartist") or lower_map.get("album_artist") or [None])[0]
        )
        snapshot["album"] = _clean_text((lower_map.get("album") or [None])[0])
        snapshot["title"] = _clean_text((lower_map.get("title") or [None])[0])
        snapshot["track_no"] = _parse_int_prefix((lower_map.get("tracknumber") or [None])[0])
        snapshot["disc_no"] = _parse_int_prefix((lower_map.get("discnumber") or [None])[0])
        yr_raw = (lower_map.get("date") or lower_map.get("year") or [None])[0]
        snapshot["year"] = _parse_int_prefix(str(yr_raw)[:4] if yr_raw else None)

    snapshot["raw_tags"] = raw_tags
    snapshot["mb_ids"] = mb_ids
    return snapshot


def _restore_mb_ids_onto_file(file_path: Path, mb_ids: dict[str, list[str]]) -> None:
    if not mb_ids:
        return
    ext = file_path.suffix.lower()

    if not HAS_MUTAGEN:
        raw = file_path.read_bytes()
        if ext == ".mp3":
            hdr, payload, _ = _split_mp3_id3_header(raw)
            frames = _parse_id3_frames_stdlib(hdr)
            for k, vals in mb_ids.items():
                if vals:
                    frames[k] = [str(v) for v in vals]
            _atomic_write_bytes(file_path, _build_id3v23_header_bytes(frames) + payload)
        elif ext == ".flac":
            blocks, audio_frames = _split_flac_blocks(raw)
            vendor = "media-medic"
            comments: list[tuple[str, str]] = []
            vc_idx: Optional[int] = None
            for idx, (btype, bdata) in enumerate(blocks):
                if btype == 4:
                    vendor, comments = _parse_vorbis_comment_block(bdata)
                    vc_idx = idx
                    break
            lower_restore = {k.lower() for k in mb_ids.keys()}
            comments = [(k, v) for k, v in comments if k.lower() not in lower_restore]
            for k, vals in mb_ids.items():
                for v in vals:
                    comments.append((k, str(v)))
            new_vc = _encode_vorbis_comment_block(vendor, comments)
            if vc_idx is not None:
                blocks[vc_idx] = (4, new_vc)
            else:
                blocks.append((4, new_vc))
            _atomic_write_bytes(file_path, _assemble_flac_bytes(blocks, audio_frames))
        return

    audio = mutagen.File(str(file_path), easy=False)
    if audio is None:
        return
    if audio.tags is None:
        audio.add_tags()

    if isinstance(audio, FLAC) or ext in {".flac", ".ogg"}:
        for k, vals in mb_ids.items():
            if vals:
                audio.tags[k] = [str(v) for v in vals]
        audio.save()
    elif ext in {".mp3", ".dsf", ".aac"} or isinstance(audio, DSF):
        for k, vals in mb_ids.items():
            if k.upper().startswith("TXXX:") and vals:
                desc = k.split(":", 1)[1]
                audio.tags.add(TXXX(encoding=3, desc=desc, text=[str(v) for v in vals]))
        if ext == ".mp3":
            if hasattr(audio.tags, "update_to_v23"):
                audio.tags.update_to_v23()
            audio.save(v2_version=3)
        else:
            audio.save()
    elif isinstance(audio, MP4) or ext == ".m4a":
        for k, vals in mb_ids.items():
            if vals:
                audio.tags[k] = [MP4FreeForm(str(v).encode("utf-8")) for v in vals]
        audio.save()
    elif isinstance(audio, ASF) or ext == ".wma":
        for k, vals in mb_ids.items():
            if vals:
                audio.tags[k] = [ASFUnicodeAttribute(str(v)) for v in vals]
        audio.save()


def restore_audio_tags_snapshot(
    file_path: Path | str,
    snapshot: dict[str, Any],
) -> TagWriteResult:
    """
    Restore exact pre-write tags from a snapshot created by `read_audio_tags_snapshot`.
    Uses byte-exact header restoration when the audio payload hash matches (guaranteeing
    byte-for-byte restoration of tags, frame ordering, and stripped MusicBrainz IDs),
    with a full logical + MusicBrainz ID restoration fallback for all other containers.
    """
    p = Path(file_path)
    ext = p.suffix.lower()

    if not p.is_file():
        return TagWriteResult(
            path=p.as_posix(),
            status="error",
            extension=ext,
            error=f"Cannot restore missing audio file: {p}",
        )

    # 1. Attempt byte-exact header restoration for MP3 & FLAC when payload is intact
    snap_kind = snapshot.get("header_snapshot_kind")
    snap_b64 = snapshot.get("header_snapshot_b64")
    expected_sha = snapshot.get("payload_sha256")
    if snap_kind in {"mp3_id3", "flac_meta"} and isinstance(snap_b64, str) and expected_sha:
        try:
            orig_header = base64.b64decode(snap_b64.encode("ascii"))
            current_bytes = p.read_bytes()
            if snap_kind == "mp3_id3":
                _, cur_payload, _ = _split_mp3_id3_header(current_bytes)
                if hashlib.sha256(cur_payload).hexdigest() == expected_sha:
                    _atomic_write_bytes(p, orig_header + cur_payload)
                    return TagWriteResult(
                        path=p.as_posix(),
                        status="ok",
                        format_detected="mp3",
                        extension=ext,
                        id3_version=snapshot.get("id3_version"),
                        message="Restored exact pre-write MP3 ID3 header byte-for-byte",
                    )
            elif snap_kind == "flac_meta":
                _, cur_audio = _split_flac_blocks(current_bytes)
                if hashlib.sha256(cur_audio).hexdigest() == expected_sha:
                    _atomic_write_bytes(p, orig_header + cur_audio)
                    return TagWriteResult(
                        path=p.as_posix(),
                        status="ok",
                        format_detected="flac",
                        extension=ext,
                        message="Restored exact pre-write FLAC metadata blocks byte-for-byte",
                    )
        except Exception as exc:
            logger.warning("Byte-exact header restore fallback for %s: %s", p.as_posix(), exc)

    # 2. Fallback: restore logical tags (strip_mb_ids=False) + re-insert exact stripped MB IDs
    restore_fields = {
        "artist": snapshot.get("artist"),
        "album_artist": snapshot.get("album_artist"),
        "album": snapshot.get("album"),
        "title": snapshot.get("title"),
        "track_no": snapshot.get("track_no"),
        "disc_no": snapshot.get("disc_no"),
        "year": snapshot.get("year"),
    }
    res = write_audio_tags(p, restore_fields, strip_mb_ids=False)
    if not res.ok:
        return res

    mb_ids = snapshot.get("mb_ids")
    if isinstance(mb_ids, dict) and mb_ids:
        try:
            _restore_mb_ids_onto_file(p, mb_ids)
        except Exception as exc:
            return TagWriteResult(
                path=p.as_posix(),
                status="error",
                format_detected=res.format_detected,
                extension=ext,
                error=f"Restored core tags but failed restoring MusicBrainz IDs: {exc}",
            )
    return res


__all__ = [
    "ASF_MB_STRIP_KEYS",
    "HAS_MUTAGEN",
    "ID3_MB_STRIP_DESCS",
    "MP4_MB_STRIP_KEYS",
    "TagWriteResult",
    "TagWriteStatus",
    "VORBIS_MB_STRIP_KEYS",
    "detect_magic_container",
    "is_appledouble_path",
    "read_audio_tags_snapshot",
    "restore_audio_tags_snapshot",
    "write_audio_tags",
]
