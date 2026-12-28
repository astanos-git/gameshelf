"""Save Beaten / Dropped flags from a GitHub issue into docs/flags.json.

Run by .github/workflows/flag.yml when you use the flag buttons on the dashboard.
The issue body holds one "flag: beaten|dropped|none" line and one or more "game: <name>" lines.
Env: ISSUE_BODY, ISSUE_CREATED (ISO time). Writes the reply to flag_result.txt.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from datetime import date

ROOT = Path(__file__).parent
FLAGS = ROOT / "docs" / "flags.json"
DATA = ROOT / "docs" / "data.json"
RESULT = ROOT / "flag_result.txt"
RATINGS = ROOT / "docs" / "ratings.json"
GOALS = ROOT / "docs" / "goals.json"
GOAL_KEYS = {"platinums": "platinums", "finished": "games finished", "trophies": "trophies", "hours": "hours played"}
LABELS = {"beaten": "Beaten", "dropped": "Dropped"}
QUEUE = ROOT / "docs" / "queue.json"
WISHLIST = ROOT / "docs" / "wishlist.json"
FEEDBACK = ROOT / "docs" / "pick_feedback.json"
RECS = ROOT / "docs" / "recommendations.json"
QUEUE_MAX = 15
OVERRIDES = ROOT / "overrides.json"
DIFFICULTY = ROOT / "docs" / "difficulty.json"
FIX_LABELS = {"guide": "trophy guide", "hltb": "HowLongToBeat match", "rawg": "game match on RAWG", "metacritic": "Metacritic score", "name": "name"}


TOURNAMENT = ROOT / "docs" / "tournament.json"
TIDY = ROOT / "docs" / "tidy.json"


def apply_champion(body: str) -> str | None:
    """Backlog tournament winner: "champion: <id> | <game>", "date: YYYY-MM-DD", "beat: a ;; b ;; ..."
    added to docs/tournament.json, where it joins My ranking."""
    m = re.search(r"^champion:\s*(\S+)\s*\|\s*(.+?)\s*$", body or "", re.M)
    if not m:
        return None
    t = _load(TOURNAMENT, {"champions": []})
    t.setdefault("champions", [])
    t.pop("duels", None)
    if m[1] not in {c["id"] for c in t["champions"]}:
        d = re.search(r"^date:\s*(\d{4}-\d{2}-\d{2})", body, re.M)
        b = re.search(r"^beat:\s*(.*)$", body, re.M)
        t["champions"].append({"id": m[1], "game": m[2], "at": d[1] if d else date.today().isoformat(),
                               "beat": [x.strip() for x in (b[1] if b else "").split(";;") if x.strip()]})
        _save(TOURNAMENT, t)
    n = len(t["champions"])
    return f"{m[2]} won the tournament: #{n} in My ranking. The dashboard updates in about a minute."


def apply_tidy(body: str, created: str) -> str | None:
    """Backlog tidy-up: a "tidy: done" line, then "drop: <game>" (marked Dropped, out of the backlog)
    and "keep: <game>" (not suggested again for a year) lines."""
    if not re.search(r"^tidy:\s*done\s*$", body or "", re.M | re.I):
        return None
    data = json.loads(DATA.read_text())["games"] if DATA.exists() else []
    current = {a: g["name"] for g in data for a in g.get("aliases", [])}
    names = {g["name"] for g in data}
    drop = [current.get(x, x) for x in re.findall(r"^drop:\s*(.+?)\s*$", body, re.M)]
    keep = [current.get(x, x) for x in re.findall(r"^keep:\s*(.+?)\s*$", body, re.M)]
    flags = _load(FLAGS, {})
    for g in drop:
        if not names or g in names:
            flags[g] = {"flag": "dropped", "at": created, "via": "tidy-up"}
    _save(FLAGS, flags)
    tidy = _load(TIDY, {"kept": {}, "reviews": []})
    for g in keep:
        tidy["kept"][g] = created[:10]
    tidy["reviews"] = (tidy.get("reviews", []) + [{"at": created[:10], "dropped": len(drop), "kept": len(keep)}])[-12:]
    _save(TIDY, tidy)
    return f"Backlog tidy-up saved: {len(drop)} dropped, {len(keep)} kept." + " The dashboard updates in about a minute."


def apply_fix(body: str) -> str | None:
    """"Wrong info?" from a game panel: "fix: guide|hltb|rawg|metacritic|name", "game:", "value:" ("auto" = back to automatic).
    Written to overrides.json. The trophy guide is re-read right away; the rest applies at the next data refresh."""
    m = re.search(r"^fix:\s*(guide|hltb|rawg|metacritic|name)\s*$", body or "", re.M | re.I)
    if not m:
        return None
    what = m.group(1).lower()
    game = re.search(r"^game:\s*(.+?)\s*$", body, re.M)
    value = re.search(r"^value:\s*(.+?)\s*$", body, re.M)
    if not game or not value:
        return "Couldn't read this fix. Use \"Wrong info?\" in a game's panel."
    game, value = game.group(1), value.group(1)
    auto, none = value.lower() == "auto", value.lower() == "none"
    ov = _load(OVERRIDES, {})
    data = _load(DATA, {}).get("games", [])
    g = next((x for x in data if x["name"] == game or game in x.get("aliases", [])), None)
    if data and not g:
        return f"Couldn't find {game} on the dashboard."
    name = g["name"] if g else game

    def put(section: str | None, key: str, val) -> None:
        d = ov.setdefault(section, {}) if section else ov
        if auto:
            d.pop(key, None)
        else:
            d[key] = val

    if what == "metacritic" and not auto:
        if not re.fullmatch(r"100|[1-9]?\d", value):
            return "The Metacritic score must be a number from 0 to 100."
        value = int(value)
    if what == "rawg" and not auto and not none:
        slug = re.search(r"rawg\.io/games/([a-z0-9-]+)", value) or re.fullmatch(r"([a-z0-9-]+)", value)
        if not slug:
            return "That doesn't look like a rawg.io game address (https://rawg.io/games/…)."
        value = slug.group(1)
    if what == "guide" and not auto and not none and not re.match(r"https?://", value):
        return "Paste the guide's web address (https://…), or type none."

    if what == "guide":
        put("guides", name, None if none else value)
    elif what == "hltb":
        put("hltb", name, "" if none else value)
    elif what == "rawg":
        put(None, name, None if none else value)
        if g and g.pop("ask", None):                      # you answered "which game is it?": stop asking
            d = _load(DATA, {})
            for x in d.get("games", []):
                if x["name"] == name:
                    x["ask"] = None
            DATA.write_text(json.dumps(d, indent=1, ensure_ascii=False))
    elif what == "metacritic":
        put("metacritic", name, value)
    elif what == "name":
        names = ov.setdefault("names", {})
        # the dashboard matches names by any title PlayStation uses for the game, so cover them all
        keys = [k for k, v in names.items() if v == name] + [name, *(g.get("aliases", []) if g else [])]
        for k in dict.fromkeys(keys):
            if auto:
                names.pop(k, None)
            elif k != value:
                names[k] = value
    _save(OVERRIDES, ov)

    when = "at the next data refresh (tap Refresh data to apply it now)"
    if what == "guide":
        store = _load(DIFFICULTY, {"games": {}})
        store.get("games", {}).pop(name, None)            # forget the old result so it's read again
        _save(DIFFICULTY, store)
        try:
            import difficulty
            found = difficulty.check_one(name)
            when = f"now: {found}" if found else "now, but no rating was found on that page" if not none else "now"
        except Exception as e:
            when = f"at the next Monday update ({e})"
    label = FIX_LABELS[what]
    if auto:
        return f"{name}: {label} is back to automatic. Applies {when}."
    return f"{name}: {label} set to {'none' if none else value}. Applies {when}."


def _load(p: Path, default):
    return json.loads(p.read_text()) if p.exists() else default


def _save(p: Path, value) -> None:
    p.write_text(json.dumps(value, indent=1, sort_keys=isinstance(value, dict), ensure_ascii=False) + "\n")


def apply_queue(body: str) -> str | None:
    """Up next: "queue: add|remove|set" and one or more "game:" lines (set = the full list in order)."""
    m = re.search(r"^queue:\s*(add|remove|set)\s*$", body or "", re.M | re.I)
    if not m:
        return None
    action = m.group(1).lower()
    data = _load(DATA, {}).get("games", [])
    current = {a: g["name"] for g in data for a in g.get("aliases", [])}
    names = {g["name"] for g in data}
    games = [current.get(g, g) for g in parse(body)[0]]
    unknown = [g for g in games if names and g not in names]
    games = [g for g in games if g not in unknown]
    queue = [current.get(g, g) for g in _load(QUEUE, [])]
    if action == "set":
        queue = games
    elif action == "add":
        queue += [g for g in games if g not in queue]
    else:
        queue = [g for g in queue if g not in games]
    dropped = queue[QUEUE_MAX:]
    queue = list(dict.fromkeys(queue))[:QUEUE_MAX]
    _save(QUEUE, queue)
    msg = "Up next: " + (", ".join(f"{i + 1}. {g}" for i, g in enumerate(queue)) if queue else "empty") + "."
    if dropped:
        msg += f" Up next holds {QUEUE_MAX} games, so {', '.join(dropped)} didn't fit."
    if unknown:
        msg += f" Not on the dashboard: {', '.join(unknown)}."
    return msg + " The dashboard updates in about a minute."


def rawg_find(name: str, year: str | None) -> dict:
    """Best RAWG match for a game name (and release year), in the wishlist's format. {} when not found or no key."""
    import urllib.parse
    import urllib.request
    key = os.environ.get("RAWG_API_KEY", "").strip()
    if not key:
        return {}
    get = lambda path, **q: json.loads(urllib.request.urlopen(f"https://api.rawg.io/api/{path}?" + urllib.parse.urlencode({"key": key, **q}), timeout=20).read())
    norm = lambda t: re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()
    try:
        res = get("games", search=name, page_size=10).get("results") or []
        if not res:
            return {}
        def score(x):
            yr = (x.get("released") or "")[:4]
            return (norm(x["name"]) == norm(name), bool(year) and yr == year, any(p["platform"]["slug"] in ("playstation5", "playstation4") for p in x.get("platforms") or []), x.get("added", 0))
        hit = max(res, key=score)
        if norm(hit["name"]) != norm(name) and not (year and (hit.get("released") or "")[:4] == year):
            return {}   # not confident it's the same game
        d = get(f"games/{hit['slug']}")
    except Exception as e:
        print(f"RAWG lookup failed for {name!r}: {e}")
        return {}
    plats = [p["platform"]["name"].replace("PlayStation ", "PS") for p in d.get("platforms") or [] if p["platform"]["slug"] in ("playstation5", "playstation4")]
    return {"slug": d["slug"], "name": d["name"], "image": d.get("background_image"), "metacritic": d.get("metacritic"), "released": d.get("released"),
            "tba": d.get("tba") or None, "genres": [g["name"] for g in d.get("genres") or []][:3], "platforms": plats or None,
            "length": d.get("playtime") or None, "url": f"https://rawg.io/games/{d['slug']}"}


def apply_wish(body: str, created: str) -> str | None:
    """Wishlist (dashboard only): "wish: add|remove", "slug:" and, when adding, "name:"."""
    m = re.search(r"^wish:\s*(add|remove|alert)\s*$", body or "", re.M | re.I)
    if not m:
        return None
    if m.group(1).lower() == "alert":
        # price alert: tell me when this wishlist game costs this much or less (Swiss PS Store, checked weekly)
        slug = re.search(r"^slug:\s*([a-z0-9-]+)\s*$", body, re.M)
        price = re.search(r"^price:\s*(none|\d{1,4}(?:[.,]\d{1,2})?)\s*$", body, re.M | re.I)
        wl = _load(WISHLIST, {})
        if not slug or not price or slug.group(1) not in wl:
            return "Couldn't read this price alert. Set it from the wishlist on the dashboard."
        w = wl[slug.group(1)]
        if price.group(1).lower() == "none":
            w.pop("alert", None); msg = f"Removed the price alert for {w['name']}."
        else:
            w["alert"] = round(float(price.group(1).replace(",", ".")), 2); msg = f"Price alert for {w['name']}: CHF {w['alert']:.2f} or less."
        _save(WISHLIST, wl)
        return msg + " The dashboard updates in about a minute."
    slug = re.search(r"^slug:\s*([a-z0-9-]+)\s*$", body, re.M)
    name = re.search(r"^name:\s*(.+?)\s*$", body, re.M)
    wl = _load(WISHLIST, {})
    if not slug and name and m.group(1).lower() == "add":
        # added from the dashboard search: find the game on RAWG for cover, release date, genres and Metacritic
        year = re.search(r"^year:\s*(\d{4})", body, re.M)
        image = re.search(r"^image:\s*(https://\S+)\s*$", body, re.M)
        igdb = re.search(r"^igdb:\s*(\d+)\s*$", body, re.M)
        info = rawg_find(name.group(1), year.group(1) if year else None)
        if igdb and year and info.get("released") and abs(int(info["released"][:4]) - int(year.group(1))) > 1:
            info = {}            # same name, another game: the one picked in the search is known, so trust its year
        found = bool(info)
        sheet = {}
        if igdb:
            from games_index import details
            more, sheet = details(int(igdb.group(1)))
            if found:            # RAWG often knows little about new games: fill the gaps
                info.update({k: more[k] for k in ("genres", "platforms", "image", "released") if more.get(k) and not info.get(k)})
            elif more:           # not on RAWG (yet): IGDB's own details, and RAWG is tried again every Monday ("pending")
                info, found = {**more, "pending": True}, True
        if not found:
            # nothing known yet: keep the name and look again every Monday (discover.py)
            info = {"pending": True, "year": year.group(1) if year else None}
        s = info.pop("slug", None) or re.sub(r"[^a-z0-9]+", "-", name.group(1).lower()).strip("-")
        if s in wl:
            return f"{wl[s]['name']} is already on your wishlist."
        if not info.get("image") and image:
            info["image"] = image.group(1)
        info.setdefault("name", name.group(1))
        wl[s] = {**{k: v for k, v in info.items() if v is not None}, "added": created}
        _save(WISHLIST, wl)
        up = RECS.parent / "upcoming.json"       # what the game's sheet shows, until Monday's run writes the full version
        seen = _load(up, {})
        if sheet and seen.get("details") is not None and s not in seen["details"]:
            seen["details"][s] = sheet
            up.write_text(json.dumps(seen, indent=1, ensure_ascii=False))
        return f"Added {wl[s]['name']} to your wishlist" + ("" if found else ". No details found yet: it will be looked up again every Monday") + ". The dashboard updates in about a minute."
    if not slug:
        return "Couldn't read this request. Use the wishlist buttons on the dashboard."
    slug = slug.group(1)
    if m.group(1).lower() == "remove":
        gone = wl.pop(slug, None)
        _save(WISHLIST, wl)
        return (f"Removed {gone['name']} from your wishlist." if gone else "That game wasn't on your wishlist.") + " The dashboard updates in about a minute."
    pick = next((p for p in _load(RECS, {}).get("picks", []) + _load(RECS.parent / "upcoming.json", {}).get("upcoming", []) if p["slug"] == slug), None)
    info = {k: pick.get(k) for k in ("name", "image", "metacritic", "released", "tba", "genres", "platforms", "length", "url", "nameonly") if pick.get(k) is not None} if pick else \
        {"name": name.group(1) if name else slug, "url": f"https://rawg.io/games/{slug}"}
    wl[slug] = {**info, "added": created}
    _save(WISHLIST, wl)
    return f"Added {wl[slug]['name']} to your wishlist. The dashboard updates in about a minute."


def apply_feedback(body: str, created: str) -> str | None:
    """👍 / 👎 on a weekly pick, or ✕ on a coming-soon game: "feedback: up|down|hide|none" and "slug:"."""
    m = re.search(r"^feedback:\s*(up|down|hide|none)\s*$", body or "", re.M | re.I)
    if not m:
        return None
    slug = re.search(r"^slug:\s*([a-z0-9-]+)\s*$", body, re.M)
    if not slug:
        return "Couldn't read this request. Use the buttons under this week's picks."
    slug, fb = slug.group(1), m.group(1).lower()
    store = _load(FEEDBACK, {})
    if fb == "none":
        gone = store.pop(slug, None)
        _save(FEEDBACK, store)
        return (f"Removed your feedback on {gone['name']}." if gone else "No feedback to remove.") + " The dashboard updates in about a minute."
    pick = next((p for p in _load(RECS, {}).get("picks", []) + _load(RECS.parent / "upcoming.json", {}).get("upcoming", []) if p["slug"] == slug), None) or store.get(slug) or {"name": slug}
    store[slug] = {"feedback": fb, "at": created, "name": pick.get("name"), "genres": pick.get("genres", []), "tags": pick.get("tags", [])}
    _save(FEEDBACK, store)
    if fb == "hide":
        return f"Removed {store[slug]['name']} from Coming soon. It won't come back. The dashboard updates in about a minute."
    return (f"Noted: you like the look of {store[slug]['name']}. Future picks will lean towards games like it."
            if fb == "up" else f"Noted: {store[slug]['name']} isn't for you. It won't be suggested again, and similar games will rank lower.") \
        + " The dashboard updates in about a minute."


def parse(body: str) -> tuple[list[str], str | None]:
    games = [g.strip() for g in re.findall(r"^game:[ \t]*(.+?)[ \t]*$", body or "", re.M | re.I)]
    flag = re.search(r"^flag:\s*(\w+)\s*$", body or "", re.M | re.I)
    return list(dict.fromkeys(g for g in games if g)), (flag.group(1).lower() if flag else None)


def apply_rating(games: list[str], value: str, created: str) -> str:
    """Save (or clear) your own 0-100 score for a game."""
    data = json.loads(DATA.read_text())["games"] if DATA.exists() else []
    current = {a: g["name"] for g in data for a in g.get("aliases", [])}
    names = {g["name"] for g in data}
    game = current.get(games[0], games[0])
    if names and game not in names:
        return f"No game called “{game}” on the dashboard, so nothing was changed."
    ratings = json.loads(RATINGS.read_text()) if RATINGS.exists() else {}
    if value == "none":
        msg = f"Removed your rating for {game}." if ratings.pop(game, None) else f"{game} had no rating, so nothing changed."
    else:
        ratings[game] = {"score": int(value), "at": created}
        msg = f"Rated {game} {int(value)}/100."
    RATINGS.write_text(json.dumps(ratings, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    return msg + " The dashboard updates in about a minute."


def apply_goals(body: str, created: str) -> str | None:
    """Yearly goals: a "goal: <year>" line, then any of "platinums: 6", "finished: 20", "trophies: 500", "hours: 300"."""
    year = re.search(r"^goal:\s*(\d{4})\s*$", body or "", re.M | re.I)
    if not year:
        return None
    y = year.group(1)
    goals = json.loads(GOALS.read_text()) if GOALS.exists() else {}
    if re.search(r"^clear:\s*yes\s*$", body, re.M | re.I):
        msg = f"Removed your goals for {y}." if goals.pop(y, None) else f"No goals for {y}, so nothing changed."
    else:
        new = {k: int(m.group(1)) for k in GOAL_KEYS if (m := re.search(rf"^{k}:\s*(\d{{1,6}})\s*$", body, re.M | re.I)) and int(m.group(1)) > 0}
        if not new:
            return "Couldn't read any goal. Use the goal form on the Review page."
        goals[y] = {**new, "at": created}
        msg = f"Goals for {y}: " + ", ".join(f"{v} {GOAL_KEYS[k]}" for k, v in new.items()) + "."
    GOALS.write_text(json.dumps(goals, indent=1, sort_keys=True) + "\n")
    return msg + " The dashboard updates in about a minute."


def apply(body: str, created: str) -> str:
    for handler in (lambda: apply_tidy(body, created), lambda: apply_champion(body), lambda: apply_fix(body), lambda: apply_goals(body, created), lambda: apply_queue(body),
                    lambda: apply_wish(body, created), lambda: apply_feedback(body, created)):
        msg = handler()
        if msg:
            return msg
    games, flag = parse(body)
    rating = re.search(r"^rating:\s*(100|[1-9]?\d|none)\s*$", body or "", re.M | re.I)
    if games and rating:
        return apply_rating(games, rating.group(1).lower(), created)
    if not games or flag not in ("beaten", "dropped", "none"):
        return "Couldn't read this request. Use the buttons on the dashboard to flag games."

    data = json.loads(DATA.read_text())["games"] if DATA.exists() else []
    status = {g["name"]: g.get("status") for g in data}
    current = {a: g["name"] for g in data for a in g.get("aliases", [])}  # older names -> name shown now
    flags = json.loads(FLAGS.read_text()) if FLAGS.exists() else {}
    for old, new in current.items():  # move flags saved under an older name
        if old in flags and new not in flags:
            flags[new] = flags.pop(old)
    done, skipped = [], []
    for game in [current.get(g, g) for g in games]:
        if status and game not in status:
            skipped.append(f"{game} (not on the dashboard)")
        elif flag == "none":
            if flags.pop(game, None):
                done.append(game)
            else:
                skipped.append(f"{game} (had no flag)")
        elif status.get(game) == "completed":
            skipped.append(f"{game} (already completed)")
        else:
            flags[game] = {"flag": flag, "at": created}
            done.append(game)
    FLAGS.write_text(json.dumps(flags, indent=1, sort_keys=True, ensure_ascii=False) + "\n")

    n = f"{len(done)} game{'s' if len(done) != 1 else ''}"
    lines = []
    if done:
        lead = f"Removed the flag from {n}" if flag == "none" else f"Marked {n} as {LABELS[flag]}"
        lines.append(f"{lead}: " + ", ".join(done) + ".")
    if skipped:
        lines.append("Skipped: " + ", ".join(skipped) + ".")
    if done:
        lines.append("The dashboard updates in about a minute.")
    return "\n\n".join(lines)


def apply_batch(body: str, created: str) -> str:
    """Several changes in one request, separated by "---" lines (sent from the dashboard's pending changes)."""
    blocks = [b for b in re.split(r"^\s*---\s*$", body or "", flags=re.M) if re.search(r"^\s*[a-z]+:\s*\S", b, re.M | re.I)]
    if len(blocks) <= 1:
        return apply(body, created)
    lines = [f"Saved {len(blocks)} changes:"]
    for n, block in enumerate(blocks, start=1):
        msg = apply(block, created).replace(" The dashboard updates in about a minute.", "").replace("\n\nThe dashboard updates in about a minute.", "")
        lines.append(f"{n}. " + msg.replace("\n\n", " ").strip())
    return "\n".join(lines) + "\n\nThe dashboard updates in about a minute."


if __name__ == "__main__":
    result = apply_batch(os.environ.get("ISSUE_BODY", ""), os.environ.get("ISSUE_CREATED", ""))
    RESULT.write_text(result)
    print(result)
