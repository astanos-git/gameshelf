"""Coming soon + game details for the Discover tab. Runs every Monday after recommend.py.

Needs RAWG_API_KEY. Writes docs/upcoming.json:
- "upcoming": unreleased PS4/PS5 games in categories (a game can be in several):
    series  – next games in the series you played most
    studio  – from the studios you spent most hours with (at least two of their games)
    taste   – matching your taste profile (genres and RAWG tags, same profile as the weekly picks)
    indie   – most-awaited indie games
    big     – most-awaited big releases (PS5, not indie)
    soon    – anything above out in the next 60 days (computed on the page, not stored)
  "Most-awaited" = how many RAWG users added the game. Games you own, dismissed (👎) or adult-only are left out.
- "details": everything shown when you tap a game on Play next → Discover (this week's picks, your wishlist,
  upcoming games): description, studios, release date, screenshots, trailers (when RAWG has them), what
  RAWG players think, how many added it, and for released games the critics' reception from Wikipedia.
Details of released games are cached in rawg_details.json; unreleased ones are refreshed every week
(release dates move).
"""
from __future__ import annotations

import html
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import fetch
from fetch import norm
import math

import requests

from recommend import IGNORED_TAGS, build_profile, engagement, fit, get, load

ROOT = Path(__file__).parent
DOCS = ROOT / "docs"
OUT = DOCS / "upcoming.json"
CACHE = ROOT / "rawg_details.json"
PS = {"PlayStation 5": "PS5", "PlayStation 4": "PS4"}
PER_CATEGORY = 8
ADULT = {"nsfw", "sexual-content", "hentai", "nudity", "erotic", "adult"}


def short_description(text: str, limit: int = 420) -> str:
    """First paragraph or two, cut at a sentence end."""
    text = re.sub(r"#+\s*\w[\w ]{0,30}?(?=[A-Z\n]|$)", "\n", text or "")   # RAWG headings like "###Plot"
    text = re.sub(r"\s+\n", "\n", text.strip())
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip() and not re.match(r"^(english|español|deutsch|français)\b", p.strip(), re.I)]
    out = ""
    for p in paras:
        if len(out) + len(p) > limit and out:
            break
        out = (out + " " + p).strip()
    if len(out) > limit:
        cut = out[:limit]
        out = cut[: cut.rfind(". ") + 1] if ". " in cut else cut.rsplit(" ", 1)[0] + "…"
    return out


def unreleased(x: dict, today: str) -> bool:
    return bool(x.get("tba")) or (x.get("released") or "") > today


def media(slug: str, key: str) -> dict:
    """Screenshots and trailers. RAWG's images are full size: ask for 1280 px wide ones (its resize path)."""
    out = {}
    try:
        shots = get(f"games/{slug}/screenshots", key, page_size=10).get("results") or []
        out["shots"] = [s["image"].replace("/media/", "/media/resize/1280/-/", 1) for s in shots if s.get("image") and not s.get("is_deleted")][:8]
    except Exception as e:
        print(f"  screenshots skipped for {slug}: {e}")
    try:
        mv = get(f"games/{slug}/movies", key).get("results") or []
        out["movies"] = [{"name": m.get("name"), "preview": m.get("preview"), "mp4": (m.get("data") or {}).get("480"), "hd": (m.get("data") or {}).get("max")}
                         for m in mv if (m.get("data") or {}).get("480")][:2]
    except Exception as e:
        print(f"  trailers skipped for {slug}: {e}")
    return out


def reception(name: str, year: str | None) -> dict | None:
    """The first lines of the Wikipedia article's "Reception" section: what critics said, in a few sentences."""
    try:
        hit = fetch.wikipedia_lookup(name, year)
        if not hit.get("title"):
            return None
        title = hit["title"]
        secs = fetch.wiki_get({"action": "parse", "page": title, "prop": "sections", "redirects": 1, "formatversion": 2}).get("parse", {}).get("sections", [])
        sec = next((x for x in secs if x.get("line", "").strip().lower() in ("reception", "critical reception", "reception and sales") and x.get("toclevel") in (1, 2)), None)
        if not sec:
            return None
        page = fetch.wiki_get({"action": "parse", "page": title, "section": sec["index"], "prop": "text", "redirects": 1, "formatversion": 2, "disabletoc": 1}).get("parse", {}).get("text", "")
        page = re.sub(r"<table.*?</table>", " ", page, flags=re.S)                     # the review score box
        paras = [html.unescape(re.sub(r"<[^>]+>", "", p)) for p in re.findall(r"<p>(.*?)</p>", page, re.S)]
        paras = [re.sub(r"\s+", " ", re.sub(r"\[(\d+|[a-z]|note \d+|citation needed)\]", "", p)).strip() for p in paras]
        paras = [p for p in paras if len(p) > 60]
        # skip the "received generally favorable reviews, according to Metacritic" opener when critics' views follow
        views = [p for p in paras if not (re.search(r"aggregat|Metacritic|OpenCritic", p) and len(p) < 320)]
        paras = views or paras
        if not paras:
            return None
        text = short_description(paras[0], 480)
        return {"text": text, "url": f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}"}
    except Exception as e:
        print(f"  reception skipped for {name}: {e}")
        return None


YT_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()
YT_OFF = False          # set when YouTube refuses (quota, bad key): no more lookups this run
TRUSTED = {"playstation", "xbox", "ign", "gamespot", "gametrailers", "game trailers", "nintendo of america", "pc gamer"}
FAKE_CHANNELS = {"screen play", "teaser play", "kh studio", "smart fox", "zeus", "concept creator", "trailer bros", "fan made trailers"}   # they make fake "concept" trailers
NOT_TRAILER = re.compile(r"react|review|explained|\bvs\b|comparison|walkthrough|let.?s play|fan.?made|concept|\bmod\b|ending|\btop \d|parody|honest|analysis|breakdown|tier list|speedrun", re.I)


def youtube_trailer(name: str, studios: list[str], today: str) -> dict:
    """The game's official trailer on YouTube (one search, 100 of the 10,000 free daily units).
    Scores the first results: the game's name in the title, "trailer", "official", posted by the game's publisher or
    developer or by PlayStation, Xbox, IGN...; reactions, reviews, walkthroughs and fan-made videos are left out."""
    global YT_OFF
    try:
        r = requests.get("https://www.googleapis.com/youtube/v3/search", timeout=20, params={
            "part": "snippet", "type": "video", "maxResults": 8, "videoEmbeddable": "true",
            "q": f"{name} official trailer", "key": YT_KEY})
        if r.status_code in (400, 403):
            YT_OFF = True
            print(f"::warning::YouTube lookup refused ({r.status_code}): {r.text[:200]}")
            return {}
        r.raise_for_status()
        items = r.json().get("items") or []
    except Exception as e:
        print(f"  trailer skipped for {name}: {e}")
        return {}
    words = [w for w in norm(name).split() if len(w) > 2 and w not in ("the", "and", "of")] or norm(name).split()
    owners = {norm(x) for x in studios if x}
    best, top = None, 0
    for it in items:
        sn = it.get("snippet") or {}
        title, channel = html.unescape(sn.get("title") or ""), sn.get("channelTitle") or ""
        t, ch = norm(title), norm(channel)
        if not all(w in t.split() for w in words) or ch in FAKE_CHANNELS:      # the game's whole name, from a real channel
            continue
        score = 4 + (3 if "trailer" in t else 0) + (2 if "official" in t else 0)
        score += 3 if ch in TRUSTED or any(o and (o in ch or ch in o) for o in owners) else 0
        score -= 8 if NOT_TRAILER.search(title) else 0
        if score > top:
            best, top = {"id": (it.get("id") or {}).get("videoId"), "title": title, "channel": channel}, score
    if best and best["id"] and top >= 7:
        print(f"  trailer for {name}: {best['title']} ({best['channel']})")
        return {**best, "checked": today}
    return {}


def with_trailer(e: dict | None, today: str) -> dict | None:
    """Adds e["yt"] once a trailer is found; without one, looks again every 2 weeks (trailers come out late)."""
    if not e or not YT_KEY or YT_OFF or (e.get("yt") or {}).get("id"):
        return e
    last = (e.get("yt") or {}).get("checked")
    if last and (date.fromisoformat(today) - date.fromisoformat(last)).days < 14:
        return e
    e["yt"] = youtube_trailer(e.get("name") or "", (e.get("publishers") or []) + (e.get("developers") or []), today) or {"checked": today}
    return e


def details(slug: str, key: str, cache: dict, today: str) -> dict | None:
    hit = cache.get(slug)
    if hit and not unreleased(hit, today) and hit.get("v") == 2:     # released and complete: kept for good
        return with_trailer(hit, today)
    try:
        x = get(f"games/{slug}", key)
    except Exception as e:
        print(f"  details skipped for {slug}: {e}")
        return with_trailer(hit, today)
    cache[slug] = {
        "name": x.get("name"), "released": x.get("released"), "tba": bool(x.get("tba")),
        "description": short_description(x.get("description_raw") or ""),
        "developers": [d["name"] for d in x.get("developers") or []][:3],
        "developer_ids": [[d["id"], d["name"]] for d in x.get("developers") or []][:3],
        "publishers": [p["name"] for p in x.get("publishers") or []][:3],
        "website": x.get("website") or None, "metacritic": x.get("metacritic"),
        "esrb": (x.get("esrb_rating") or {}).get("name"),
        "hook": short_description(x.get("description_raw") or "", 160),
        "art": x.get("background_image_additional") or x.get("background_image"),
        "added": x.get("added") or 0, "playtime": x.get("playtime") or None,
        # RAWG players: share who rated it "exceptional" or "recommended", and how many rated
        "loved": round(sum(r.get("percent") or 0 for r in x.get("ratings") or [] if r.get("title") in ("exceptional", "recommended"))) or None,
        "rating": x.get("rating") or None, "ratings_count": x.get("ratings_count") or 0,
        **media(slug, key), "v": 2, **({"yt": hit["yt"]} if hit and hit.get("yt") else {}),
    }
    released = cache[slug]["released"]
    if released and not cache[slug]["tba"] and released <= today:
        r = reception(cache[slug]["name"], released[:4])
        if r:
            cache[slug]["reception"] = r
    return with_trailer(cache[slug], today)


def summary(x: dict) -> dict:
    return {"slug": x["slug"], "name": x["name"], "image": x.get("background_image"), "released": x.get("released"),
            "tba": bool(x.get("tba")), "metacritic": x.get("metacritic"), "genres": [g["name"] for g in x.get("genres") or []][:3],
            "platforms": [PS[p["platform"]["name"]] for p in x.get("platforms") or [] if p["platform"]["name"] in PS],
            "url": f"https://rawg.io/games/{x['slug']}"}


def on_playstation(x: dict) -> bool:
    plats = {p["platform"]["name"] for p in x.get("platforms") or []}
    parents = {p["platform"]["name"] for p in x.get("parent_platforms") or []}
    return bool(plats & set(PS)) or (not plats and "PlayStation" in parents)


def wish_lookups(wishlist: dict, log: list[str], key: str = "", today: str = "") -> dict:
    """Name-only wishlist games ("pending": no info found when added) are searched again every week.
    Once RAWG knows one, it gets cover, release date, genres and Metacritic, and "found" (date) for the Monday push."""
    from flag import rawg_find
    # "nameonly": added from a showcase before RAWG knew the game. Only an unreleased game with the same name can be it
    # ("Exodus" isn't the older game also called Exodus), so it goes through event_match, not the plain name search
    shown = {x["slug"] for x in load(DOCS / "upcoming.json", {}).get("upcoming", []) if x.get("nameonly")}
    strict = {s for s, w in wishlist.items() if w.get("nameonly") or (w.get("pending") and s in shown)}
    todo = [s for s, w in wishlist.items() if w.get("pending") or s in strict]
    if not todo:
        return wishlist
    out, hits = {}, []
    for s, w in wishlist.items():
        if s in strict:
            x = event_match({"name": w["name"]}, key, today)
            info = {k: v for k, v in summary(x).items() if v} if x else {}
        else:
            info = rawg_find(w["name"], w.get("year")) if w.get("pending") else {}
        if info and (info.get("slug") == s or info.get("slug") not in wishlist):   # a name-only entry usually already sits under the very slug RAWG uses
            new = info.pop("slug")
            out[new] = {**({"image": w["image"]} if w.get("image") else {}), **{k: v for k, v in info.items() if v is not None},
                        "added": w["added"], **({} if w.get("igdb") else {"found": date.today().isoformat()})}      # with IGDB's details there's no news to tell
            hits.append(info["name"])
        else:
            out[s] = w
    if hits:
        (DOCS / "wishlist.json").write_text(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    log.append(f"wishlist lookups: {len(todo)} name-only, found {', '.join(hits) or 'none'}")
    return out


def fill_from_igdb(wishlist: dict, upcoming: list[dict], det_out: dict, log: list[str]) -> None:
    """RAWG is slow with new and small games. Whatever it doesn't have (cover, genres, consoles, date, text, screenshots, trailer)
    is taken from IGDB, for the wishlist and Coming soon. RAWG's own details always win."""
    import games_index
    today, before, done, none = date.today().isoformat(), json.dumps(wishlist, sort_keys=True), {}, []
    rows = [(s, w) for s, w in wishlist.items()] + [(x["slug"], x) for x in upcoming]
    for slug, w in rows:
        d = det_out.get(slug) or {}
        if all(w.get(k) for k in ("image", "genres", "platforms")) and d.get("description") and d.get("art"):
            continue
        if slug not in done:
            rel = d.get("released") or w.get("released")
            gid = w.get("igdb") or games_index.find(w["name"], (rel or w.get("year") or "")[:4] or None, coming=bool(w.get("nameonly") or w.get("tba")))
            done[slug] = games_index.details(gid) if gid else ({}, {})
            if not done[slug][0]:
                none.append(w["name"])
        info, sheet = done[slug]
        if not info:
            continue
        if "wikimedia.org" in (w.get("image") or ""):
            w["image"] = None
        w.update({k: info[k] for k in ("image", "genres", "platforms", "released") if info.get(k) and not w.get(k)})
        if w.get("released"):
            w["tba"] = False
        if w.get("pending") or w.get("nameonly"):
            w.update(igdb=info["igdb"], url=info["url"])
        full = {**d, **{k: v for k, v in sheet.items() if not d.get(k) and k not in ("yt", "tba")}, "name": d.get("name") or w["name"]}
        if not (d.get("yt") or {}).get("id") and sheet.get("yt"):
            full["yt"] = sheet["yt"]
        full["tba"] = not full.get("released")
        det_out[slug] = full
    if json.dumps(wishlist, sort_keys=True) != before:
        (DOCS / "wishlist.json").write_text(json.dumps(wishlist, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    log.append(f"IGDB filled gaps for {sum(1 for i, _ in done.values() if i)} games" + (f"; nothing found for {', '.join(none)}" if none else ""))


def event_match(g: dict, key: str, today: str) -> dict | None:
    """RAWG's entry for a showcase game: its slug when events.json gives one, else a search where the result must
    carry every word of the name (Roman numerals read as numbers: "The Witcher IV" finds "The Witcher 4")."""
    roman = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7"}
    words = lambda t: {roman.get(w, w) for w in norm(t).split() if w not in ("the", "of", "a")}
    try:
        if g.get("rawg"):
            return get(f"games/{g['rawg']}", key)
        res = get("games", key, search=g["name"], page_size=10).get("results") or []
    except Exception as e:
        print(f"  showcase lookup failed for {g['name']}: {e}")
        return None
    want = words(g["name"])
    extra = 1 if len(want) > 1 else 0          # a one-word name ("Exodus") must match exactly, not "Metro Exodus"
    ok = [x for x in res if want <= words(x["name"]) and len(words(x["name"]) - want) <= extra]
    ok = [x for x in ok if unreleased(x, today)]    # a show announces upcoming games: an older one with the same name isn't it
    return max(ok, key=lambda x: (words(x["name"]) == want, x.get("added") or 0)) if ok else None


def main() -> None:
    key = os.environ.get("RAWG_API_KEY", "").strip()
    if not key:
        raise SystemExit("RAWG_API_KEY is not set")
    data = load(DOCS / "data.json", {})
    games = data.get("games", [])
    flags, ratings = load(DOCS / "flags.json", {}), load(DOCS / "ratings.json", {})
    recs, wishlist = load(DOCS / "recommendations.json", {}), load(DOCS / "wishlist.json", {})
    cache = load(CACHE, {})
    today = date.today().isoformat()
    horizon = (date.today() + timedelta(days=3 * 365)).isoformat()

    owned_slugs = {g["rawg_slug"] for g in games if g.get("rawg_slug")}
    owned_names = {norm(n) for g in games for n in [g["name"], *g.get("aliases", [])]}
    mine = lambda x: x["slug"] in owned_slugs or norm(x["name"]) in owned_names
    found: dict[str, dict] = {}
    log: list[str] = []
    feedback = load(DOCS / "pick_feedback.json", {})
    skip = lambda x: mine(x) or feedback.get(x["slug"], {}).get("feedback") in ("down", "hide") \
        or ADULT & {t.get("slug") for t in x.get("tags") or []} or x.get("esrb_rating", {}) and (x.get("esrb_rating") or {}).get("slug") == "adults-only"

    def add(x: dict, cat: str, reason: str) -> bool:
        if skip(x) or not unreleased(x, today) or not on_playstation(x) or (x.get("released") or "") > horizon:
            return False
        e = found.setdefault(x["slug"], {**summary(x), "cats": [], "reasons": {}, "added": x.get("added") or 0})
        if cat not in e["cats"]:
            e["cats"].append(cat); e["reasons"][cat] = reason
        return True

    # 1. Series: the games you engaged with most, one per series
    ranked = sorted((g for g in games if g.get("rawg_slug")), key=lambda g: -engagement(g, flags, ratings))
    seen_series, n_series = set(), 0
    for g in ranked:
        if n_series >= 12:
            break
        label = (g.get("series") or [None])[0]
        if label and label in seen_series:
            continue
        seen_series.add(label or g["name"]); n_series += 1
        try:
            res = get(f"games/{g['rawg_slug']}/game-series", key, page_size=40).get("results", [])
        except Exception as e:
            print(f"  series skipped for {g['name']!r}: {e}")
            continue
        log.append(f"{g['name']}: {len(res)} in series, {sum(1 for x in res if unreleased(x, today))} unreleased")
        n_added = 0
        for x in res:
            if n_added < 2 and add(x, "series", f"Series: {label}" if label else f"Follows {g['name']}"):
                n_added += 1

    # 2. Studios: where you spent the most hours, at least two of their games played
    by_dev: dict[str, list] = {}
    for g in games:
        if (g.get("hours") or 0) > 0:
            for d in g.get("developers") or []:
                by_dev.setdefault(d, []).append(g)
    studios = sorted(((sum(x.get("hours") or 0 for x in gs), d, gs) for d, gs in by_dev.items() if len(gs) >= 2), reverse=True)[:5]
    for hours, dev, gs in studios:
        dev_id = None
        for g in gs:
            if not g.get("rawg_slug"):
                continue
            det = details(g["rawg_slug"], key, cache, today) or {}
            dev_id = next((i for i, n in det.get("developer_ids", []) if norm(n) == norm(dev) or norm(dev) in norm(n) or norm(n) in norm(dev)), None)
            if dev_id:
                break
        if not dev_id:
            log.append(f"studio {dev}: not found on RAWG")
            continue
        res = []
        for order in ("-released", "-added"):          # dated releases, then recently announced (often no date yet)
            try:
                res += get("games", key, developers=dev_id, parent_platforms=2, ordering=order, page_size=40).get("results", [])
            except Exception as e:
                print(f"  studio search skipped for {dev}: {e}")
        res = [x for x in {x["slug"]: x for x in res}.values() if unreleased(x, today) and (x.get("released") or "") <= horizon]
        log.append(f"studio {dev} (#{dev_id}): {len(res)} upcoming, {sum(1 for x in res if on_playstation(x))} on PlayStation")
        for x in res:
            add(x, "studio", f"Studio: {dev}")

    # 3-5. Taste, indie, big releases: announced games with a date in the next 18 months
    window = f"{today},{(date.today() + timedelta(days=548)).isoformat()}"
    def search(**q) -> list[dict]:
        try:
            return get("games", key, dates=window, parent_platforms=2, ordering="-added", page_size=40, **q).get("results", [])
        except Exception as e:
            log.append(f"search failed {q}: {str(e)[:120]}")
            return []

    profile = build_profile(games, flags, ratings, key, feedback)
    pool: dict[str, dict] = {}
    genre_slugs = {g["name"]: g["slug"] for g in get("genres", key, page_size=40).get("results", [])}
    for gn, _ in sorted(profile["genres"].items(), key=lambda x: -x[1])[:3]:
        if gn in genre_slugs:
            pool.update({x["slug"]: x for x in search(genres=genre_slugs[gn])})
    for tg, _ in sorted(profile["tags"].items(), key=lambda x: -x[1])[:4]:
        pool.update({x["slug"]: x for x in search(tags=tg)})
    scored = []
    for x in pool.values():
        taste, genres_x, shared = fit(x, profile)
        if taste >= 0.45 and (x.get("added") or 0) >= 10:
            scored.append((taste * (1 + math.log10(1 + (x.get("added") or 0)) / 4), x, shared))
    n = 0
    for _, x, shared in sorted(scored, key=lambda c: -c[0]):
        why = ", ".join(profile["tag_names"].get(t, t).lower() for t in shared[:2]) or ", ".join(g["name"] for g in (x.get("genres") or [])[:2]).lower()
        if n < PER_CATEGORY and add(x, "taste", f"Your taste: {why}"):
            n += 1
    log.append(f"taste: {len(pool)} candidates, {len(scored)} good fits")

    n = 0
    indie = search(genres=genre_slugs.get("Indie", "indie"))   # RAWG rarely lists consoles for unreleased indies: often empty
    for x in indie:
        if n < PER_CATEGORY and (x.get("added") or 0) >= 3 and add(x, "indie", "Indie, much awaited"):
            n += 1
    n = 0
    for x in search(platforms=187):
        if n < PER_CATEGORY and "Indie" not in {g["name"] for g in x.get("genres") or []} and (x.get("added") or 0) >= 30 \
                and add(x, "big", "Big release, much awaited"):
            n += 1
    # 6. A big showcase (events.json, picked by hand): each game found on RAWG when it can be; games RAWG doesn't
    # know yet still show, by name, with their trailer from YouTube
    ev = load(ROOT / "events.json", {})
    event_only: dict[str, dict] = {}
    if ev.get("games") and today <= ev.get("until", ""):
        hits, by_name = 0, []
        for g in ev["games"]:
            reason = f"{ev['event']}: {g['why']}"
            if feedback.get(re.sub(r"[^a-z0-9]+", "-", g["name"].lower()).strip("-"), {}).get("feedback") in ("down", "hide"):
                continue
            x = event_match(g, key, today)
            if x and feedback.get(x["slug"], {}).get("feedback") in ("down", "hide"):
                continue
            if x:
                plats = {p["platform"]["name"] for p in x.get("platforms") or []}
                why_not = "you own it" if mine(x) else "already out" if not unreleased(x, today) else \
                    f"only on {', '.join(sorted(plats))}" if plats and not plats & set(PS) else ""
                if why_not:
                    print(f"  {g['name']}: left out ({why_not}; RAWG {x['slug']}, released {x.get('released')})")
                    log.append(f"left out {g['name']}: {why_not} (RAWG {x['slug']})")
                    continue
                e = found.setdefault(x["slug"], {**summary(x), "cats": [], "reasons": {}, "added": x.get("added") or 0})
                if g.get("rawg"):
                    e["name"] = g["name"]          # RAWG can still use a working title ("The Witcher (A New Saga Begins)")
                if "event" not in e["cats"]:
                    e["cats"].append("event"); e["reasons"]["event"] = reason
                hits += 1
            else:
                slug = re.sub(r"[^a-z0-9]+", "-", g["name"].lower()).strip("-")
                found[slug] = {"slug": slug, "name": g["name"], "image": None, "released": g.get("released"), "tba": not g.get("released"), "metacritic": None,
                               "genres": [], "platforms": [], "url": None, "cats": ["event"], "reasons": {"event": reason},
                               "added": 0, "nameonly": True}
                hint = {"name": g["name"], "hook": g["why"][0].upper() + g["why"][1:] + ".", "developers": [g["studio"]] if g.get("studio") else [], "released": g.get("released"), "tba": not g.get("released")}
                event_only[slug] = with_trailer({**cache.get("event:" + slug, {}), **hint}, today)
                cache["event:" + slug] = event_only[slug]
                by_name.append(g["name"])
        log.append(f"{ev['event']}: {hits} on RAWG, {len(by_name)} by name only" + (f" ({', '.join(by_name)})" if by_name else ""))

    log.append("per category: " + ", ".join(f"{c} {sum(1 for x in found.values() if c in x['cats'])}" for c in ("event", "series", "studio", "taste", "indie", "big")))

    # one reason to show: the most personal category first
    order = ["event", "series", "studio", "taste", "big", "indie"]
    for x in found.values():
        x["cats"].sort(key=order.index)
        x["reason"] = x["reasons"][x["cats"][0]]
        del x["reasons"]
    upcoming = sorted(found.values(), key=lambda x: (bool(x["tba"] or not x["released"]), x["released"] or "9999", -x["added"]))

    # 3. Wishlist games added by name only: look for them again, and fill them in once they're known
    wishlist = wish_lookups(wishlist, log, key, today)

    # 4. Details for everything shown on Discover
    det_out = {}
    for slug in {*(p["slug"] for p in recs.get("picks", [])), *(s for s, w in wishlist.items() if not w.get("pending") and not (w.get("nameonly") and s not in event_only)), *(x["slug"] for x in upcoming)}:
        d = event_only.get(slug) or details(slug, key, cache, today)
        if d:
            det_out[slug] = {k: v for k, v in d.items() if k != "developer_ids"}
    for g in ev.get("games", []):
        if g.get("rawg") in det_out:
            det_out[g["rawg"]]["name"] = g["name"]

    fill_from_igdb(wishlist, upcoming, det_out, log)

    CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True, ensure_ascii=False))
    OUT.write_text(json.dumps({"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "upcoming": upcoming, "details": det_out,
                               **({"event": {"label": ev["label"], "name": ev["event"]}} if event_only or any("event" in x["cats"] for x in upcoming) else {})}, indent=1, ensure_ascii=False))
    print("::notice::Coming soon details: " + " | ".join(log))
    print(f"::notice::Coming soon: {len(upcoming)} games" + (": " + ", ".join(f"{x['name']} ({x['released'] or 'TBA'})" for x in upcoming[:5]) if upcoming else ""))


if __name__ == "__main__":
    main()
