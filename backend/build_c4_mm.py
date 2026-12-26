import re, shutil, sqlite3
from collections import Counter, defaultdict
from pathlib import Path

MM_DB = "/data/media_medic.db"
C4_DB = "/staging/c4_rebuild_mm.db"
ROOT = Path("/media/music")
DEV_ID = 989
PLAYABLE = {".flac", ".mp3", ".m4a", ".aac", ".wav", ".wma", ".ogg", ".alac", ".aiff"}

DISC_RE = re.compile(r"^(disc|cd|disk|side|volume|vol\.?|plate|bonus(\s+disc)?)\s*[\dA-Za-z]*$", re.I)
STEM_RE = re.compile(r"^(audio files|stems?|bounces?|.*\(stems\).*)$", re.I)
YEAR_RE = re.compile(r"^(19|20)\d{2}$")
BAD_ARTISTS = {"", "artist folders", "unknown artist", "unknown"}
BAD_TITLES = {"", "unknown album", "audio files", "assorted beats"}
SCENE_RE = re.compile(r"(?:[-_ ]+CD[-_ ]+FLAC[-_ ]+\d{4}.*|[_ ]+flac|\s*\[flac\])$", re.I)
TITLE_DISC_RE = re.compile(r"\s+(?:CD|Disc)\s*\d+\b.*$", re.I)

mm = sqlite3.connect(MM_DB)
mm.row_factory = sqlite3.Row
c4 = sqlite3.connect(C4_DB)

def canonical_dir(rel):
    parts = rel.split("/")[:-1]
    while len(parts) > 1 and (
        DISC_RE.match(parts[-1].strip())
        or STEM_RE.match(parts[-1].strip())
        or YEAR_RE.match(parts[-1].strip())
    ):
        parts.pop()
    return "/".join(parts)

def clean_title(title, artist):
    t = SCENE_RE.sub("", (title or "").strip()).strip()
    t = TITLE_DISC_RE.sub("", t).strip()
    if artist and t.lower().startswith(artist.lower() + "-"):
        t = t[len(artist) + 1:].strip()
    return t

def extract_disc(rel, tag_disc, raw_album):
    if tag_disc and int(tag_disc) > 0:
        return int(tag_disc)
    for text in list(rel.split("/")[:-1]) + [raw_album or ""]:
        m = re.search(r"(?:disc|cd|disk|vol\.?)\s*(\d+)", text, re.I)
        if m:
            return int(m.group(1))
    return 1

def pick_cluster_meta(entries, cdir):
    clow = cdir.lower()
    if clow.startswith("sb archive/") or clow.startswith("starboy/"):
        alb_artist = "Starboy"
    elif clow == "trippie redd randoms":
        alb_artist = "Trippie Redd"
    else:
        aa_counts = Counter()
        for t, _, _ in entries:
            aa = (t.get("album_artist") or t.get("artist") or "").strip()
            if aa.lower() not in BAD_ARTISTS:
                aa_counts[aa] += 1
        alb_artist = aa_counts.most_common(1)[0][0] if aa_counts else "Various Artists"

    if clow in ("trippie redd randoms", "just for me"):
        alb_title = Path(cdir).name
    else:
        t_counts = Counter()
        for t, _, _ in entries:
            raw = clean_title(t.get("album") or "", alb_artist)
            if raw.lower() not in BAD_TITLES and not YEAR_RE.match(raw) and not STEM_RE.match(raw):
                t_counts[raw] += 1
        alb_title = t_counts.most_common(1)[0][0] if t_counts else clean_title(Path(cdir).name, alb_artist)
    return alb_artist, alb_title

img_by_dir, img_by_title = {}, {}
for title, img, loc in c4.execute("SELECT a.title, a.img, s.location FROM album a JOIN album_song s ON s.album_id = a.id WHERE a.img IS NOT NULL AND a.img != ''"):
    if loc and "/" in loc:
        img_by_dir.setdefault(canonical_dir(loc).lower(), img)
    if title:
        img_by_title.setdefault(title.strip().lower(), img)

clusters = defaultdict(list)
for r in mm.execute("SELECT * FROM music_tracks"):
    t = dict(r)
    rel = (t.get("rel_path") or t.get("relative_path") or "").replace("\\", "/").lstrip("/")
    if not rel:
        fp = (t.get("file_path") or t.get("path") or "").replace("\\", "/")
        if fp.startswith("/media/music/"):
            rel = fp[len("/media/music/"):]
    if not rel or Path(rel).name.startswith("._") or Path(rel).suffix.lower() not in PLAYABLE:
        continue
    if rel == "Masayoshi Takanaka - All of Me (1979)/1-03 - SWEET AGNES.flac" and not (ROOT / rel).exists():
        rel = "Masayoshi Takanaka - All of Me (1979)/Disc 1/1-03 - SWEET AGNES.flac"
    if not (ROOT / rel).exists():
        continue
    cdir = canonical_dir(rel)
    clusters[cdir.lower()].append((t, rel, cdir))

merged = defaultdict(list)
for ckey, entries in clusters.items():
    cdir = entries[0][2]
    alb_artist, alb_title = pick_cluster_meta(entries, cdir)
    if alb_title.lower() not in BAD_TITLES and not YEAR_RE.match(alb_title):
        mkey = (alb_artist.lower(), alb_title.lower())
    else:
        mkey = ("__dir__", ckey)
    merged[mkey].extend(entries)

c4.execute("BEGIN IMMEDIATE")
c4.execute("DELETE FROM album_song WHERE device_id = ?", (DEV_ID,))
c4.execute("DELETE FROM song WHERE device_id = ?", (DEV_ID,))
c4.execute("DELETE FROM album WHERE device_id = ?", (DEV_ID,))

alb_id, song_id, art_matched = 1, 1, 0
for mkey in sorted(merged.keys()):
    entries = merged[mkey]
    entries.sort(key=lambda x: (
        extract_disc(x[1], x[0].get("disc_no") or x[0].get("disc_number"), x[0].get("album")),
        int(x[0].get("track_no") or x[0].get("track_number") or 0),
        x[1].lower()
    ))
    cdir = entries[0][2]
    alb_artist, alb_title = pick_cluster_meta(entries, cdir)
    first_t = entries[0][0]
    genre = (first_t.get("genre") or "").strip()
    year = str(first_t.get("year") or "").strip()[:10]
    img = img_by_dir.get(cdir.lower()) or img_by_title.get(alb_title.lower()) or ""
    if img:
        art_matched += 1
    c4.execute("INSERT INTO album (id, device_id, title, sort_name, artist, location, description, genre, record_label, release_date, img) VALUES (?,?,?,?,?,?,?,?,?,?,?)", (alb_id, DEV_ID, alb_title, alb_title.lower(), alb_artist, "", "", genre, "", year, img))
    for seq, (t, rel, _) in enumerate(entries, 1):
        tr_artist = (t.get("artist") or alb_artist).strip()
        tr_title = (t.get("title") or Path(rel).stem).strip()
        full_p = ROOT / rel
        mtime = int(full_p.stat().st_mtime) if full_p.exists() else 0
        c4.execute("INSERT INTO song (id, device_id) VALUES (?, ?)", (song_id, DEV_ID))
        c4.execute("INSERT INTO album_song (song_id, device_id, album_id, artist, name, sort_name, location, track_no, modify_time) VALUES (?,?,?,?,?,?,?,?,?)", (song_id, DEV_ID, alb_id, tr_artist, tr_title, tr_title.lower(), rel, seq, mtime))
        song_id += 1
    alb_id += 1

c4.commit()
dups = c4.execute("SELECT lower(trim(title)), count(*) FROM album GROUP BY 1 HAVING count(*)>1").fetchall()
print(f"BUILT mm.db | ALBUMS={alb_id-1} | SONGS={song_id-1} | ART_KEPT={art_matched} | DUPS={len(dups)}", flush=True)
if dups:
    print("REMAINING DUPS:", dups, flush=True)
