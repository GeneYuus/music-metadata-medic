from __future__ import annotations

import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import httpx

MUSICBRAINZ_RELEASE_ENDPOINT = "https://musicbrainz.org/ws/2/release"
DEFAULT_USER_AGENT = "music-curator/2.0 (self-hosted; https://github.com/jellyserve/music-curator)"


@dataclass(frozen=True)
class MusicBrainzReleaseMatch:
    release_id: str
    title: str
    artist: str
    year: Optional[int]
    score: int
    track_count: Optional[int] = None
    tracklist: list[tuple[int, int, str]] = field(default_factory=list)


@dataclass(frozen=True)
class AcoustIDMatch:
    recording_id: str
    title: Optional[str]
    artist: Optional[str]
    score: float


def _parse_release_year(date_str: Optional[str]) -> Optional[int]:
    if not date_str:
        return None
    m = re.search(r"(\d{4})", str(date_str))
    if not m:
        return None
    yr = int(m.group(1))
    return yr if 1000 <= yr <= 2999 else None


def _escape_lucene(term: str) -> str:
    return re.sub(r'([+\-!(){}\[\]^"~*?:\\/])', r"\\\1", term.strip())


class MusicBrainzClient:
    """
    Rate-limited (<= 1 req/sec) read-only MusicBrainz Web Service v2 client with
    strictly allowlisted HTTPS endpoints and graceful offline fallback.
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        min_interval_sec: float = 1.05,
        timeout_sec: float = 6.0,
        user_agent: Optional[str] = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.enabled = enabled
        self.min_interval_sec = max(1.0, float(min_interval_sec))
        self.timeout_sec = float(timeout_sec)
        self.user_agent = user_agent or os.environ.get("MUSICBRAINZ_USER_AGENT", DEFAULT_USER_AGENT)
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._transport = transport
        self._lock = threading.Lock()
        self._last_request_at: Optional[float] = None
        self._cache: dict[tuple[str, str], Optional[MusicBrainzReleaseMatch]] = {}

    def _wait_rate_limit(self) -> None:
        with self._lock:
            now = self._clock()
            if self._last_request_at is not None:
                elapsed = now - self._last_request_at
                if elapsed < self.min_interval_sec:
                    self._sleep(self.min_interval_sec - elapsed)
            self._last_request_at = self._clock()

    def lookup_release(
        self,
        artist: str,
        album: str,
        track_count: Optional[int] = None,
    ) -> Optional[MusicBrainzReleaseMatch]:
        """Search MusicBrainz for a canonical release; gracefully returns None if offline/disabled."""
        if not self.enabled:
            return None
        clean_artist = artist.strip()
        clean_album = album.strip()
        if not clean_album:
            return None

        cache_key = (clean_artist.lower(), clean_album.lower())
        if cache_key in self._cache:
            return self._cache[cache_key]

        query_parts = [f'release:"{_escape_lucene(clean_album)}"']
        if clean_artist and clean_artist.lower() not in {"unknown artist", "various artists"}:
            query_parts.append(f'artist:"{_escape_lucene(clean_artist)}"')
        query = " AND ".join(query_parts)

        self._wait_rate_limit()

        try:
            with httpx.Client(
                timeout=self.timeout_sec,
                headers={"User-Agent": self.user_agent, "Accept": "application/json"},
                transport=self._transport,
            ) as client:
                resp = client.get(
                    MUSICBRAINZ_RELEASE_ENDPOINT,
                    params={"query": query, "fmt": "json", "limit": "5"},
                )
                if resp.status_code != 200:
                    self._cache[cache_key] = None
                    return None
                data = resp.json()
        except (httpx.HTTPError, OSError, ValueError):
            self._cache[cache_key] = None
            return None

        releases = data.get("releases") if isinstance(data, dict) else None
        if not isinstance(releases, list) or not releases:
            self._cache[cache_key] = None
            return None

        # Rank candidate releases by MB score and track count proximity
        best_match: Optional[MusicBrainzReleaseMatch] = None
        best_rank = -1.0
        for rel in releases:
            if not isinstance(rel, dict):
                continue
            mbid = str(rel.get("id") or "").strip()
            title = str(rel.get("title") or "").strip()
            if not mbid or not title:
                continue
            try:
                score = int(rel.get("score", 0))
            except (TypeError, ValueError):
                score = 0
            if score < 75:
                continue

            credits = rel.get("artist-credit") or []
            artist_name = clean_artist
            if isinstance(credits, list) and credits:
                joined = "".join(
                    str(c.get("name") or (c.get("artist") or {}).get("name") or "") + str(c.get("joinphrase") or "")
                    for c in credits
                    if isinstance(c, dict)
                ).strip()
                if joined:
                    artist_name = joined

            year = _parse_release_year(rel.get("date"))
            rel_track_count = rel.get("track-count")
            try:
                rel_tc = int(rel_track_count) if rel_track_count is not None else None
            except (TypeError, ValueError):
                rel_tc = None

            rank = float(score)
            if track_count and rel_tc and rel_tc == track_count:
                rank += 10.0

            if rank > best_rank:
                best_rank = rank
                best_match = MusicBrainzReleaseMatch(
                    release_id=mbid,
                    title=title,
                    artist=artist_name,
                    year=year,
                    score=score,
                    track_count=rel_tc,
                )

        self._cache[cache_key] = best_match
        return best_match


def lookup_acoustid_readonly(
    file_path: str | Path,
    *,
    enabled: bool = False,
    api_key: Optional[str] = None,
) -> Optional[AcoustIDMatch]:
    """
    Optional read-only AcoustID (fpcalc / pyacoustid) fallback for untagged tracks.
    Gracefully returns None if disabled, offline, unconfigured, or fpcalc is absent.
    """
    if not enabled:
        return None
    key = api_key or os.environ.get("ACOUSTID_API_KEY", "").strip()
    if not key:
        return None
    if shutil.which("fpcalc") is None:
        return None

    try:
        import acoustid  # type: ignore[import-not-found]
    except ImportError:
        return None

    target = Path(file_path)
    if not target.exists() or not target.is_file():
        return None

    try:
        for score, recording_id, title, artist in acoustid.match(key, str(target)):
            if score and float(score) >= 0.8 and recording_id:
                return AcoustIDMatch(
                    recording_id=str(recording_id),
                    title=str(title) if title else None,
                    artist=str(artist) if artist else None,
                    score=round(float(score) * 100.0, 1),
                )
    except Exception:
        return None
    return None
