from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_SMART_CHAR_MAP = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u00a0": " ",
        "\u200b": "",
    }
)

_MULTI_SPACE_RE = re.compile(r"\s+")
_PUNCT_STRIP_RE = re.compile(r"[^a-z0-9\s]")
_WINDOWS_ILLEGAL_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# Protected bands containing & or / that must never be split into guest credits
PROTECTED_ARTISTS_BY_KEY: dict[str, str] = {
    "acdc": "AC/DC",
    "simon & garfunkel": "Simon & Garfunkel",
    "hall & oates": "Hall & Oates",
    "daryl hall & john oates": "Daryl Hall & John Oates",
    "earth wind & fire": "Earth, Wind & Fire",
    "crosby stills & nash": "Crosby, Stills & Nash",
    "crosby stills nash & young": "Crosby, Stills, Nash & Young",
    "tom petty & the heartbreakers": "Tom Petty & The Heartbreakers",
    "nick cave & the bad seeds": "Nick Cave & The Bad Seeds",
    "florence & the machine": "Florence + The Machine",
    "florence + the machine": "Florence + The Machine",
    "derek & the dominos": "Derek & The Dominos",
    "bob marley & the wailers": "Bob Marley & The Wailers",
    "echo & the bunnymen": "Echo & The Bunnymen",
    "sly & the family stone": "Sly & The Family Stone",
    "belle & sebastian": "Belle & Sebastian",
    "iron & wine": "Iron & Wine",
    "mumford & sons": "Mumford & Sons",
    "above & beyond": "Above & Beyond",
    "chase & status": "Chase & Status",
    "kool & the gang": "Kool & The Gang",
    "ike & tina turner": "Ike & Tina Turner",
    "sonny & cher": "Sonny & Cher",
    "hootie & the blowfish": "Hootie & The Blowfish",
    "bruce springsteen & the e street band": "Bruce Springsteen & The E Street Band",
    "prince & the revolution": "Prince & The Revolution",
    "siouxsie & the banshees": "Siouxsie & The Banshees",
    "mamas & the papas": "The Mamas & The Papas",
    "the mamas & the papas": "The Mamas & The Papas",
    "tegan & sara": "Tegan and Sara",
    "tegan and sara": "Tegan and Sara",
    "peter & gordon": "Peter & Gordon",
    "sam & dave": "Sam & Dave",
    "ashford & simpson": "Ashford & Simpson",
    "brooks & dunn": "Brooks & Dunn",
    "seals & crofts": "Seals & Crofts",
    "captain & tennille": "Captain & Tennille",
    "emerson lake & palmer": "Emerson, Lake & Palmer",
    "blood sweat & tears": "Blood, Sweat & Tears",
    "george thorogood & the destroyers": "George Thorogood & The Destroyers",
    "huey lewis & the news": "Huey Lewis & The News",
    "pat benatar & neil giraldo": "Pat Benatar & Neil Giraldo",
    "the xx": "The xx",
    "xx": "The xx",
}

VARIOUS_ARTISTS_ALIASES: frozenset[str] = frozenset(
    {
        "various artists",
        "various artist",
        "various",
        "va",
        "v.a.",
        "v/a",
        "v a",
        "compilation",
        "compilations",
    }
)

# Parenthesized or bracketed guest credit e.g. "Artist A (feat. Artist B)"
_BRACKET_GUEST_RE = re.compile(
    r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s+([^\)\]]+)[\)\]]\s*$",
    re.IGNORECASE,
)

# Explicit guest tokens (highest priority, always split out of Album Artist)
_EXPLICIT_GUEST_RE = re.compile(
    r"(?:\s*[,;]\s*|\s+)(feat\.?|ft\.?|featuring|with)\s+(.+)$",
    re.IGNORECASE,
)

# Collaboration separators (& / x) — skipped for protected bands and "& The ..." backing bands
_COLLAB_GUEST_RE = re.compile(
    r"\s+(&|x)\s+(.+)$",
    re.IGNORECASE,
)

_BACKING_BAND_RE = re.compile(r"^the\s+", re.IGNORECASE)
_TRAILING_THE_RE = re.compile(r"^(.+?),\s*the$", re.IGNORECASE)
_ACDC_RE = re.compile(r"^ac\s*[/\\\-]\s*dc$", re.IGNORECASE)
_DISC_FOLDER_RE = re.compile(
    r"^(?:disc|disk|cd|side)\s*0*(\d+)$",
    re.IGNORECASE,
)

_SMALL_WORDS: frozenset[str] = frozenset(
    {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "nor", "of", "on", "or", "per", "the", "to", "vs", "vs."}
)
_PRESERVE_UPPER: frozenset[str] = frozenset(
    {"AC/DC", "DJ", "MC", "II", "III", "IV", "VI", "VII", "VIII", "IX", "R.E.M.", "N.W.A", "B.B.", "J.J.", "MF", "DMX", "TLC", "INXS", "MGMT", "LCD", "ABBA", "ELO", "REM", "KRS-One"}
)


@dataclass(frozen=True)
class GuestSplitResult:
    original: str
    primary: str
    guest: Optional[str]
    was_split: bool
    token: Optional[str]


def normalize_smart_quotes(value: str) -> str:
    return value.translate(_SMART_CHAR_MAP)


def clean_whitespace(value: str) -> str:
    return _MULTI_SPACE_RE.sub(" ", normalize_smart_quotes(value)).strip()


def is_various_artists(name: Optional[str]) -> bool:
    if not name:
        return False
    cleaned = clean_whitespace(name).lower()
    return cleaned in VARIOUS_ARTISTS_ALIASES


def _protected_lookup_key(value: str) -> str:
    cleaned = clean_whitespace(value).lower()
    if _ACDC_RE.fullmatch(cleaned):
        return "acdc"
    cleaned = re.sub(r"[,.'\"]", "", cleaned)
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def match_protected_artist(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    key = _protected_lookup_key(name)
    return PROTECTED_ARTISTS_BY_KEY.get(key)


def canonicalize_leading_article(name: str) -> tuple[str, bool]:
    """Convert trailing ', The' to natural leading 'The ' (e.g. 'Beatles, The' -> 'The Beatles')."""
    cleaned = clean_whitespace(name)
    m = _TRAILING_THE_RE.match(cleaned)
    if m:
        core = m.group(1).strip()
        if core:
            return f"The {core}", True
    return cleaned, False


def smart_title_case(value: str) -> str:
    """Normalize ALL-CAPS or all-lowercase artist names while preserving intentional mixed casing."""
    cleaned = clean_whitespace(value)
    if not cleaned:
        return ""
    protected = match_protected_artist(cleaned)
    if protected:
        return protected
    if is_various_artists(cleaned):
        return "Various Artists"

    letters = [ch for ch in cleaned if ch.isalpha()]
    if not letters:
        return cleaned

    is_all_lower = all(ch.islower() for ch in letters)
    is_all_upper = all(ch.isupper() for ch in letters) and len(letters) > 3
    if not (is_all_lower or is_all_upper):
        return cleaned

    words = cleaned.split(" ")
    out: list[str] = []
    for idx, word in enumerate(words):
        upper_word = word.upper()
        if upper_word in _PRESERVE_UPPER:
            out.append(upper_word)
            continue
        low = word.lower()
        if 0 < idx < len(words) - 1 and low in _SMALL_WORDS:
            out.append(low)
        else:
            # Handle hyphenated or apostrophe tokens gracefully
            out.append(re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: m.group(0)[0].upper() + m.group(0)[1:].lower(), low))
    return " ".join(out)


def split_guest_credits(raw: Optional[str]) -> GuestSplitResult:
    """Separate featured/guest credits out of Album Artist while preserving track Artist/Title."""
    if not raw or not raw.strip():
        return GuestSplitResult(original="", primary="", guest=None, was_split=False, token=None)

    cleaned = clean_whitespace(raw)
    if is_various_artists(cleaned):
        return GuestSplitResult(
            original=raw,
            primary="Various Artists",
            guest=None,
            was_split=False,
            token=None,
        )

    protected = match_protected_artist(cleaned)
    if protected:
        return GuestSplitResult(
            original=raw,
            primary=protected,
            guest=None,
            was_split=False,
            token=None,
        )

    # 1. Parenthesized/bracketed feat.
    bracket_match = _BRACKET_GUEST_RE.search(cleaned)
    if bracket_match:
        primary = cleaned[: bracket_match.start()].strip(" -–,;:")
        guest = bracket_match.group(1).strip()
        if primary:
            return GuestSplitResult(
                original=raw,
                primary=primary,
                guest=guest or None,
                was_split=True,
                token="feat.",
            )

    # 2. Explicit feat./ft./featuring/with
    explicit_match = _EXPLICIT_GUEST_RE.search(cleaned)
    if explicit_match:
        primary = cleaned[: explicit_match.start()].strip(" -–,;:")
        token = explicit_match.group(1).lower()
        guest = explicit_match.group(2).strip()
        if primary:
            return GuestSplitResult(
                original=raw,
                primary=primary,
                guest=guest or None,
                was_split=True,
                token=token,
            )

    # 3. Collaboration & / x (guard against "& The <Backing Band>" and protected acts)
    collab_match = _COLLAB_GUEST_RE.search(cleaned)
    if collab_match:
        token = collab_match.group(1).lower()
        primary = cleaned[: collab_match.start()].strip()
        guest = collab_match.group(2).strip()
        # Preserve classic "<Leader> & The <Band>" formations (e.g., "Tom Petty & The Heartbreakers")
        if token == "&" and _BACKING_BAND_RE.match(guest):
            return GuestSplitResult(
                original=raw,
                primary=cleaned,
                guest=None,
                was_split=False,
                token=None,
            )
        # Preserve "The xx" or short single-letter initials
        if primary and len(primary) >= 2 and guest and len(guest) >= 2:
            # Avoid splitting "X" band names when 'x' is part of name
            if token == "x" and cleaned.lower().startswith("the x"):
                return GuestSplitResult(
                    original=raw,
                    primary=cleaned,
                    guest=None,
                    was_split=False,
                    token=None,
                )
            return GuestSplitResult(
                original=raw,
                primary=primary,
                guest=guest,
                was_split=True,
                token=token,
            )

    return GuestSplitResult(
        original=raw,
        primary=cleaned,
        guest=None,
        was_split=False,
        token=None,
    )


def normalize_artist_display(name: Optional[str]) -> str:
    """Return a clean canonical artist display string honoring natural leading 'The '."""
    if not name or not name.strip():
        return ""
    split_res = split_guest_credits(name)
    candidate = split_res.primary
    if is_various_artists(candidate):
        return "Various Artists"
    protected = match_protected_artist(candidate)
    if protected:
        return protected
    candidate, _ = canonicalize_leading_article(candidate)
    protected_after = match_protected_artist(candidate)
    if protected_after:
        return protected_after
    candidate = smart_title_case(candidate)
    # Normalize leading "the " casing if present
    if candidate.lower().startswith("the ") and candidate[:4] != "The ":
        candidate = "The " + candidate[4:]
    return candidate


def normalize_artist_key(name: Optional[str]) -> str:
    """Deterministic key for exact micro-duplicate grouping and fuzzy seed keys."""
    if not name or not name.strip():
        return ""
    if is_various_artists(name):
        return "various artists"
    protected = match_protected_artist(name)
    if protected == "AC/DC":
        return "acdc"
    split_res = split_guest_credits(name)
    candidate, _ = canonicalize_leading_article(split_res.primary)
    cleaned = clean_whitespace(candidate).lower()
    if _ACDC_RE.fullmatch(cleaned):
        return "acdc"
    if cleaned.startswith("the ") and len(cleaned) > 4:
        cleaned = cleaned[4:].strip()
    cleaned = _PUNCT_STRIP_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def normalize_album_display(album: Optional[str]) -> str:
    if not album or not album.strip():
        return ""
    return clean_whitespace(album)


def normalize_album_key(album: Optional[str]) -> str:
    """Normalized album key stripping disc suffixes like '(Disc 1)' or '[CD 2]' for consolidation."""
    if not album or not album.strip():
        return ""
    cleaned = clean_whitespace(album).lower()
    cleaned = re.sub(
        r"\s*[\(\[\-\s]*(?:disc|disk|cd)\s*0*\d+(?:\s*of\s*\d+)?[\)\]]*\s*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = _PUNCT_STRIP_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def detect_disc_from_folder(folder_path: str) -> Optional[int]:
    name = Path(folder_path).name.strip()
    m = _DISC_FOLDER_RE.match(name)
    if m:
        try:
            num = int(m.group(1))
            return num if num > 0 else None
        except ValueError:
            return None
    return None


def get_album_base_folder(folder_path: str) -> str:
    """If a folder is a disc subfolder (e.g., '.../Album/Disc 1'), return its parent album folder."""
    p = Path(folder_path)
    if detect_disc_from_folder(folder_path) is not None and p.parent != p:
        return p.parent.as_posix()
    return p.as_posix()


def classify_artist_change(raw: Optional[str], target: str) -> list[str]:
    """Identify the exact normalization operations transforming `raw` into `target`."""
    if not raw or not raw.strip():
        return ["missing_album_artist"]
    if raw == target:
        return []

    reasons: list[str] = []
    raw_quotes = normalize_smart_quotes(raw)
    if raw_quotes != raw:
        reasons.append("smart_quotes")

    raw_ws = clean_whitespace(raw)
    if raw_ws != raw_quotes:
        reasons.append("whitespace")

    split_res = split_guest_credits(raw_ws)
    working = split_res.primary
    if split_res.was_split:
        reasons.append("feat_split")

    working_article, article_fixed = canonicalize_leading_article(working)
    if article_fixed:
        reasons.append("leading_article")

    if working_article == target:
        return reasons or ["whitespace"]

    if working_article.lower() == target.lower():
        reasons.append("casing")
        return reasons

    # Handle leading "The " added/removed when normalizing
    w_no_the = working_article[4:] if working_article.lower().startswith("the ") else working_article
    t_no_the = target[4:] if target.lower().startswith("the ") else target
    if w_no_the.lower() == t_no_the.lower():
        reasons.append("leading_article")
        if w_no_the != t_no_the:
            reasons.append("casing")
        return reasons

    if normalize_artist_key(working_article) == normalize_artist_key(target):
        reasons.append("punctuation")
        return reasons

    reasons.append("fuzzy_match")
    return reasons


def is_mechanical_batch_safe(change_kinds: set[str], confidence_score: float) -> bool:
    """Confirmed policy: only whitespace, casing, and feat. splits at >= 95% confidence qualify."""
    if confidence_score < 95.0:
        return False
    if not change_kinds:
        return False
    allowed = {"whitespace", "casing", "feat_split", "smart_quotes"}
    return change_kinds.issubset(allowed)


def sanitize_filename_segment(value: Optional[str], fallback: str = "Unknown") -> str:
    if not value or not value.strip():
        return fallback
    cleaned = clean_whitespace(value)
    # Replace "/" specifically with "-" so "AC/DC" becomes "AC-DC" cleanly on Windows
    cleaned = cleaned.replace("/", "-").replace("\\", "-")
    cleaned = _WINDOWS_ILLEGAL_RE.sub("", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" .")
    return cleaned or fallback


def build_target_path(
    library_root_path: str,
    album_artist: str,
    album: str,
    year: Optional[int],
    disc_no: Optional[int],
    track_no: Optional[int],
    title: Optional[str],
    original_path: str,
) -> str:
    """Preview target path: <root>/Album Artist/Album (Year)/Disc-Track - Title.ext"""
    ext = Path(original_path).suffix.lower() or ".flac"
    safe_artist = sanitize_filename_segment(album_artist, "Unknown Artist")
    safe_album = sanitize_filename_segment(album, "Untitled Album")
    album_dir = f"{safe_album} ({year})" if year else safe_album

    disc_val = disc_no if (disc_no is not None and disc_no > 0) else 1
    track_str = f"{track_no:02d}" if (track_no is not None and track_no > 0) else "00"
    fallback_title = Path(original_path).stem
    safe_title = sanitize_filename_segment(title or fallback_title, "Untitled Track")
    filename = f"{disc_val}-{track_str} - {safe_title}{ext}"

    root_clean = library_root_path.rstrip("/\\")
    if root_clean:
        return f"{root_clean}/{safe_artist}/{album_dir}/{filename}"
    return f"{safe_artist}/{album_dir}/{filename}"
