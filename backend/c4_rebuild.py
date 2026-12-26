from __future__ import annotations

import datetime
import os
import re
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

SRC_C4P = Path(os.environ.get("C4_SOURCE_C4P", "/control4/Sincavage_Greenville.c4p"))
OUT_C4P = Path(os.environ.get("C4_OUTPUT_C4P", "/control4/MM_Clean_Music.c4p"))
WORK_DB = Path(os.environ.get("C4_WORK_DB", "/staging/c4_rebuild_mm.db"))
BUILDER_SCRIPT = Path(__file__).resolve().parent / "build_c4_mm.py"

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {
    "status": "idle",
    "stage": "idle",
    "progress_pct": 0.0,
    "message": "Idle",
    "albums": None,
    "songs": None,
    "covers": None,
    "dups": None,
    "size_mb": None,
    "output_path": str(OUT_C4P),
    "started_at": None,
    "completed_at": None,
    "error": None,
}

_STATS_RE = re.compile(
    r"ALBUMS=(\d+)\s*\|\s*SONGS=(\d+)\s*\|\s*ART_KEPT=(\d+)\s*\|\s*DUPS=(\d+)"
)


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _set_state(**kwargs: Any) -> dict[str, Any]:
    with _LOCK:
        _STATE.update(kwargs)
        return dict(_STATE)


def get_c4_rebuild_status() -> dict[str, Any]:
    with _LOCK:
        return dict(_STATE)


def _run_rebuild(on_complete: Optional[Callable[[], None]] = None) -> None:
    try:
        if not SRC_C4P.exists():
            raise FileNotFoundError(f"Source Control4 project not found: {SRC_C4P}")

        WORK_DB.parent.mkdir(parents=True, exist_ok=True)
        _set_state(
            status="running",
            stage="extracting",
            progress_pct=12.0,
            message="Extracting mm.db from Sincavage_Greenville.c4p...",
            error=None,
        )

        with zipfile.ZipFile(SRC_C4P, "r") as zin:
            with zin.open("mm.db") as src_f, open(WORK_DB, "wb") as dst_f:
                while True:
                    chunk = src_f.read(1024 * 1024)
                    if not chunk:
                        break
                    dst_f.write(chunk)

        _set_state(
            stage="building",
            progress_pct=38.0,
            message="Rebuilding clean Control4 music database from Media Medic...",
        )

        proc = subprocess.run(
            [sys.executable, "-u", str(BUILDER_SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
        )
        output_text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode != 0:
            raise RuntimeError(
                f"build_c4_mm.py failed (exit {proc.returncode}): {output_text.strip()[-400:]}"
            )

        albums = songs = covers = dups = None
        m = _STATS_RE.search(output_text)
        if m:
            albums, songs, covers, dups = (int(m.group(i)) for i in range(1, 5))

        _set_state(
            stage="packaging",
            progress_pct=65.0,
            albums=albums,
            songs=songs,
            covers=covers,
            dups=dups,
            message="Packaging MM_Clean_Music.c4p...",
        )

        tmp_out = OUT_C4P.with_suffix(".c4p.tmp")
        if tmp_out.exists():
            tmp_out.unlink()

        with zipfile.ZipFile(SRC_C4P, "r") as zin, zipfile.ZipFile(
            tmp_out, "w", compression=zipfile.ZIP_DEFLATED
        ) as zout:
            infos = zin.infolist()
            total = max(1, len(infos))
            for idx, info in enumerate(infos, 1):
                if info.filename == "mm.db":
                    zout.write(WORK_DB, arcname="mm.db")
                else:
                    with zin.open(info, "r") as s_in:
                        zout.writestr(info, s_in.read())
                if idx == total or idx % 5 == 0:
                    pct = 65.0 + (idx / total) * 32.0
                    _set_state(progress_pct=round(pct, 1))

        os.replace(tmp_out, OUT_C4P)
        size_mb = round(OUT_C4P.stat().st_size / (1024 * 1024), 2)

        if on_complete is not None:
            try:
                on_complete()
            except Exception as cb_exc:
                print(f"[c4_rebuild] on_complete error: {cb_exc}", flush=True)

        summary = (
            f"Built MM_Clean_Music.c4p ({size_mb} MB)"
            if albums is None
            else f"{albums} albums, {songs} songs, {covers} covers, {dups} dups ({size_mb} MB)"
        )
        _set_state(
            status="completed",
            stage="completed",
            progress_pct=100.0,
            size_mb=size_mb,
            message=summary,
            completed_at=_now_iso(),
            error=None,
        )
    except Exception as exc:
        _set_state(
            status="failed",
            stage="failed",
            progress_pct=0.0,
            message=str(exc),
            error=str(exc),
            completed_at=_now_iso(),
        )


def start_c4_rebuild(on_complete: Optional[Callable[[], None]] = None) -> dict[str, Any]:
    with _LOCK:
        if _STATE["status"] == "running":
            return dict(_STATE)
        _STATE.update(
            {
                "status": "running",
                "stage": "starting",
                "progress_pct": 5.0,
                "message": "Starting Control4 Music DB rebuild...",
                "albums": None,
                "songs": None,
                "covers": None,
                "dups": None,
                "size_mb": None,
                "output_path": str(OUT_C4P),
                "started_at": _now_iso(),
                "completed_at": None,
                "error": None,
            }
        )
        snapshot = dict(_STATE)

    thread = threading.Thread(
        target=_run_rebuild, kwargs={"on_complete": on_complete}, daemon=True
    )
    thread.start()
    return snapshot