from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .folder_classifier import FolderRole, extract_disc_number

# Zero-width and bidirectional control characters to strip cleanly
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u200e\u200f\ufeff]")
_UNICODE_DASH_TRANS = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2212": "-"})
_MULTI_SPACE_RE = re.compile(r"\s+")

# 1. Catalog prefix patterns (captured to catalog_id, stripped from artist/album)
_CAT_PAREN_RE = re.compile(r"^\(\s*([A-Z]{2,6}\s*\d+[A-Z]?)\s*\)\s*-?\s*", re.IGNORECASE)
_CAT_BRACKET_RE = re.compile(r"^\[\s*([A-Z]{2,6}\s*\d+[A-Z]?)\s*\]\s*-?\s*", re.IGNORECASE)
_CAT_HDTT_RE = re.compile(r"^(HDTT\d+)\s*-?\s*", re.IGNORECASE)

# 2. Leading release date patterns (captured to year, stripped from artist/album)
_LEADING_FULL_DATE_RE = re.compile(r"^((?:19|20)\d{2})[.\-]\d{2}[.\-]\d{2}\s*-\s*")
_LEADING_YEAR_RE = re.compile(r"^((?:19|20)\d{2})\s*-\s*")

# 3. Format / rip / source suffix noise patterns
_BRACKET_FORMAT_RE = re.compile(
    r"\s*\[(?:FLAC|VINYL-FLAC|WEB-FLAC|CD-FLAC[^\]]*|DSF|SACD[^\]]*|SA-CD[^\]]*|24-\d+|16-\d+|MP3[^\]]*|ALAC|WAV|HI-?RES[^\]]*|HDTracks[^\]]*|WEB|VINYL|CD)\]\s*",
    re.IGNORECASE,
)
_PAREN_FORMAT_RE = re.compile(
    r"\s*\((?:DVD-A[^)]*|SACD[^)]*|SA-CD[^)]*|AIRAC-\d+|Remastered\s*\d{4}|Remaster(?:ed)?|Lossless|OFFICIAL|FLAC[^)]*|VINYL[^)]*|HDTracks[^)]*|24-\d+|16-\d+|DSD\d*[^)]*)\)\s*",
    re.IGNORECASE,
)
_TRAILING_CODEC_RE = re.compile(
    r"(?:-(?:DSF|FLAC|WAV)-\d+k-\d+b|\s+HDTracks\s*\d+-\d+)\s*$",
    re.IGNORECASE,
)

# Trailing / inline year markers like "(1998)" or "[2005]"
_TRAILING_YEAR_RE = re.compile(r"\s*[\(\[]\s*((?:19|20)\d{2})\s*[\)\]]\s*$")

# Known non-artist container names that must not override artist via parent precedence
_NON_ARTIST_PARENTS: frozenset[str] = frozenset(
    {
        "various artists",
        "various",
        "va",
        "compilations",
        "soundtracks",
        "singles",
        "randoms",
        "loose",
        "unsorted",
        "og files",
        "bounced",
        "demos",
        "music",
        "jellyfin",
    }
)


@dataclass(frozen=True)
class ParsedFolderMeta:
    artist: Optional[str] = None
    album: Optional[str] = None
    year: Optional[int] = None
    catalog_id: Optional[str] = None
    disc_no: Optional[int] = None
    raw_name: str = ""
    cleaned_name: str = ""


def _normalize_text(raw: str) -> str:
    text = _ZERO_WIDTH_RE.sub("", raw)
    text = text.translate(_UNICODE_DASH_TRANS)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    return text


def _strip_format_suffixes(text: str) -> str:
    cleaned = text
    prev = None
    while prev != cleaned:
        prev = cleaned
        cleaned = _TRAILING_CODEC_RE.sub("", cleaned)
        cleaned = _BRACKET_FORMAT_RE.sub(" ", cleaned)
        cleaned = _PAREN_FORMAT_RE.sub(" ", cleaned)
        cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" -_")
    return cleaned


def _extract_catalog_prefix(text: str) -> tuple[str, Optional[str]]:
    for pattern in (_CAT_PAREN_RE, _CAT_BRACKET_RE, _CAT_HDTT_RE):
        match = pattern.match(text)
        if match:
            raw_cat = match.group(1).strip()
            normalized_cat = _MULTI_SPACE_RE.sub(" ", raw_cat).upper()
            remainder = text[match.end() :].strip()
            return remainder, normalized_cat
    return text, None


def _extract_leading_date(text: str) -> tuple[str, Optional[int]]:
    for pattern in (_LEADING_FULL_DATE_RE, _LEADING_YEAR_RE):
        match = pattern.match(text)
        if match:
            year = int(match.group(1))
            remainder = text[match.end() :].strip()
            return remainder, year
    return text, None


def _extract_trailing_year(text: str) -> tuple[str, Optional[int]]:
    match = _TRAILING_YEAR_RE.search(text)
    if match:
        year = int(match.group(1))
        remainder = text[: match.start()].strip(" -_")
        return remainder, year
    return text, None


def _is_valid_artist_parent(parent_name: Optional[str]) -> bool:
    if not parent_name:
        return False
    cleaned = _normalize_text(parent_name).lower()
    if not cleaned or cleaned == ".":
        return False
    return cleaned not in _NON_ARTIST_PARENTS


def parse_folder_metadata(
    rel_path: Path | str,
    role: FolderRole,
    *,
    parent_role: Optional[FolderRole] = None,
    parent_meta: Optional[ParsedFolderMeta] = None,
) -> ParsedFolderMeta:
    """
    Pure Folder-Name Sovereignty parser.
    Extracts clean artist, album, year, and catalog_id from a music folder's relative path
    and FolderRole while stripping catalog prefixes, release dates, and rip/format noise.
    """
    path_obj = Path(rel_path) if not isinstance(rel_path, Path) else rel_path
    parts = [p for p in path_obj.parts if p not in {"", "."}]

    if role == FolderRole.ROOT_CONTAINER or not parts:
        return ParsedFolderMeta(raw_name=path_obj.name or ".", cleaned_name="")

    raw_name = parts[-1]
    normalized = _normalize_text(raw_name)

    # DISC_SUBFOLDER inherits album, artist, year, catalog_id from parent cluster
    if role == FolderRole.DISC_SUBFOLDER:
        disc_no = extract_disc_number(normalized)
        if parent_meta is not None:
            return ParsedFolderMeta(
                artist=parent_meta.artist,
                album=parent_meta.album,
                year=parent_meta.year,
                catalog_id=parent_meta.catalog_id,
                disc_no=disc_no,
                raw_name=raw_name,
                cleaned_name=normalized,
            )
        if len(parts) >= 2:
            inferred_parent = parse_folder_metadata(
                Path(*parts[:-1]),
                FolderRole.BOX_SET_ROOT,
            )
            return ParsedFolderMeta(
                artist=inferred_parent.artist,
                album=inferred_parent.album,
                year=inferred_parent.year,
                catalog_id=inferred_parent.catalog_id,
                disc_no=disc_no,
                raw_name=raw_name,
                cleaned_name=normalized,
            )
        return ParsedFolderMeta(
            disc_no=disc_no,
            raw_name=raw_name,
            cleaned_name=normalized,
        )

    if role == FolderRole.ARTIST_CONTAINER:
        artist_clean = _strip_format_suffixes(normalized)
        return ParsedFolderMeta(
            artist=artist_clean or normalized,
            album=None,
            year=None,
            catalog_id=None,
            raw_name=raw_name,
            cleaned_name=artist_clean or normalized,
        )

    if role == FolderRole.DUMP_OR_SINGLES_CONTAINER:
        return ParsedFolderMeta(
            artist=None,
            album=None,
            year=None,
            catalog_id=None,
            raw_name=raw_name,
            cleaned_name=normalized,
        )

    # ALBUM_ROOT or BOX_SET_ROOT parsing pipeline
    work = normalized

    # Step 1: Strip catalog prefix -> catalog_id
    work, catalog_id = _extract_catalog_prefix(work)

    # Step 2: Strip leading release date -> year
    work, year = _extract_leading_date(work)

    # Step 3: Strip format / rip suffixes (also check for trailing year before/after)
    work = _strip_format_suffixes(work)
    work, trailing_year = _extract_trailing_year(work)
    if year is None and trailing_year is not None:
        year = trailing_year
    work = _strip_format_suffixes(work)

    # Step 4: Determine parent ARTIST_CONTAINER context
    parent_name = parts[-2] if len(parts) >= 2 else None
    has_artist_parent = (
        parent_role == FolderRole.ARTIST_CONTAINER
        or (parent_role is None and len(parts) >= 2 and _is_valid_artist_parent(parent_name))
    )
    parent_artist: Optional[str] = None
    if has_artist_parent and _is_valid_artist_parent(parent_name):
        parent_artist = (
            parent_meta.artist
            if parent_meta and parent_meta.artist
            else _strip_format_suffixes(_normalize_text(parent_name or ""))
        )

    # Step 5: Split "Artist - Album" safely (only on " - " so band names with & or commas stay intact)
    artist: Optional[str] = None
    album: Optional[str] = None

    if " - " in work:
        left, right = work.split(" - ", 1)
        left_clean = left.strip()
        right_clean = right.strip()
        if parent_artist:
            # If the folder repeats the parent artist ("Artist/Artist - Album"), strip the redundant prefix
            if left_clean.lower() == parent_artist.lower():
                artist = parent_artist
                album = right_clean or left_clean
            else:
                # Parent ARTIST_CONTAINER takes precedence unless it's a split/VA folder
                artist = parent_artist
                album = work
        else:
            artist = left_clean or None
            album = right_clean or None
    else:
        album = work or None
        if parent_artist:
            artist = parent_artist

    # Clean trailing/leading stray hyphens or whitespace on final values
    if artist:
        artist = _MULTI_SPACE_RE.sub(" ", artist).strip(" -")
    if album:
        album = _MULTI_SPACE_RE.sub(" ", album).strip(" -")

    return ParsedFolderMeta(
        artist=artist or None,
        album=album or None,
        year=year,
        catalog_id=catalog_id,
        disc_no=None,
        raw_name=raw_name,
        cleaned_name=work,
    )
