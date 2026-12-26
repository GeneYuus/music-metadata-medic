from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .clusterer import cluster_albums, cluster_artists
from .models import (
    AliasesResponse,
    ArtistAliasEntry,
    BatchApproveResponse,
    CanonicalArtistLedgerRow,
    GenerateProposalsResponse,
    ProposalCounts,
    ProposalItemRecord,
    ProposalKindFilter,
    ProposalListResponse,
    ProposalPatchRequest,
    ProposalRecord,
    ProposalStatusFilter,
)
from .musicbrainz import MusicBrainzClient, lookup_acoustid_readonly
from .normalizer import (
    build_target_path,
    clean_whitespace,
    detect_disc_from_folder,
    is_mechanical_batch_safe,
    normalize_album_display,
    normalize_artist_key,
    split_guest_credits,
)
from .scanner import parse_configured_roots


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _root_path_map() -> dict[str, str]:
    return {label: path_obj.as_posix() for label, path_obj in parse_configured_roots()}


def _compute_changed_fields(item: dict[str, Any]) -> list[str]:
    changed: list[str] = []
    pairs = [
        ("artist", item.get("current_artist"), item.get("proposed_artist")),
        ("album_artist", item.get("current_album_artist"), item.get("proposed_album_artist")),
        ("album", item.get("current_album"), item.get("proposed_album")),
        ("title", item.get("current_title"), item.get("proposed_title")),
        ("year", item.get("current_year"), item.get("proposed_year")),
        ("disc_no", item.get("current_disc_no"), item.get("proposed_disc_no")),
        ("track_no", item.get("current_track_no"), item.get("proposed_track_no")),
    ]
    for field_name, before_val, after_val in pairs:
        if before_val != after_val:
            changed.append(field_name)
    if item.get("current_path") != item.get("proposed_path"):
        changed.append("path")
    return changed


# ---------------------------------------------------------------------------
# Canonical Artist Aliases CRUD
# ---------------------------------------------------------------------------


def get_alias_lookup_map(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute(
        """
        SELECT a.alias_name, c.canonical_name
        FROM artist_aliases a
        JOIN canonical_artists c ON c.id = a.canonical_artist_id
        """
    ).fetchall()
    return {str(r["alias_name"]): str(r["canonical_name"]) for r in rows}


def _ensure_canonical_artist(conn: sqlite3.Connection, canonical_name: str) -> int:
    cleaned = clean_whitespace(canonical_name)
    if not cleaned:
        raise ValueError("canonical_name cannot be empty")
    norm_key = normalize_artist_key(cleaned) or cleaned.lower()
    now = _utc_now()

    existing = conn.execute(
        "SELECT id, canonical_name FROM canonical_artists WHERE canonical_name = ? OR normalized_key = ?",
        (cleaned, norm_key),
    ).fetchone()
    if existing:
        if existing["canonical_name"] != cleaned:
            conn.execute(
                "UPDATE canonical_artists SET canonical_name = ?, updated_at = ? WHERE id = ?",
                (cleaned, now, existing["id"]),
            )
        return int(existing["id"])

    cur = conn.execute(
        """
        INSERT INTO canonical_artists (canonical_name, normalized_key, created_at, updated_at)
        VALUES (?, ?, ?, ?)
        """,
        (cleaned, norm_key, now, now),
    )
    return int(cur.lastrowid)


def upsert_alias_mapping(
    conn: sqlite3.Connection,
    canonical_name: str,
    alias_name: str,
    source: str = "user",
) -> ArtistAliasEntry:
    clean_canonical = clean_whitespace(canonical_name)
    clean_alias = clean_whitespace(alias_name)
    if not clean_canonical or not clean_alias:
        raise ValueError("Both canonical_name and alias_name are required")

    canonical_id = _ensure_canonical_artist(conn, clean_canonical)
    norm_alias = normalize_artist_key(clean_alias) or clean_alias.lower()
    now = _utc_now()

    existing = conn.execute(
        "SELECT id FROM artist_aliases WHERE alias_name = ?",
        (clean_alias,),
    ).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE artist_aliases
            SET canonical_artist_id = ?, normalized_alias = ?, source = ?
            WHERE id = ?
            """,
            (canonical_id, norm_alias, source, existing["id"]),
        )
        alias_id = int(existing["id"])
    else:
        cur = conn.execute(
            """
            INSERT INTO artist_aliases (canonical_artist_id, alias_name, normalized_alias, source, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (canonical_id, clean_alias, norm_alias, source, now),
        )
        alias_id = int(cur.lastrowid)

    conn.execute(
        "UPDATE canonical_artists SET updated_at = ? WHERE id = ?",
        (now, canonical_id),
    )

    row = conn.execute(
        """
        SELECT a.id, a.canonical_artist_id, c.canonical_name, a.alias_name,
               a.normalized_alias, a.source, a.created_at
        FROM artist_aliases a
        JOIN canonical_artists c ON c.id = a.canonical_artist_id
        WHERE a.id = ?
        """,
        (alias_id,),
    ).fetchone()
    return ArtistAliasEntry(
        id=int(row["id"]),
        canonical_artist_id=int(row["canonical_artist_id"]),
        canonical_name=str(row["canonical_name"]),
        alias_name=str(row["alias_name"]),
        normalized_alias=str(row["normalized_alias"]),
        source=str(row["source"]),
        created_at=str(row["created_at"]),
    )


def update_alias_entry(
    conn: sqlite3.Connection,
    alias_id: int,
    canonical_name: Optional[str] = None,
    alias_name: Optional[str] = None,
) -> Optional[ArtistAliasEntry]:
    existing = conn.execute(
        """
        SELECT a.id, a.canonical_artist_id, a.alias_name, a.source, c.canonical_name
        FROM artist_aliases a
        JOIN canonical_artists c ON c.id = a.canonical_artist_id
        WHERE a.id = ?
        """,
        (alias_id,),
    ).fetchone()
    if not existing:
        return None

    next_canonical = clean_whitespace(canonical_name) if canonical_name else str(existing["canonical_name"])
    next_alias = clean_whitespace(alias_name) if alias_name else str(existing["alias_name"])
    if not next_canonical or not next_alias:
        raise ValueError("Canonical name and alias name cannot be blank")

    old_canonical_id = int(existing["canonical_artist_id"])
    new_canonical_id = _ensure_canonical_artist(conn, next_canonical)
    norm_alias = normalize_artist_key(next_alias) or next_alias.lower()
    now = _utc_now()

    conn.execute(
        """
        UPDATE artist_aliases
        SET canonical_artist_id = ?, alias_name = ?, normalized_alias = ?
        WHERE id = ?
        """,
        (new_canonical_id, next_alias, norm_alias, alias_id),
    )
    conn.execute(
        "UPDATE canonical_artists SET updated_at = ? WHERE id = ?",
        (now, new_canonical_id),
    )

    if old_canonical_id != new_canonical_id:
        remaining = conn.execute(
            "SELECT COUNT(*) FROM artist_aliases WHERE canonical_artist_id = ?",
            (old_canonical_id,),
        ).fetchone()[0]
        if int(remaining) == 0:
            conn.execute("DELETE FROM canonical_artists WHERE id = ?", (old_canonical_id,))

    row = conn.execute(
        """
        SELECT a.id, a.canonical_artist_id, c.canonical_name, a.alias_name,
               a.normalized_alias, a.source, a.created_at
        FROM artist_aliases a
        JOIN canonical_artists c ON c.id = a.canonical_artist_id
        WHERE a.id = ?
        """,
        (alias_id,),
    ).fetchone()
    return ArtistAliasEntry(
        id=int(row["id"]),
        canonical_artist_id=int(row["canonical_artist_id"]),
        canonical_name=str(row["canonical_name"]),
        alias_name=str(row["alias_name"]),
        normalized_alias=str(row["normalized_alias"]),
        source=str(row["source"]),
        created_at=str(row["created_at"]),
    )


def delete_alias_entry(conn: sqlite3.Connection, alias_id: int) -> bool:
    row = conn.execute(
        "SELECT id, canonical_artist_id FROM artist_aliases WHERE id = ?",
        (alias_id,),
    ).fetchone()
    if not row:
        return False
    canonical_id = int(row["canonical_artist_id"])
    conn.execute("DELETE FROM artist_aliases WHERE id = ?", (alias_id,))
    remaining = conn.execute(
        "SELECT COUNT(*) FROM artist_aliases WHERE canonical_artist_id = ?",
        (canonical_id,),
    ).fetchone()[0]
    if int(remaining) == 0:
        conn.execute("DELETE FROM canonical_artists WHERE id = ?", (canonical_id,))
    return True


def list_aliases(conn: sqlite3.Connection, q: str = "") -> AliasesResponse:
    canon_rows = conn.execute(
        """
        SELECT id, canonical_name, normalized_key, updated_at
        FROM canonical_artists
        ORDER BY LOWER(canonical_name) ASC
        """
    ).fetchall()
    alias_rows = conn.execute(
        """
        SELECT a.id, a.canonical_artist_id, c.canonical_name, a.alias_name,
               a.normalized_alias, a.source, a.created_at
        FROM artist_aliases a
        JOIN canonical_artists c ON c.id = a.canonical_artist_id
        ORDER BY LOWER(a.alias_name) ASC
        """
    ).fetchall()

    by_canon: dict[int, list[ArtistAliasEntry]] = defaultdict(list)
    for r in alias_rows:
        by_canon[int(r["canonical_artist_id"])].append(
            ArtistAliasEntry(
                id=int(r["id"]),
                canonical_artist_id=int(r["canonical_artist_id"]),
                canonical_name=str(r["canonical_name"]),
                alias_name=str(r["alias_name"]),
                normalized_alias=str(r["normalized_alias"]),
                source=str(r["source"]),
                created_at=str(r["created_at"]),
            )
        )

    q_norm = q.strip().lower()
    items: list[CanonicalArtistLedgerRow] = []
    total_aliases = 0
    for c in canon_rows:
        cid = int(c["id"])
        aliases = by_canon.get(cid, [])
        if q_norm:
            matches_canon = q_norm in str(c["canonical_name"]).lower()
            matches_alias = any(q_norm in a.alias_name.lower() for a in aliases)
            if not (matches_canon or matches_alias):
                continue
        items.append(
            CanonicalArtistLedgerRow(
                canonical_artist_id=cid,
                canonical_name=str(c["canonical_name"]),
                normalized_key=str(c["normalized_key"]),
                variant_count=len(aliases),
                aliases=aliases,
                updated_at=str(c["updated_at"]),
            )
        )
        total_aliases += len(aliases)

    return AliasesResponse(
        items=items,
        total_canonical=len(items),
        total_aliases=total_aliases,
    )


# ---------------------------------------------------------------------------
# Proposal Counts & Serialization
# ---------------------------------------------------------------------------


def get_proposal_counts(conn: sqlite3.Connection) -> ProposalCounts:
    rows = conn.execute(
        "SELECT status, COUNT(*) AS cnt FROM proposals GROUP BY status"
    ).fetchall()
    counts_map = {str(r["status"]): int(r["cnt"]) for r in rows}
    batch_row = conn.execute(
        "SELECT COUNT(*) FROM proposals WHERE status = 'pending' AND batch_eligible = 1 AND confidence_score >= 95.0"
    ).fetchone()
    batch_eligible = int(batch_row[0]) if batch_row else 0
    total = sum(counts_map.values())
    return ProposalCounts(
        all=total,
        pending=counts_map.get("pending", 0),
        approved=counts_map.get("approved", 0),
        edited=counts_map.get("edited", 0),
        skipped=counts_map.get("skipped", 0),
        applied=counts_map.get("applied", 0),
        batch_eligible_pending=batch_eligible,
    )


def _hydrate_proposals(
    conn: sqlite3.Connection,
    proposal_rows: list[sqlite3.Row],
) -> list[ProposalRecord]:
    if not proposal_rows:
        return []
    proposal_ids = [int(r["id"]) for r in proposal_rows]
    placeholders = ",".join("?" for _ in proposal_ids)
    item_rows = conn.execute(
        f"""
        SELECT id, proposal_id, track_id, library_root, current_path, proposed_path,
               current_artist, proposed_artist, current_album_artist, proposed_album_artist,
               current_album, proposed_album, current_title, proposed_title,
               current_year, proposed_year, current_disc_no, proposed_disc_no,
               current_track_no, proposed_track_no, changed_fields_json
        FROM proposal_items
        WHERE proposal_id IN ({placeholders})
        ORDER BY proposal_id, COALESCE(proposed_disc_no, 1), COALESCE(proposed_track_no, 9999), current_path
        """,
        proposal_ids,
    ).fetchall()

    items_by_pid: dict[int, list[ProposalItemRecord]] = defaultdict(list)
    for ir in item_rows:
        items_by_pid[int(ir["proposal_id"])].append(
            ProposalItemRecord(
                id=int(ir["id"]),
                proposal_id=int(ir["proposal_id"]),
                track_id=ir["track_id"],
                library_root=str(ir["library_root"]),
                current_path=str(ir["current_path"]),
                proposed_path=str(ir["proposed_path"]),
                current_artist=ir["current_artist"],
                proposed_artist=ir["proposed_artist"],
                current_album_artist=ir["current_album_artist"],
                proposed_album_artist=ir["proposed_album_artist"],
                current_album=ir["current_album"],
                proposed_album=ir["proposed_album"],
                current_title=ir["current_title"],
                proposed_title=ir["proposed_title"],
                current_year=ir["current_year"],
                proposed_year=ir["proposed_year"],
                current_disc_no=ir["current_disc_no"],
                proposed_disc_no=ir["proposed_disc_no"],
                current_track_no=ir["current_track_no"],
                proposed_track_no=ir["proposed_track_no"],
                changed_fields=json.loads(ir["changed_fields_json"] or "[]"),
            )
        )

    results: list[ProposalRecord] = []
    for row in proposal_rows:
        pid = int(row["id"])
        meta = json.loads(row["metadata_json"] or "{}")
        items = items_by_pid.get(pid, [])
        results.append(
            ProposalRecord(
                id=pid,
                scan_run_id=row["scan_run_id"],
                kind=row["kind"],
                entity_key=str(row["entity_key"]),
                status=row["status"],
                summary=str(row["summary"]),
                confidence_score=float(row["confidence_score"]),
                provenance_chips=json.loads(row["provenance_chips_json"] or "[]"),
                target_album_artist=row["target_album_artist"],
                target_album=row["target_album"],
                target_year=row["target_year"],
                batch_eligible=bool(row["batch_eligible"]),
                track_count=len(items),
                folder_count=int(meta.get("folder_count", len({Path(i.current_path).parent.as_posix() for i in items}))),
                is_compilation=bool(meta.get("is_compilation", False)),
                is_multi_disc=bool(meta.get("is_multi_disc", False)),
                source_variants=list(meta.get("source_variants", [])),
                musicbrainz_release_id=meta.get("musicbrainz_release_id"),
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
                items=items,
            )
        )
    return results


def list_proposals(
    conn: sqlite3.Connection,
    *,
    status: ProposalStatusFilter = "pending",
    kind: ProposalKindFilter = "all",
    q: str = "",
) -> ProposalListResponse:
    clauses: list[str] = []
    params: list[Any] = []
    if status != "all":
        clauses.append("status = ?")
        params.append(status)
    if kind != "all":
        clauses.append("kind = ?")
        params.append(kind)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT * FROM proposals
        {where_sql}
        ORDER BY
            CASE status WHEN 'pending' THEN 0 WHEN 'edited' THEN 1 WHEN 'approved' THEN 2 WHEN 'applied' THEN 3 ELSE 4 END,
            batch_eligible DESC,
            confidence_score DESC,
            id ASC
        """,
        params,
    ).fetchall()

    hydrated = _hydrate_proposals(conn, rows)
    q_norm = q.strip().lower()
    if q_norm:
        hydrated = [
            p
            for p in hydrated
            if q_norm in p.summary.lower()
            or q_norm in (p.target_album_artist or "").lower()
            or q_norm in (p.target_album or "").lower()
            or any(q_norm in chip.lower() for chip in p.provenance_chips)
            or any(q_norm in v.lower() for v in p.source_variants)
            or any(
                q_norm in item.current_path.lower()
                or q_norm in item.proposed_path.lower()
                or q_norm in (item.current_artist or "").lower()
                or q_norm in (item.current_title or "").lower()
                for item in p.items
            )
        ]

    return ProposalListResponse(
        items=hydrated,
        total=len(hydrated),
        status=status,
        kind=kind,
        counts=get_proposal_counts(conn),
    )


# ---------------------------------------------------------------------------
# Proposal Generation Pipeline (Strictly Read-Only Against /music/*)
# ---------------------------------------------------------------------------


def _build_artist_provenance(
    change_kinds: set[str],
    min_fuzzy_score: float,
    matched_via_alias: bool,
) -> tuple[list[str], float]:
    chips: list[str] = ["Album Artist normalization"]
    confidence = 97.0

    if matched_via_alias:
        chips.append("Saved alias rule")
        confidence = 99.0
    if "feat_split" in change_kinds:
        chips.append("feat. split")
        confidence = max(confidence, 96.0)
    if "leading_article" in change_kinds:
        chips.append('Leading "The " rule')
        confidence = min(confidence, 94.0)
    if "casing" in change_kinds and "fuzzy_match" not in change_kinds:
        chips.append("Casing cleanup")
        confidence = max(confidence, 98.0)
    if "whitespace" in change_kinds or "smart_quotes" in change_kinds:
        chips.append("Whitespace / quotes")
        confidence = max(confidence, 98.0)
    if "fuzzy_match" in change_kinds:
        chips.append(f"Fuzzy match {round(min_fuzzy_score)}%")
        confidence = round(min_fuzzy_score, 1)

    return chips, round(confidence, 1)


def generate_proposals(
    conn: sqlite3.Connection,
    *,
    similarity_threshold: float = 90.0,
    use_musicbrainz: bool = False,
    use_acoustid: bool = False,
    preserve_reviewed: bool = True,
    mb_client: Optional[MusicBrainzClient] = None,
) -> GenerateProposalsResponse:
    latest_run = conn.execute(
        "SELECT id FROM scan_runs WHERE status = 'completed' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not latest_run:
        return GenerateProposalsResponse(counts=get_proposal_counts(conn))

    scan_run_id = int(latest_run["id"])
    track_rows = conn.execute(
        """
        SELECT id, path, library_root, folder_path, format, artist, album_artist,
               album, title, track_no, disc_no, year, bitrate, mtime, file_size
        FROM tracks
        WHERE scan_run_id = ?
        ORDER BY library_root, folder_path, disc_no, track_no, path
        """,
        (scan_run_id,),
    ).fetchall()
    tracks = [dict(r) for r in track_rows]
    if not tracks:
        return GenerateProposalsResponse(counts=get_proposal_counts(conn))

    tracks_by_id = {int(t["id"]): t for t in tracks}
    root_paths = _root_path_map()
    alias_map = get_alias_lookup_map(conn)

    # Clear prior pending proposals (or all if preserve_reviewed=False)
    if preserve_reviewed:
        conn.execute("DELETE FROM proposals WHERE status = 'pending'")
        reviewed_keys = {
            str(r["entity_key"])
            for r in conn.execute(
                "SELECT entity_key FROM proposals WHERE status IN ('approved', 'edited', 'skipped', 'applied')"
            ).fetchall()
        }
    else:
        conn.execute("DELETE FROM proposals")
        reviewed_keys = set()

    artist_clusters, resolution_map = cluster_artists(
        tracks,
        alias_map=alias_map,
        similarity_threshold=similarity_threshold,
    )
    album_clusters = cluster_albums(tracks, resolution_map)

    client = mb_client or MusicBrainzClient(enabled=use_musicbrainz)
    now = _utc_now()

    artist_proposals_count = 0
    album_proposals_count = 0
    mb_enriched_count = 0
    acoustid_enriched_count = 0

    def _insert_proposal(
        *,
        kind: str,
        entity_key: str,
        summary: str,
        confidence_score: float,
        provenance_chips: list[str],
        target_album_artist: Optional[str],
        target_album: Optional[str],
        target_year: Optional[int],
        batch_eligible: bool,
        metadata: dict[str, Any],
        items: list[dict[str, Any]],
    ) -> None:
        cur = conn.execute(
            """
            INSERT INTO proposals (
                scan_run_id, kind, entity_key, status, summary, confidence_score,
                provenance_chips_json, target_album_artist, target_album, target_year,
                batch_eligible, metadata_json, created_at, updated_at
            ) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                scan_run_id,
                kind,
                entity_key,
                summary,
                float(confidence_score),
                json.dumps(provenance_chips),
                target_album_artist,
                target_album,
                target_year,
                1 if batch_eligible else 0,
                json.dumps(metadata),
                now,
                now,
            ),
        )
        proposal_id = int(cur.lastrowid)
        conn.executemany(
            """
            INSERT INTO proposal_items (
                proposal_id, track_id, library_root, current_path, proposed_path,
                current_artist, proposed_artist, current_album_artist, proposed_album_artist,
                current_album, proposed_album, current_title, proposed_title,
                current_year, proposed_year, current_disc_no, proposed_disc_no,
                current_track_no, proposed_track_no, changed_fields_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    proposal_id,
                    it["track_id"],
                    it["library_root"],
                    it["current_path"],
                    it["proposed_path"],
                    it["current_artist"],
                    it["proposed_artist"],
                    it["current_album_artist"],
                    it["proposed_album_artist"],
                    it["current_album"],
                    it["proposed_album"],
                    it["current_title"],
                    it["proposed_title"],
                    it["current_year"],
                    it["proposed_year"],
                    it["current_disc_no"],
                    it["proposed_disc_no"],
                    it["current_track_no"],
                    it["proposed_track_no"],
                    json.dumps(it["changed_fields"]),
                )
                for it in items
            ],
        )

    # 1. Artist Normalization Proposals
    for cluster in artist_clusters:
        if cluster.canonical_name == "Various Artists":
            continue
        entity_key = f"artist::{cluster.cluster_key}"
        if entity_key in reviewed_keys:
            continue

        # Build track items where Album Artist differs from canonical_name
        proposal_items: list[dict[str, Any]] = []
        observed_non_canonical: set[str] = set()
        effective_change_kinds: set[str] = set(cluster.change_kinds)

        for tid in cluster.track_ids:
            t = tracks_by_id.get(tid)
            if not t:
                continue
            cur_aa = t.get("album_artist")
            cur_artist = t.get("artist")

            # Do not rewrite tracks that belong to a compilation with Various Artists album_artist
            if cur_aa and cur_aa.strip().lower() in {"various artists", "va", "various"}:
                continue

            # Only include tracks whose Album Artist is missing/noisy or differs from canonical
            if cur_aa == cluster.canonical_name:
                continue

            # Track Artist MUST preserve featured/guest credits!
            proposed_artist = cur_artist
            if cur_artist:
                split_info = split_guest_credits(cur_artist)
                if not split_info.was_split and cur_artist in cluster.variants and cur_artist != cluster.canonical_name:
                    # Clean pure spelling/casing variant on track artist only when no guest credit exists
                    proposed_artist = cluster.canonical_name

            if cur_aa:
                observed_non_canonical.add(cur_aa)
            elif cur_artist:
                observed_non_canonical.add(cur_artist)

            lib_root = str(t["library_root"])
            root_prefix = root_paths.get(lib_root, f"/music/{lib_root}")
            alb_display = normalize_album_display(t.get("album")) or Path(str(t["folder_path"])).name
            disc_val = t.get("disc_no") or detect_disc_from_folder(str(t["folder_path"])) or 1
            proposed_path = build_target_path(
                root_prefix,
                cluster.canonical_name,
                alb_display,
                t.get("year"),
                disc_val,
                t.get("track_no"),
                t.get("title"),
                str(t["path"]),
            )
            item_dict = {
                "track_id": tid,
                "library_root": lib_root,
                "current_path": str(t["path"]),
                "proposed_path": proposed_path,
                "current_artist": cur_artist,
                "proposed_artist": proposed_artist,
                "current_album_artist": cur_aa,
                "proposed_album_artist": cluster.canonical_name,
                "current_album": t.get("album"),
                "proposed_album": t.get("album"),
                "current_title": t.get("title"),
                "proposed_title": t.get("title"),
                "current_year": t.get("year"),
                "proposed_year": t.get("year"),
                "current_disc_no": t.get("disc_no"),
                "proposed_disc_no": t.get("disc_no"),
                "current_track_no": t.get("track_no"),
                "proposed_track_no": t.get("track_no"),
            }
            item_dict["changed_fields"] = _compute_changed_fields(item_dict)
            if item_dict["changed_fields"]:
                proposal_items.append(item_dict)

        if not proposal_items:
            continue

        chips, confidence = _build_artist_provenance(
            effective_change_kinds,
            cluster.min_fuzzy_score,
            cluster.matched_via_alias,
        )
        # Strict confirmed policy: batch_eligible only for whitespace/casing/feat. splits >= 95%
        batch_safe = is_mechanical_batch_safe(effective_change_kinds, confidence)

        variant_count = len(cluster.variants)
        if "feat_split" in effective_change_kinds and len(effective_change_kinds) <= 2:
            summary = (
                f"Separate guest credits into {cluster.canonical_name} "
                f"across {len(proposal_items)} track{'s' if len(proposal_items) != 1 else ''}"
            )
        elif variant_count > 1:
            summary = (
                f"Merge {variant_count} artist variants into {cluster.canonical_name} "
                f"({len(proposal_items)} track{'s' if len(proposal_items) != 1 else ''})"
            )
        else:
            summary = (
                f"Normalize Album Artist to {cluster.canonical_name} "
                f"across {len(proposal_items)} track{'s' if len(proposal_items) != 1 else ''}"
            )

        _insert_proposal(
            kind="artist_normalization",
            entity_key=entity_key,
            summary=summary,
            confidence_score=confidence,
            provenance_chips=chips,
            target_album_artist=cluster.canonical_name,
            target_album=None,
            target_year=None,
            batch_eligible=batch_safe,
            metadata={
                "source_variants": sorted(observed_non_canonical),
                "change_kinds": sorted(effective_change_kinds),
                "folder_count": len({Path(i["current_path"]).parent.as_posix() for i in proposal_items}),
            },
            items=proposal_items,
        )
        artist_proposals_count += 1

    # 2. Album Consolidation & Verification Proposals
    for a_cluster in album_clusters:
        entity_key = f"album::{a_cluster.cluster_key}"
        if entity_key in reviewed_keys:
            continue

        # Only propose album consolidation when there is an actual album-level issue or tag/path drift
        needs_album_action = (
            len(a_cluster.distinct_folders) > 1
            or len(a_cluster.distinct_album_artists) > 1
            or a_cluster.is_compilation
            or bool(a_cluster.change_kinds)
            or any(not t.get("album_artist") for t in a_cluster.tracks)
        )
        if not needs_album_action:
            continue

        target_aa = a_cluster.target_album_artist
        target_album = a_cluster.target_album
        target_year = a_cluster.target_year
        chips = list(a_cluster.provenance_chips)
        confidence = a_cluster.confidence_score
        mb_release_id: Optional[str] = None

        # Opt-in external enrichment for low-confidence or fragmented album clusters
        if use_musicbrainz and (confidence < 94.0 or len(a_cluster.distinct_folders) > 1 or target_year is None):
            mb_match = client.lookup_release(
                artist=target_aa,
                album=target_album,
                track_count=len(a_cluster.tracks),
            )
            if mb_match:
                mb_release_id = mb_match.release_id
                target_album = mb_match.title or target_album
                if mb_match.year:
                    target_year = mb_match.year
                if not a_cluster.is_compilation and mb_match.artist:
                    target_aa = mb_match.artist
                chips.append(f"MusicBrainz {mb_match.release_id[:8]}")
                confidence = round(max(confidence, min(98.0, float(mb_match.score))), 1)
                mb_enriched_count += 1

        # Optional AcoustID fallback strictly for untagged tracks when user enabled it
        acoustid_hit = False
        if use_acoustid:
            for t in a_cluster.tracks:
                if not t.get("artist") or not t.get("title"):
                    aid_match = lookup_acoustid_readonly(t["path"], enabled=True)
                    if aid_match:
                        acoustid_hit = True
                        acoustid_enriched_count += 1
                        if aid_match.artist and target_aa == "Unknown Artist":
                            target_aa = aid_match.artist
                        chips.append(f"AcoustID {round(aid_match.score)}%")
                        break

        # Build per-track diff items enforcing uniform Album Artist, Album, Year, Disc & Track numbers
        root_prefix = root_paths.get(a_cluster.library_root, f"/music/{a_cluster.library_root}")
        items: list[dict[str, Any]] = []
        disc_track_counters: dict[int, int] = defaultdict(int)
        has_any_tag_change = False

        for t in a_cluster.tracks:
            inferred_disc = t.get("disc_no") or detect_disc_from_folder(str(t["folder_path"])) or 1
            disc_track_counters[int(inferred_disc)] += 1
            inferred_track = t.get("track_no") or disc_track_counters[int(inferred_disc)]

            # Always preserve track-level Artist (including guest credits and compilation artists)
            proposed_artist = t.get("artist")
            proposed_path = build_target_path(
                root_prefix,
                target_aa,
                target_album,
                target_year,
                int(inferred_disc),
                int(inferred_track),
                t.get("title"),
                str(t["path"]),
            )
            item_dict = {
                "track_id": int(t["id"]),
                "library_root": a_cluster.library_root,
                "current_path": str(t["path"]),
                "proposed_path": proposed_path,
                "current_artist": t.get("artist"),
                "proposed_artist": proposed_artist,
                "current_album_artist": t.get("album_artist"),
                "proposed_album_artist": target_aa,
                "current_album": t.get("album"),
                "proposed_album": target_album,
                "current_title": t.get("title"),
                "proposed_title": t.get("title"),
                "current_year": t.get("year"),
                "proposed_year": target_year,
                "current_disc_no": t.get("disc_no"),
                "proposed_disc_no": int(inferred_disc) if (a_cluster.is_multi_disc or t.get("disc_no")) else None,
                "current_track_no": t.get("track_no"),
                "proposed_track_no": int(inferred_track),
            }
            item_dict["changed_fields"] = _compute_changed_fields(item_dict)
            if any(f != "path" for f in item_dict["changed_fields"]) or len(a_cluster.distinct_folders) > 1:
                has_any_tag_change = True
            items.append(item_dict)

        if not has_any_tag_change:
            continue

        year_suffix = f" ({target_year})" if target_year else ""
        if len(a_cluster.distinct_folders) > 1:
            summary = (
                f"Merge {len(a_cluster.distinct_folders)} fragmented folders into "
                f"{target_aa} — {target_album}{year_suffix}"
            )
        elif a_cluster.is_compilation:
            summary = f"Consolidate compilation into {target_aa} — {target_album}{year_suffix}"
        else:
            summary = f"Uniformly tag {target_aa} — {target_album}{year_suffix} ({len(items)} tracks)"

        if not chips:
            chips.append("Album consolidation")

        # Album consolidations never auto-batch-approve unless purely mechanical casing/whitespace/feat_split
        batch_safe = (
            len(a_cluster.distinct_folders) == 1
            and not a_cluster.is_compilation
            and is_mechanical_batch_safe(a_cluster.change_kinds, confidence)
        )

        _insert_proposal(
            kind="album_consolidation",
            entity_key=entity_key,
            summary=summary,
            confidence_score=confidence,
            provenance_chips=chips,
            target_album_artist=target_aa,
            target_album=target_album,
            target_year=target_year,
            batch_eligible=batch_safe,
            metadata={
                "folder_count": len(a_cluster.distinct_folders),
                "is_compilation": a_cluster.is_compilation,
                "is_multi_disc": a_cluster.is_multi_disc,
                "source_variants": [a for a in a_cluster.distinct_album_artists if a != "(missing)"],
                "musicbrainz_release_id": mb_release_id,
                "acoustid_enriched": acoustid_hit,
                "change_kinds": sorted(a_cluster.change_kinds),
            },
            items=items,
        )
        album_proposals_count += 1

    return GenerateProposalsResponse(
        generated_count=artist_proposals_count + album_proposals_count,
        artist_proposals_count=artist_proposals_count,
        album_proposals_count=album_proposals_count,
        musicbrainz_enriched_count=mb_enriched_count,
        acoustid_enriched_count=acoustid_enriched_count,
        external_enrichment_used=bool(use_musicbrainz or use_acoustid),
        counts=get_proposal_counts(conn),
    )


# ---------------------------------------------------------------------------
# Proposal Triage Mutations (Approve / Edit / Skip / Batch-Approve)
# ---------------------------------------------------------------------------


def update_proposal(
    conn: sqlite3.Connection,
    proposal_id: int,
    patch: ProposalPatchRequest,
) -> Optional[ProposalRecord]:
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
    if not row:
        return None

    now = _utc_now()
    meta = json.loads(row["metadata_json"] or "{}")
    root_paths = _root_path_map()

    current_target_aa = row["target_album_artist"]
    current_target_album = row["target_album"]
    current_target_year = row["target_year"]

    has_edits = False
    new_target_aa = current_target_aa
    if patch.target_album_artist is not None:
        cleaned_aa = clean_whitespace(patch.target_album_artist)
        if not cleaned_aa:
            raise ValueError("target_album_artist cannot be empty")
        if cleaned_aa != current_target_aa:
            new_target_aa = cleaned_aa
            has_edits = True

    new_target_album = current_target_album
    if patch.target_album is not None:
        cleaned_alb = clean_whitespace(patch.target_album)
        if not cleaned_alb:
            raise ValueError("target_album cannot be empty")
        if cleaned_alb != current_target_album:
            new_target_album = cleaned_alb
            has_edits = True

    new_target_year = current_target_year
    if patch.clear_year:
        if current_target_year is not None:
            new_target_year = None
            has_edits = True
    elif patch.target_year is not None and patch.target_year != current_target_year:
        new_target_year = int(patch.target_year)
        has_edits = True

    next_status = patch.status or ("edited" if has_edits else row["status"])

    # Recompute item diffs and proposed paths if any target field changed
    if has_edits:
        item_rows = conn.execute(
            "SELECT * FROM proposal_items WHERE proposal_id = ?", (proposal_id,)
        ).fetchall()
        for ir in item_rows:
            eff_aa = new_target_aa or ir["proposed_album_artist"] or "Unknown Artist"
            eff_album = new_target_album or ir["proposed_album"] or ir["current_album"] or "Untitled Album"
            eff_year = new_target_year if (patch.clear_year or patch.target_year is not None) else ir["proposed_year"]
            lib_root = str(ir["library_root"])
            root_prefix = root_paths.get(lib_root, f"/music/{lib_root}")

            eff_artist = ir["proposed_artist"]
            if row["kind"] == "artist_normalization" and ir["current_artist"]:
                split_info = split_guest_credits(str(ir["current_artist"]))
                if not split_info.was_split:
                    eff_artist = eff_aa

            new_path = build_target_path(
                root_prefix,
                eff_aa,
                eff_album,
                eff_year,
                ir["proposed_disc_no"],
                ir["proposed_track_no"],
                ir["proposed_title"],
                str(ir["current_path"]),
            )
            item_dict = {
                "current_path": ir["current_path"],
                "proposed_path": new_path,
                "current_artist": ir["current_artist"],
                "proposed_artist": eff_artist,
                "current_album_artist": ir["current_album_artist"],
                "proposed_album_artist": eff_aa,
                "current_album": ir["current_album"],
                "proposed_album": eff_album if row["kind"] == "album_consolidation" or patch.target_album is not None else ir["proposed_album"],
                "current_title": ir["current_title"],
                "proposed_title": ir["proposed_title"],
                "current_year": ir["current_year"],
                "proposed_year": eff_year,
                "current_disc_no": ir["current_disc_no"],
                "proposed_disc_no": ir["proposed_disc_no"],
                "current_track_no": ir["current_track_no"],
                "proposed_track_no": ir["proposed_track_no"],
            }
            changed = _compute_changed_fields(item_dict)
            conn.execute(
                """
                UPDATE proposal_items
                SET proposed_path = ?, proposed_artist = ?, proposed_album_artist = ?,
                    proposed_album = ?, proposed_year = ?, changed_fields_json = ?
                WHERE id = ?
                """,
                (
                    new_path,
                    item_dict["proposed_artist"],
                    item_dict["proposed_album_artist"],
                    item_dict["proposed_album"],
                    item_dict["proposed_year"],
                    json.dumps(changed),
                    ir["id"],
                ),
            )

        # Refresh human-readable summary to reflect inline edit
        track_count = len(item_rows)
        if row["kind"] == "artist_normalization" and new_target_aa:
            next_summary = f"Normalize Album Artist to {new_target_aa} ({track_count} track{'s' if track_count != 1 else ''})"
        else:
            yr_suffix = f" ({new_target_year})" if new_target_year else ""
            folder_cnt = int(meta.get("folder_count", 1))
            if folder_cnt > 1:
                next_summary = f"Merge {folder_cnt} fragmented folders into {new_target_aa or 'Unknown Artist'} — {new_target_album or 'Untitled Album'}{yr_suffix}"
            else:
                next_summary = f"Uniformly tag {new_target_aa or 'Unknown Artist'} — {new_target_album or 'Untitled Album'}{yr_suffix} ({track_count} tracks)"
    else:
        next_summary = str(row["summary"])

    conn.execute(
        """
        UPDATE proposals
        SET status = ?, summary = ?, target_album_artist = ?, target_album = ?,
            target_year = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            next_status,
            next_summary,
            new_target_aa,
            new_target_album,
            new_target_year,
            now,
            proposal_id,
        ),
    )

    # Persist approved/edited artist variants into canonical_artists / artist_aliases
    if patch.save_alias and next_status in {"approved", "edited"} and new_target_aa:
        if row["kind"] == "artist_normalization" and new_target_aa != "Various Artists":
            source_variants = list(meta.get("source_variants", []))
            for raw_var in source_variants:
                if clean_whitespace(raw_var) and clean_whitespace(raw_var) != new_target_aa:
                    upsert_alias_mapping(conn, new_target_aa, raw_var, source="triage")

    updated_row = conn.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
    return _hydrate_proposals(conn, [updated_row])[0]


def batch_approve_proposals(
    conn: sqlite3.Connection,
    *,
    proposal_ids: Optional[list[int]] = None,
    min_confidence: float = 95.0,
) -> BatchApproveResponse:
    """
    Strictly enforce confirmed policy: only approve pending proposals marked batch_eligible
    (whitespace, casing, smart quotes, feat. split) with confidence >= 95%.
    """
    allow_all = float(min_confidence) <= 0
    threshold = 0.0 if allow_all else max(95.0, float(min_confidence))
    if proposal_ids is not None:
        if not proposal_ids:
            return BatchApproveResponse(counts=get_proposal_counts(conn))
        placeholders = ",".join("?" for _ in proposal_ids)
        candidates = conn.execute(
            f"SELECT * FROM proposals WHERE status = 'pending' AND id IN ({placeholders})",
            proposal_ids,
        ).fetchall()
    else:
        candidates = conn.execute(
            "SELECT * FROM proposals WHERE status = 'pending'"
        ).fetchall()

    now = _utc_now()
    approved_ids: list[int] = []
    skipped_ineligible = 0

    for row in candidates:
        is_eligible = True if allow_all else (bool(row["batch_eligible"]) and float(row["confidence_score"]) >= threshold)
        if not is_eligible:
            skipped_ineligible += 1
            continue

        pid = int(row["id"])
        conn.execute(
            "UPDATE proposals SET status = 'approved', updated_at = ? WHERE id = ?",
            (now, pid),
        )
        approved_ids.append(pid)

        # Save aliases for batch-approved artist normalizations
        if row["kind"] == "artist_normalization" and row["target_album_artist"]:
            meta = json.loads(row["metadata_json"] or "{}")
            target_aa = str(row["target_album_artist"])
            for raw_var in meta.get("source_variants", []):
                if clean_whitespace(raw_var) and clean_whitespace(raw_var) != target_aa:
                    upsert_alias_mapping(conn, target_aa, raw_var, source="batch_approve")

    return BatchApproveResponse(
        approved_ids=approved_ids,
        approved_count=len(approved_ids),
        skipped_ineligible_count=skipped_ineligible,
        counts=get_proposal_counts(conn),
    )
