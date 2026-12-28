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
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).parent / "docs" / "games_index.json"
PS4, PS5 = {48, 165}, {167, 390}        # with PlayStation VR and VR2
NOT_GAMES = (1, 2, 5, 6, 7, 12, 13, 14)       # IGDB game types: DLC, expansion, mod, episode, season, fork, pack, update
_auth: dict = {}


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


def details(igdb_id: int) -> dict:
    """One game in the wishlist's format, for games RAWG doesn't know. {} when it can't be read."""
    try:
        x = ask("games", f"fields name,slug,first_release_date,platforms,cover.image_id,genres.name; where id = {int(igdb_id)};")[0]
    except Exception as e:
        print(f"IGDB lookup failed for {igdb_id}: {e}")
        return {}
    t, short = x.get("first_release_date"), {"Role-playing (RPG)": "RPG", "Hack and slash/Beat 'em up": "Action"}
    info = {"slug": x["slug"], "name": x["name"], "igdb": x["id"], "url": f"https://www.igdb.com/games/{x['slug']}",
            "released": datetime.fromtimestamp(t, timezone.utc).date().isoformat() if t else None, "tba": None if t else True,
            "image": f"https://images.igdb.com/igdb/image/upload/t_cover_big/{x['cover']['image_id']}.jpg" if x.get("cover") else None,
            "genres": [short.get(g["name"], g["name"]) for g in x.get("genres") or []][:3],
            "platforms": [n for bit, n in ((2, "PS5"), (1, "PS4")) if consoles(x) & bit]}
    return {k: v for k, v in info.items() if v not in (None, [])}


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
