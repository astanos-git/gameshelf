"""Temporary, read-only test: how many of our games have a time on IGDB, and how close is it to the times we already have?"""
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone

import requests

import fetch

ident, secret = (os.environ.get("IGDB_CLIENT_ID") or "").strip(), (os.environ.get("IGDB_CLIENT_SECRET") or "").strip()
missing = [n for n, v in (("IGDB_CLIENT_ID", ident), ("IGDB_CLIENT_SECRET", secret)) if not v]
if missing:
    sys.exit("Missing repository secrets: " + ", ".join(missing))
r = requests.post("https://id.twitch.tv/oauth2/token", data={"client_id": ident, "client_secret": secret, "grant_type": "client_credentials"}, timeout=20)
if not r.ok:
    sys.exit(f"Twitch refused the keys: {r.status_code} {r.json().get('message', '')}")
S = requests.Session()
S.headers.update({"Client-ID": ident, "Authorization": "Bearer " + r.json()["access_token"]})
print("Signed in")


def ask(endpoint, body):
    for attempt in range(4):
        time.sleep(0.27)            # 4 requests a second at most
        r = S.post(f"https://api.igdb.com/v4/{endpoint}", data=body.encode(), timeout=30)
        if r.status_code != 429:
            break
        time.sleep(2)
    r.raise_for_status()
    return r.json()


IDS = {167: 187, 48: 18, 9: 16, 46: 19}         # IGDB console id -> RAWG's, so fetch.pick_match can be used as it is
def shape(x):
    t = x.get("first_release_date")
    return {"slug": x["slug"], "name": x["name"], "id": x["id"], "added": x.get("total_rating_count") or 0,
            "released": datetime.fromtimestamp(t, timezone.utc).date().isoformat() if t else None,
            "platforms": [{"platform": {"id": IDS.get(p, 0)}} for p in x.get("platforms", [])]}


games = [g for g in json.load(open("docs/data.json"))["games"] if g.get("trophies_total") or g["status"] == "unplayed"]
found, unsure, none = {}, [], []
for g in games:
    q = fetch.search_name(g["name"]).replace('"', "").replace("\\", "")
    hits = ask("games", f'search "{q}"; fields name,slug,first_release_date,platforms,total_rating_count; limit 30;')
    hits = [shape(x) for x in hits]
    y = int((g.get("released") or "0")[:4])     # RAWG's year, already checked, tells same-named games apart
    same = [x for x in hits if y and x["released"] and abs(int(x["released"][:4]) - y) <= 1]
    best, options = fetch.pick_match(g["name"], same or hits, g["platforms"], g.get("first_played"))
    if best and not (options and not same):
        found[g["name"]] = best
    else:
        (unsure if options else none).append(g["name"])
ids = sorted({x["id"] for x in found.values()})
times = {}
for i in range(0, len(ids), 200):
    for t in ask("game_time_to_beats", f"fields *; where game_id = ({','.join(map(str, ids[i:i + 200]))}); limit 500;"):
        times[t["game_id"]] = t
print(f"{len(games)} games: {len(found)} matched, {len(unsure)} unsure, {len(none)} not found; {sum(x['id'] in times for x in found.values())} have a time")
rows = []
for g in games:
    t = times.get((found.get(g["name"]) or {}).get("id"))
    if t:
        h = g["hltb"] or {}
        f = lambda k: round(t[k] / 3600, 1) if t.get(k) else None
        rows.append((g["name"], found[g["name"]]["name"], f("hastily"), f("normally"), f("completely"), t.get("count"), h.get("main"), h.get("extra"), h.get("complete"), h.get("est"), g.get("released")))
for label, a, b in (("hastily/main", 2, 6), ("normally/main", 3, 6), ("normally/extra", 3, 7), ("completely/complete", 4, 8)):
    q = [x[a] / x[b] for x in rows if x[a] and x[b] and not x[9]]
    if q:
        print(f"{label}: {len(q)} games, median ratio {statistics.median(q):.2f}, within 25%: {sum(.8 <= v <= 1.25 for v in q) / len(q):.0%}, within 50%: {sum(.67 <= v <= 1.5 for v in q) / len(q):.0%}")
new = [g for g in games if (g.get("acquired") or g.get("released") or "")[:4] == "2026"]
print(f"Recent games: {sum(times.get((found.get(g['name']) or {}).get('id')) is not None for g in new)} of {len(new)} have a time")
print("name | IGDB | hastily normally completely (players) | ours main extra complete | estimate | released")
for x in rows:
    print(f"{x[0]} | {x[1]} | {x[2]} {x[3]} {x[4]} ({x[5]}) | {x[6]} {x[7]} {x[8]} | {x[9] or ''} | {x[10]}")
print("NOT FOUND:", "; ".join(none))
print("UNSURE:", "; ".join(unsure))
print("NO TIME:", "; ".join(n for n, x in found.items() if x["id"] not in times))
