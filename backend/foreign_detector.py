from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Sequence

# ---------------------------------------------------------------------------
# ISO 639-2 Language Normalization & Display Names
# ---------------------------------------------------------------------------

ISO639_TO_CANONICAL: dict[str, str] = {
    # English
    "en": "eng",
    "eng": "eng",
    "english": "eng",
    # Japanese
    "ja": "jpn",
    "jp": "jpn",
    "jpn": "jpn",
    "japanese": "jpn",
    # Korean
    "ko": "kor",
    "kr": "kor",
    "kor": "kor",
    "korean": "kor",
    # French
    "fr": "fra",
    "fra": "fra",
    "fre": "fra",
    "french": "fra",
    # Italian
    "it": "ita",
    "ita": "ita",
    "italian": "ita",
    # Spanish
    "es": "spa",
    "spa": "spa",
    "spanish": "spa",
    "castilian": "spa",
    # German
    "de": "deu",
    "deu": "deu",
    "ger": "deu",
    "german": "deu",
    # Chinese / Mandarin / Cantonese
    "zh": "zho",
    "zho": "zho",
    "chi": "zho",
    "cmn": "zho",
    "yue": "zho",
    "chinese": "zho",
    "mandarin": "zho",
    "cantonese": "zho",
    # Russian
    "ru": "rus",
    "rus": "rus",
    "russian": "rus",
    # Portuguese
    "pt": "por",
    "por": "por",
    "portuguese": "por",
    # Hindi
    "hi": "hin",
    "hin": "hin",
    "hindi": "hin",
    # Swedish
    "sv": "swe",
    "swe": "swe",
    "swedish": "swe",
    # Danish
    "da": "dan",
    "dan": "dan",
    "danish": "dan",
    # Norwegian
    "no": "nor",
    "nb": "nor",
    "nn": "nor",
    "nor": "nor",
    "nob": "nor",
    "nno": "nor",
    "norwegian": "nor",
    # Polish
    "pl": "pol",
    "pol": "pol",
    "polish": "pol",
    # Thai
    "th": "tha",
    "tha": "tha",
    "thai": "tha",
    # Turkish
    "tr": "tur",
    "tur": "tur",
    "turkish": "tur",
    # Arabic
    "ar": "ara",
    "ara": "ara",
    "arabic": "ara",
    # Dutch
    "nl": "nld",
    "nld": "nld",
    "dut": "nld",
    "dutch": "nld",
    "flemish": "nld",
    # Czech
    "cs": "ces",
    "ces": "ces",
    "cze": "ces",
    "czech": "ces",
    # Hungarian
    "hu": "hun",
    "hun": "hun",
    "hungarian": "hun",
    # Finnish
    "fi": "fin",
    "fin": "fin",
    "finnish": "fin",
    # Greek
    "el": "ell",
    "ell": "ell",
    "gre": "ell",
    "greek": "ell",
    # Hebrew
    "he": "heb",
    "iw": "heb",
    "heb": "heb",
    "hebrew": "heb",
    # Indonesian
    "id": "ind",
    "ind": "ind",
    "indonesian": "ind",
    # Vietnamese
    "vi": "vie",
    "vie": "vie",
    "vietnamese": "vie",
    # Persian / Farsi
    "fa": "fas",
    "fas": "fas",
    "per": "fas",
    "persian": "fas",
    "farsi": "fas",
    # Ukrainian
    "uk": "ukr",
    "ukr": "ukr",
    "ukrainian": "ukr",
    # Romanian
    "ro": "ron",
    "ron": "ron",
    "rum": "ron",
    "romanian": "ron",
    # Tagalog / Filipino
    "tl": "tgl",
    "fil": "tgl",
    "tgl": "tgl",
    "tagalog": "tgl",
    "filipino": "tgl",
    # Tamil / Telugu
    "ta": "tam",
    "tam": "tam",
    "tamil": "tam",
    "te": "tel",
    "tel": "tel",
    "telugu": "tel",
    # Malay
    "ms": "msa",
    "msa": "msa",
    "may": "msa",
    "malay": "msa",
    # Icelandic
    "is": "isl",
    "isl": "isl",
    "ice": "isl",
    "icelandic": "isl",
    # Slovak
    "sk": "slk",
    "slk": "slk",
    "slo": "slk",
    "slovak": "slk",
    # Croatian / Serbian
    "hr": "hrv",
    "hrv": "hrv",
    "croatian": "hrv",
    "sr": "srp",
    "srp": "srp",
    "serbian": "srp",
    # Catalan
    "ca": "cat",
    "cat": "cat",
    "catalan": "cat",
    # Undetermined / Unknown
    "und": "und",
    "unk": "und",
    "unknown": "und",
    "none": "und",
    "zxx": "und",
    "mul": "und",
    "original": "und",
}

LANGUAGE_DISPLAY_NAMES: dict[str, str] = {
    "eng": "English",
    "jpn": "Japanese",
    "kor": "Korean",
    "fra": "French",
    "ita": "Italian",
    "spa": "Spanish",
    "deu": "German",
    "zho": "Chinese",
    "rus": "Russian",
    "por": "Portuguese",
    "hin": "Hindi",
    "swe": "Swedish",
    "dan": "Danish",
    "nor": "Norwegian",
    "pol": "Polish",
    "tha": "Thai",
    "tur": "Turkish",
    "ara": "Arabic",
    "nld": "Dutch",
    "ces": "Czech",
    "hun": "Hungarian",
    "fin": "Finnish",
    "ell": "Greek",
    "heb": "Hebrew",
    "ind": "Indonesian",
    "vie": "Vietnamese",
    "fas": "Persian",
    "ukr": "Ukrainian",
    "ron": "Romanian",
    "tgl": "Tagalog",
    "tam": "Tamil",
    "tel": "Telugu",
    "msa": "Malay",
    "isl": "Icelandic",
    "slk": "Slovak",
    "hrv": "Croatian",
    "srp": "Serbian",
    "cat": "Catalan",
    "und": "Undetermined",
}

COUNTRY_TO_LANGUAGE: dict[str, str] = {
    "united states": "eng",
    "united states of america": "eng",
    "usa": "eng",
    "us": "eng",
    "united kingdom": "eng",
    "uk": "eng",
    "great britain": "eng",
    "england": "eng",
    "canada": "eng",
    "australia": "eng",
    "new zealand": "eng",
    "ireland": "eng",
    "japan": "jpn",
    "south korea": "kor",
    "korea": "kor",
    "republic of korea": "kor",
    "france": "fra",
    "italy": "ita",
    "germany": "deu",
    "west germany": "deu",
    "austria": "deu",
    "spain": "spa",
    "mexico": "spa",
    "argentina": "spa",
    "colombia": "spa",
    "chile": "spa",
    "china": "zho",
    "hong kong": "zho",
    "taiwan": "zho",
    "russia": "rus",
    "soviet union": "rus",
    "brazil": "por",
    "portugal": "por",
    "india": "hin",
    "sweden": "swe",
    "denmark": "dan",
    "norway": "nor",
    "poland": "pol",
    "thailand": "tha",
    "turkey": "tur",
    "netherlands": "nld",
    "czech republic": "ces",
    "czechia": "ces",
    "hungary": "hun",
    "finland": "fin",
    "greece": "ell",
    "israel": "heb",
    "indonesia": "ind",
    "vietnam": "vie",
    "iran": "fas",
    "ukraine": "ukr",
    "romania": "ron",
    "philippines": "tgl",
    "iceland": "isl",
}

LOSSLESS_AUDIO_CODECS: frozenset[str] = frozenset(
    {
        "truehd",
        "flac",
        "alac",
        "mlp",
        "wavpack",
        "pcm_s16le",
        "pcm_s16be",
        "pcm_s24le",
        "pcm_s24be",
        "pcm_s32le",
        "pcm_s32be",
        "pcm_f32le",
        "pcm_bluray",
        "pcm_dvd",
    }
)

FILENAME_LANG_CUES: tuple[tuple[re.Pattern[str], Optional[str], str], ...] = (
    (re.compile(r"(?:^|[\s._\-\[\(])(JPN|JAPANESE|JAP)(?:$|[\s._\-\]\)])", re.I), "jpn", "filename cue JPN"),
    (re.compile(r"(?:^|[\s._\-\[\(])(ANIME)(?:$|[\s._\-\]\)])", re.I), "jpn", "filename cue ANIME"),
    (re.compile(r"(?:^|[\s._\-\[\(])(KOR|KOREAN)(?:$|[\s._\-\]\)])", re.I), "kor", "filename cue KOR"),
    (re.compile(r"(?:^|[\s._\-\[\(])(ITA|ITALIAN)(?:$|[\s._\-\]\)])", re.I), "ita", "filename cue ITA"),
    (re.compile(r"(?:^|[\s._\-\[\(])(FRE|FRA|FRENCH|VFF|VFQ)(?:$|[\s._\-\]\)])", re.I), "fra", "filename cue FRA"),
    (re.compile(r"(?:^|[\s._\-\[\(])(GER|DEU|GERMAN)(?:$|[\s._\-\]\)])", re.I), "deu", "filename cue DEU"),
    (re.compile(r"(?:^|[\s._\-\[\(])(SPA|ESP|SPANISH|LATINO)(?:$|[\s._\-\]\)])", re.I), "spa", "filename cue SPA"),
    (re.compile(r"(?:^|[\s._\-\[\(])(CHI|ZHO|MANDARIN|CANTONESE)(?:$|[\s._\-\]\)])", re.I), "zho", "filename cue ZHO"),
    (re.compile(r"(?:^|[\s._\-\[\(])(RUS|RUSSIAN)(?:$|[\s._\-\]\)])", re.I), "rus", "filename cue RUS"),
    (re.compile(r"(?:^|[\s._\-\[\(])(HIN|HINDI)(?:$|[\s._\-\]\)])", re.I), "hin", "filename cue HIN"),
    (re.compile(r"(?:^|[\s._\-\[\(])(DUAL[\s._\-]?AUDIO|DUAL)(?:$|[\s._\-\]\)])", re.I), None, "filename cue DUAL"),
)

MAX_NFO_BYTES = 512 * 1024  # 512 KiB safety cap for local .nfo XML parsing


def normalize_language_code(raw: Optional[str]) -> str:
    """Normalize a language name, ISO 639-1, or ISO 639-2 code into canonical ISO 639-2/T."""
    if not raw:
        return "und"
    cleaned = raw.strip().lower()
    if not cleaned:
        return "und"

    # Direct match first (e.g., "Japanese", "jpn", "en")
    if cleaned in ISO639_TO_CANONICAL:
        return ISO639_TO_CANONICAL[cleaned]

    # Strip region/script suffixes like "en-US", "zh-Hans", "pt_BR"
    primary = re.split(r"[\-_/\s(]", cleaned, maxsplit=1)[0].strip()
    if primary in ISO639_TO_CANONICAL:
        return ISO639_TO_CANONICAL[primary]

    # Accept well-formed 3-letter ISO 639-2 codes even if outside the common table
    if re.fullmatch(r"[a-z]{3}", primary):
        return primary

    return "und"


def language_display_name(code: Optional[str]) -> str:
    norm = normalize_language_code(code)
    return LANGUAGE_DISPLAY_NAMES.get(norm, norm.upper())


def is_lossless_audio_stream(stream: dict[str, Any]) -> bool:
    codec = str(stream.get("codec_name") or "").strip().lower()
    profile = str(stream.get("profile") or "").strip().lower()
    if codec in LOSSLESS_AUDIO_CODECS or codec.startswith("pcm_"):
        return True
    if codec in {"dts", "dca"} and ("ma" in profile or "hd" in profile):
        return True
    return False


def _detect_script_language(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    for ch in text:
        code = ord(ch)
        if 0x3040 <= code <= 0x30FF:  # Hiragana / Katakana
            return "jpn"
        if 0xAC00 <= code <= 0xD7AF or 0x1100 <= code <= 0x11FF:  # Hangul
            return "kor"
        if 0x0400 <= code <= 0x04FF:  # Cyrillic
            return "rus"
        if 0x0600 <= code <= 0x06FF:  # Arabic
            return "ara"
        if 0x0900 <= code <= 0x097F:  # Devanagari
            return "hin"
        if 0x0E00 <= code <= 0x0E7F:  # Thai
            return "tha"
    for ch in text:
        code = ord(ch)
        if 0x4E00 <= code <= 0x9FFF:  # CJK Unified Ideographs
            return "zho"
    return None


def _language_from_countries(countries: Sequence[str]) -> Optional[str]:
    for country in countries:
        norm = country.strip().lower()
        if norm in COUNTRY_TO_LANGUAGE:
            return COUNTRY_TO_LANGUAGE[norm]
    return None


@dataclass(frozen=True)
class NfoMetadata:
    origin_lang: Optional[str] = None
    original_title: Optional[str] = None
    title: Optional[str] = None
    countries: tuple[str, ...] = ()
    tmdb_id: Optional[int] = None
    tvdb_id: Optional[int] = None
    source_path: Optional[str] = None


def read_nfo_metadata(video_path: Path) -> Optional[NfoMetadata]:
    """Read sibling Kodi/Jellyfin `.nfo` metadata safely if present."""
    candidates: list[Path] = [
        video_path.with_suffix(".nfo"),
        video_path.parent / "movie.nfo",
        video_path.parent / "tvshow.nfo",
    ]
    if video_path.parent.parent != video_path.parent:
        candidates.append(video_path.parent.parent / "tvshow.nfo")

    chosen: Optional[Path] = None
    for cand in candidates:
        try:
            if cand.is_file() and cand.stat().st_size <= MAX_NFO_BYTES:
                chosen = cand
                break
        except OSError:
            continue

    if chosen is None:
        return None

    try:
        raw_text = chosen.read_text(encoding="utf-8", errors="ignore")
        # Strip DOCTYPE/ENTITY declarations defensively before parsing
        if "<!DOCTYPE" in raw_text.upper() or "<!ENTITY" in raw_text.upper():
            return None
        root = ET.fromstring(raw_text)
    except Exception:
        return None

    def _find_text(tag: str) -> Optional[str]:
        el = root.find(tag)
        if el is not None and el.text and el.text.strip():
            return el.text.strip()
        return None

    def _parse_int(val: Optional[str]) -> Optional[int]:
        if not val:
            return None
        try:
            return int(val.strip())
        except ValueError:
            return None

    title = _find_text("title")
    original_title = _find_text("originaltitle")
    lang_raw = _find_text("originallanguage") or _find_text("language")
    countries = tuple(
        el.text.strip()
        for el in root.findall("country")
        if el.text and el.text.strip()
    )
    tmdb_id = _parse_int(_find_text("tmdbid"))
    tvdb_id = _parse_int(_find_text("tvdbid"))

    for uid in root.findall("uniqueid"):
        uid_type = (uid.attrib.get("type") or "").strip().lower()
        if uid_type == "tmdb" and tmdb_id is None:
            tmdb_id = _parse_int(uid.text)
        elif uid_type == "tvdb" and tvdb_id is None:
            tvdb_id = _parse_int(uid.text)

    origin_lang: Optional[str] = None
    if lang_raw:
        norm = normalize_language_code(lang_raw)
        if norm != "und":
            origin_lang = norm
    if origin_lang is None and original_title:
        origin_lang = _detect_script_language(original_title)
    if origin_lang is None and countries:
        origin_lang = _language_from_countries(countries)

    return NfoMetadata(
        origin_lang=origin_lang,
        original_title=original_title,
        title=title,
        countries=countries,
        tmdb_id=tmdb_id,
        tvdb_id=tvdb_id,
        source_path=chosen.as_posix(),
    )


def infer_origin_from_jellyfin_item(item: dict[str, Any]) -> Optional[str]:
    """Derive ISO 639-2 origin language from a Jellyfin item dict (ProductionLocations/OriginalTitle)."""
    if not isinstance(item, dict):
        return None
    orig_title = item.get("OriginalTitle")
    if isinstance(orig_title, str):
        script_lang = _detect_script_language(orig_title)
        if script_lang:
            return script_lang
    locations = item.get("ProductionLocations")
    if isinstance(locations, list):
        lang = _language_from_countries([str(x) for x in locations if x])
        if lang:
            return lang
    return None


@dataclass(frozen=True)
class OriginClassification:
    origin_lang: str
    origin_confidence: float
    origin_source: str
    is_foreign_film: bool
    review_required: bool
    reasons: tuple[str, ...] = field(default_factory=tuple)


def classify_video_origin(
    *,
    file_path: str | Path,
    audio_streams: Sequence[dict[str, Any]],
    arr_original_language: Optional[str] = None,
    arr_source: Optional[str] = None,  # "radarr" | "sonarr"
    jellyfin_item: Optional[dict[str, Any]] = None,
    nfo_metadata: Optional[NfoMetadata] = None,
    user_override_lang: Optional[str] = None,
) -> OriginClassification:
    """
    Multi-signal Foreign-Film Origin Classifier (Pass 4 Section 4.1).

    Priority:
      0. Manual user override (confidence 1.00)
      1. Radarr / Sonarr originalLanguage (confidence 1.00)
      2. Jellyfin API / local .nfo metadata (confidence 0.95)
      3. Embedded stream forensics & filename cues (confidence 0.70-0.90)

    Fail-safe lock:
      Whenever confidence < 0.80 OR an untracked file has `und` audio tags with no
      authoritative Radarr/Sonarr/Jellyfin/NFO/user_override match, sets
      `review_required = True` so auto-stripping is blocked until user confirms.
    """
    reasons: list[str] = []

    # 0. Explicit manual user override
    if user_override_lang:
        norm_user = normalize_language_code(user_override_lang)
        if norm_user != "und":
            reasons.append(f"Manual user override set origin language to {norm_user}")
            return OriginClassification(
                origin_lang=norm_user,
                origin_confidence=1.0,
                origin_source="user_override",
                is_foreign_film=(norm_user != "eng"),
                review_required=False,
                reasons=tuple(reasons),
            )

    # 1. Authoritative Radarr / Sonarr originalLanguage (Confidence 1.00)
    if arr_original_language:
        norm_arr = normalize_language_code(arr_original_language)
        if norm_arr != "und":
            source = arr_source if arr_source in {"radarr", "sonarr"} else "radarr"
            reasons.append(
                f"Authoritative {source.capitalize()} originalLanguage='{arr_original_language}' -> {norm_arr}"
            )
            return OriginClassification(
                origin_lang=norm_arr,
                origin_confidence=1.0,
                origin_source=source,
                is_foreign_film=(norm_arr != "eng"),
                review_required=False,
                reasons=tuple(reasons),
            )

    # 2a. Jellyfin API fallback (Confidence 0.95)
    if jellyfin_item:
        jf_lang = infer_origin_from_jellyfin_item(jellyfin_item)
        if jf_lang and jf_lang != "und":
            reasons.append(f"Jellyfin metadata inferred origin language {jf_lang}")
            return OriginClassification(
                origin_lang=jf_lang,
                origin_confidence=0.95,
                origin_source="jellyfin_api",
                is_foreign_film=(jf_lang != "eng"),
                review_required=False,
                reasons=tuple(reasons),
            )

    # 2b. Local .nfo fallback (Confidence 0.95)
    if nfo_metadata and nfo_metadata.origin_lang and nfo_metadata.origin_lang != "und":
        reasons.append(
            f"Local NFO metadata ({nfo_metadata.source_path or 'sibling .nfo'}) -> {nfo_metadata.origin_lang}"
        )
        return OriginClassification(
            origin_lang=nfo_metadata.origin_lang,
            origin_confidence=0.95,
            origin_source="nfo",
            is_foreign_film=(nfo_metadata.origin_lang != "eng"),
            review_required=False,
            reasons=tuple(reasons),
        )

    # 3. Embedded Stream Forensics & Filename Cues Fallback (Confidence 0.70-0.90)
    non_commentary = [s for s in audio_streams if not s.get("is_commentary")]
    if not non_commentary:
        reasons.append("No non-commentary audio streams found; locking for manual review")
        return OriginClassification(
            origin_lang="und",
            origin_confidence=0.0,
            origin_source="stream_heuristic",
            is_foreign_film=False,
            review_required=True,
            reasons=tuple(reasons),
        )

    normalized_langs = [normalize_language_code(s.get("language")) for s in non_commentary]
    has_und_audio = any(lang == "und" for lang in normalized_langs)

    # Filename cues
    path_str = Path(file_path).as_posix()
    cue_lang: Optional[str] = None
    has_dual_cue = False
    for pattern, lang_hint, label in FILENAME_LANG_CUES:
        if pattern.search(path_str):
            reasons.append(f"Detected {label}")
            if lang_hint is None:
                has_dual_cue = True
            elif cue_lang is None:
                cue_lang = lang_hint

    # CRITICAL FAIL-SAFE: Untracked files with `und` audio tags must lock REVIEW_REQUIRED
    if has_und_audio:
        named_non_eng = [l for l in normalized_langs if l not in {"und", "eng"}]
        if cue_lang and cue_lang != "eng":
            candidate_lang = cue_lang
            conf = 0.72
            reasons.append(
                f"Untracked file contains undetermined ('und') audio tags alongside {cue_lang} cue; locking REVIEW_REQUIRED"
            )
        elif named_non_eng:
            candidate_lang = named_non_eng[0]
            conf = 0.70
            reasons.append(
                f"Untracked file contains undetermined ('und') audio tags alongside {candidate_lang}; locking REVIEW_REQUIRED"
            )
        else:
            candidate_lang = "und"
            conf = 0.40
            reasons.append(
                "Untracked file has undetermined ('und') audio stream language tags with no Radarr/Sonarr match; locking REVIEW_REQUIRED"
            )
        return OriginClassification(
            origin_lang=candidate_lang,
            origin_confidence=conf,
            origin_source="stream_heuristic",
            is_foreign_film=(candidate_lang not in {"eng", "und"} and conf >= 0.80),
            review_required=True,
            reasons=tuple(reasons),
        )

    distinct_langs = list(dict.fromkeys(normalized_langs))
    non_eng_langs = [l for l in distinct_langs if l != "eng"]

    # Signal 3a: Non-English lossless master alongside lossy English dub -> 0.90
    non_eng_lossless = [
        normalize_language_code(s.get("language"))
        for s in non_commentary
        if normalize_language_code(s.get("language")) != "eng" and is_lossless_audio_stream(s)
    ]
    eng_lossless = [
        s
        for s in non_commentary
        if normalize_language_code(s.get("language")) == "eng" and is_lossless_audio_stream(s)
    ]
    if non_eng_lossless and not eng_lossless:
        chosen_lang = non_eng_lossless[0]
        reasons.append(
            f"Non-English lossless master ({chosen_lang}) paired with lossy/absent English track"
        )
        return OriginClassification(
            origin_lang=chosen_lang,
            origin_confidence=0.90,
            origin_source="stream_heuristic",
            is_foreign_film=True,
            review_required=False,
            reasons=tuple(reasons),
        )

    # Signal 3b: Non-English default audio[0]
    first_lang = normalized_langs[0]
    first_is_default = bool(non_commentary[0].get("is_default"))
    if first_lang != "eng" and first_is_default:
        conf = 0.90 if (cue_lang == first_lang or has_dual_cue) else 0.85
        reasons.append(f"Primary default audio stream[0] is non-English ({first_lang})")
        return OriginClassification(
            origin_lang=first_lang,
            origin_confidence=conf,
            origin_source="stream_heuristic",
            is_foreign_film=True,
            review_required=False,
            reasons=tuple(reasons),
        )

    # Signal 3c: Only non-English tracks exist
    if non_eng_langs and "eng" not in distinct_langs:
        chosen_lang = non_eng_langs[0]
        conf = 0.88 if len(non_eng_langs) == 1 else 0.78
        reasons.append(f"Only non-English audio track(s) present ({', '.join(non_eng_langs)})")
        return OriginClassification(
            origin_lang=chosen_lang,
            origin_confidence=conf,
            origin_source="stream_heuristic",
            is_foreign_film=(conf >= 0.80),
            review_required=(conf < 0.80),
            reasons=tuple(reasons),
        )

    # Signal 3d: Filename language cue matches a present non-English track
    if cue_lang and cue_lang in non_eng_langs:
        reasons.append(f"Filename cue matches embedded {cue_lang} audio track")
        return OriginClassification(
            origin_lang=cue_lang,
            origin_confidence=0.85,
            origin_source="stream_heuristic",
            is_foreign_film=True,
            review_required=False,
            reasons=tuple(reasons),
        )

    # Signal 3e: Dual-audio cue with a single non-English track alongside English
    if has_dual_cue and len(non_eng_langs) == 1:
        chosen_lang = non_eng_langs[0]
        reasons.append(f"Dual-audio filename cue with non-English track ({chosen_lang})")
        return OriginClassification(
            origin_lang=chosen_lang,
            origin_confidence=0.82,
            origin_source="stream_heuristic",
            is_foreign_film=True,
            review_required=False,
            reasons=tuple(reasons),
        )

    # Signal 3f: Pure English audio with no foreign cues
    if distinct_langs == ["eng"] and not cue_lang:
        reasons.append("All non-commentary audio tracks are tagged English ('eng')")
        return OriginClassification(
            origin_lang="eng",
            origin_confidence=0.82,
            origin_source="stream_heuristic",
            is_foreign_film=False,
            review_required=False,
            reasons=tuple(reasons),
        )

    # Signal 3g: English lossless master + foreign lossy dubs (no foreign filename cues)
    if eng_lossless and not non_eng_lossless and not cue_lang and not has_dual_cue:
        reasons.append("English lossless master paired with secondary lossy foreign tracks")
        return OriginClassification(
            origin_lang="eng",
            origin_confidence=0.82,
            origin_source="stream_heuristic",
            is_foreign_film=False,
            review_required=False,
            reasons=tuple(reasons),
        )

    # Signal 3h: Ambiguous multi-language release without authoritative Arr/NFO source
    fallback_lang = first_lang if first_lang != "und" else "und"
    reasons.append(
        f"Ambiguous multi-language audio ({', '.join(distinct_langs)}) without Radarr/Sonarr metadata; locking REVIEW_REQUIRED"
    )
    return OriginClassification(
        origin_lang=fallback_lang,
        origin_confidence=0.72,
        origin_source="stream_heuristic",
        is_foreign_film=False,
        review_required=True,
        reasons=tuple(reasons),
    )
