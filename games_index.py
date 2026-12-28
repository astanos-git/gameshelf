"""Weekly: every PS4/PS5 game IGDB knows, for the wishlist search on Play next.

Writes docs/games_index.json: {"generated", "games": [[igdb id, name, year or 0, consoles (1 PS4, 2 PS5, 3 both), cover id, other names?], ...]},
most followed games first. The page searches this list itself, so no key ends up on the page.
Needs IGDB_CLIENT_ID and IGDB_CLIENT_SECRET. Standard library only: flag.py uses details() without installing anything.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).parent / "docs" / "games_index.json"
PS4, PS5 = {48, 165}, {167, 390}        # with PlayStation VR and VR2
NOT_GAMES = (1, 2, 5, 6, 7, 12, 13, 14)       # IGDB game types: DLC, expansion, mod, episode, season, fork, pack, update
_auth: dict = {}
_names: dict | None = None


def ask(endpoint: str, query: str) -> list[dict]:
    if not _auth:
        ident, secret = (os.environ.get(k, "").strip() for k in ("IGDB_CLIENT_ID", "IGDB_CLIENT_SECRET"))
        if not (ident and secret):
            raise RuntimeError("IGDB_CLIENT_ID / IGDB_CLIENT_SECRET missing")
        body = urllib.parse.urlencode({"client_id": ident, "client_secret": secret, "grant_type": "client_credentials"}).encode()
        token = json.loads(urllib.request.urlopen("https://id.twitch.tv/oauth2/token", body, timeout=20).read())["access_token"]
        _auth.update({"Client-ID": ident, "Authorization": f"Bearer {token}", "User-Agent": "gameshelf", "Accept": "application/json"})
    for attempt in range(4):
        time.sleep(.27)                  # at most 4 requests a second
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(f"https://api.igdb.com/v4/{endpoint}", query.encode(), _auth), timeout=40).read())
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500 or attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    return []


def consoles(x: dict) -> int:
    p = set(x.get("platforms") or [])
    return (1 if p & PS4 else 0) + (2 if p & PS5 else 0)


def year(x: dict) -> int:
    t = x.get("first_release_date")
    return datetime.fromtimestamp(t, timezone.utc).year if t else 0


GENRES = {"Role-playing (RPG)": "RPG", "Hack and slash/Beat 'em up": "Action"}
picture = lambda size, image_id: f"https://images.igdb.com/igdb/image/upload/t_{size}/{image_id}.jpg"


def released(x: dict) -> str | None:
    """Release date on PlayStation. When only a month, quarter or year is announced: 31 December, which the page reads as "some time in 2027"."""
    ours = [r for r in x.get("release_dates") or [] if r.get("platform") in PS4 | PS5 and r.get("date")] or [r for r in x.get("release_dates") or [] if r.get("date")]
    if ours:
        r = min(ours, key=lambda r: r["date"])
        day = datetime.fromtimestamp(r["date"], timezone.utc).date()
        return day.isoformat() if not r.get("date_format") else f"{day.year}-12-31"
    t = x.get("first_release_date")
    return datetime.fromtimestamp(t, timezone.utc).date().isoformat() if t else None


def details(igdb_id: int) -> tuple[dict, dict]:
    """One game as (wishlist entry, what its sheet shows), in the formats discover.py writes. ({}, {}) when it can't be read."""
    try:
        x = ask("games", "fields name,slug,summary,first_release_date,release_dates.date,release_dates.date_format,release_dates.platform,platforms,cover.image_id,genres.name,"
                         "screenshots.image_id,artworks.image_id,videos.name,videos.video_id,involved_companies.developer,involved_companies.publisher,"
                         f"involved_companies.company.name; where id = {int(igdb_id)};")[0]
    except Exception as e:
        print(f"IGDB lookup failed for {igdb_id}: {e}")
        return {}, {}
    day, cover = released(x), (x.get("cover") or {}).get("image_id")
    info = {"slug": x["slug"], "name": x["name"], "igdb": x["id"], "url": f"https://www.igdb.com/games/{x['slug']}",
            "released": day, "tba": None if day else True, "image": picture("cover_big", cover) if cover else None,
            "genres": [GENRES.get(g["name"], g["name"]) for g in x.get("genres") or []][:3],
            "platforms": [n for bit, n in ((2, "PS5"), (1, "PS4")) if consoles(x) & bit]}
    shots = [picture("720p", s["image_id"]) for s in x.get("screenshots") or [] if s.get("image_id")][:8]
    arts = [picture("720p", a["image_id"]) for a in x.get("artworks") or [] if a.get("image_id")]
    who = lambda role: [c["company"]["name"] for c in x.get("involved_companies") or [] if c.get(role) and c.get("company")][:3]
    text = re.sub(r"\s+", " ", x.get("summary") or "").strip()
    cut = lambda n: text if len(text) <= n else (text[:n][: text[:n].rfind(". ") + 1] or text[:n].rsplit(" ", 1)[0] + "…")
    trailer = next((v for v in reversed(x.get("videos") or []) if "trailer" in (v.get("name") or "").lower()), None)
    sheet = {"name": x["name"], "released": day, "tba": not day, "description": cut(420), "hook": cut(160), "developers": who("developer"), "publishers": who("publisher"),
             "art": (shots or arts or [info["image"]])[0], "shots": shots,
             "yt": {"id": trailer["video_id"], "title": trailer["name"], "checked": datetime.now(timezone.utc).date().isoformat()} if trailer else None}
    clean = lambda d: {k: v for k, v in d.items() if v not in (None, [], "")}
    return clean(info), clean(sheet)


def plain(name: str) -> str:
    """A title to compare: no accents, signs or case, and VII = 7."""
    roman = {r: str(n) for n, r in enumerate("ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi".split(), 2)}
    t = unicodedata.normalize("NFD", name or "").encode("ascii", "ignore").decode().lower().replace("'", "").replace("&", " and ")
    return " ".join(roman.get(w, w) for w in re.sub(r"[^a-z0-9]+", " ", t).split())


def find(name: str, about: str | None = None, coming: bool = False) -> int | None:
    """The IGDB id of a PlayStation game with exactly this title, or None when there's none or more than one could be it.
    about: its release year when known. coming: it isn't out yet, so an older game with the same title isn't it."""
    global _names
    if _names is None:
        _names = {}
        for r in json.loads(OUT.read_text())["games"] if OUT.exists() else []:
            for n in dict.fromkeys(map(plain, [r[1], *(r[5] if len(r) > 5 else [])])):
                _names.setdefault(n, []).append(r)
    hits, now = _names.get(plain(name), []), datetime.now(timezone.utc).year
    hits = [r for r in hits if plain(r[1]) == plain(name)] or hits
    if about:
        hits = [r for r in hits if not r[2] or abs(r[2] - int(about)) <= 1]
    if coming:
        hits = [r for r in hits if not r[2] or r[2] >= now]
    return hits[0][0] if len(hits) == 1 else None


def build() -> None:
    rows, last = [], 0
    where = f"platforms = ({','.join(map(str, sorted(PS4 | PS5)))}) & (game_type = null | game_type != ({','.join(map(str, NOT_GAMES))})) & version_parent = null"
    while True:
        page = ask("games", "fields name,first_release_date,platforms,cover.image_id,alternative_names.name,total_rating_count,hypes; "
                            f"where {where} & id > {last}; sort id asc; limit 500;")
        rows += page
        if len(page) < 500:
            break
        last = page[-1]["id"]
    if len(rows) < 5000:                 # something is wrong: keep last week's list
        sys.exit(f"Only {len(rows)} games: list not replaced")
    follow = lambda x: (x.get("total_rating_count") or 0) + (x.get("hypes") or 0)
    rows.sort(key=lambda x: (-follow(x), -year(x), x["id"]))
    out = []
    for x in rows:
        r = [x["id"], x["name"], year(x), consoles(x), (x.get("cover") or {}).get("image_id") or ""]
        # short names people type ("GTA VI", "FF7"), for games with a following only: keeps the list light
        alt = [a["name"] for a in x.get("alternative_names") or [] if re.fullmatch(r"[\x20-\x7e]{2,40}", a.get("name") or "") and not a["name"].endswith(".exe") and a["name"].lower() != x["name"].lower()]
        out.append(r + [alt[:6]] if alt and follow(x) >= 5 else r)
    text = "[\n" + ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in out) + "\n]"
    OUT.write_text(f'{{"generated":"{datetime.now(timezone.utc).date()}","games":{text}}}\n')
    print(f"::notice::Search list: {len(out)} PlayStation games, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    build()
