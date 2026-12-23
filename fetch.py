"""Fetch PlayStation data + Metacritic scores and write docs/data.json for the dashboard.

Env vars (set as GitHub Actions secrets):
  PSN_NPSSO     your NPSSO token (required)
  RAWG_API_KEY  free key from https://rawg.io/apidocs (optional, for Metacritic/genres)
"""
from __future__ import annotations

import difflib
import hashlib
import html
import math
import json
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).parent
OUT = ROOT / "docs" / "data.json"
CACHE = ROOT / "rawg_cache.json"          # remembers RAWG lookups between runs
TROPHY_CACHE = ROOT / "trophy_dates.json" # when each trophy was earned, per trophy list
IGDB_CACHE = ROOT / "igdb_cache.json"     # IGDB times to beat, for the games without a HowLongToBeat time
HLTB_CACHE = ROOT / "hltb_cache.json"     # remembers HowLongToBeat lookups
TROPHY_BUDGET_S = 35 * 60                 # max time per run spent on trophy dates
OVERRIDES = ROOT / "overrides.json"       # manual fixes: {"PSN name": "rawg-slug" or null}

# ---------------------------------------------------------------- helpers

NOISE = re.compile(
    r"\b(ps4|ps5|playstation ?[45]|ps4 (&|and) ps5|ps5 version|ps4 version|"
    r"digital|deluxe|standard|edition|remastered edition)\b|[™®©:'’\-–—.,!()\[\]]"
)


def norm(name: str) -> str:
    """Normalise a title so the same game matches across PSN endpoints."""
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = NOISE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def trophy_set(ts) -> dict:
    return {"bronze": ts.bronze, "silver": ts.silver, "gold": ts.gold, "platinum": ts.platinum}


# ---------------------------------------------------------------- a copy of the project used by someone else

# Your own data: cleared when the project signs in to a different PSN account (someone set up their own copy).
# Game information shared by everyone (RAWG, HowLongToBeat, Wikipedia, title → trophy list, guides) is kept.
PERSONAL_RESET = {"flags.json": {}, "ratings.json": {}, "goals.json": {}, "queue.json": [], "wishlist.json": {},
                  "pick_feedback.json": {}, "snapshots.json": [], "year_hours.json": {}}
PERSONAL_DELETE = ["recommendations.json", "upcoming.json"]


def start_fresh_if_new_account(account_id: str, online_id: str) -> bool:
    prev = (json.loads(OUT.read_text()) if OUT.exists() else {}).get("profile") or {}
    if not prev:
        return False
    same = prev["account_id"] == account_id if prev.get("account_id") and account_id else prev.get("online_id", "").lower() == online_id.lower()
    if same:
        return False
    print(f"::notice::New PSN account ({online_id}, previously {prev.get('online_id')}): starting fresh, the previous owner's data is cleared.")
    for name, empty in PERSONAL_RESET.items():
        (ROOT / "docs" / name).write_text(json.dumps(empty) + "\n")
    for name in PERSONAL_DELETE:
        (ROOT / "docs" / name).unlink(missing_ok=True)
    TROPHY_CACHE.unlink(missing_ok=True)                    # when *you* earned each trophy
    for f in (ROOT / "docs" / "trophies").glob("*.json"):   # earned / not earned per trophy
        f.unlink()
    OUT.write_text(json.dumps({"games": [], "login": {}}) + "\n")
    return True


# ---------------------------------------------------------------- PSN

_T0 = time.time()


def lap(label: str) -> None:
    """Print how long the refresh has been running, to see which step is slow."""
    print(f"  [{time.time() - _T0:5.0f}s] {label}", flush=True)


def fetch_psn(npsso: str) -> dict:
    """Pull everything we need from PSN into plain dicts."""
    from psnawp_api import PSNAWP

    me = PSNAWP(npsso).me()
    print(f"Signed in as {me.online_id}"); lap("signed in")
    account_id = str(getattr(me, "account_id", "") or "")
    start_fresh_if_new_account(account_id, me.online_id)

    summary = me.trophy_summary()
    avatar = None
    try:
        urls = me.get_profile_legacy()["profile"].get("avatarUrls", [])
        avatar = urls[-1]["avatarUrl"] if urls else None
    except Exception as e:  # cosmetic only
        print(f"  avatar skipped: {e}")

    profile = {
        "online_id": me.online_id,
        "account_id": account_id,
        "avatar": avatar,
        "trophy_level": summary.trophy_level,
        "level_progress": summary.progress,
        "earned": trophy_set(summary.earned_trophies),
    }

    trophies = []
    for t in me.trophy_titles(limit=None, page_size=800):          # the API's maximum: 1 request for most libraries
        trophies.append({
            "np_id": t.np_communication_id,
            "name": t.title_name,
            "icon": t.title_icon_url,
            "platforms": sorted(p.value for p in t.title_platform),
            "progress": t.progress or 0,
            "earned": trophy_set(t.earned_trophies),
            "defined": trophy_set(t.defined_trophies),
            "last_trophy": iso(t.last_updated_datetime),
            "has_groups": bool(t.has_trophy_groups),
            "set_version": t.trophy_set_version,
        })
    print(f"  {len(trophies)} trophy lists"); lap("trophy lists")

    stats = []
    for s in me.title_stats(limit=None):
        stats.append({
            "title_id": s.title_id,
            "name": s.name,
            "image": s.image_url,
            "platform": {"ps4_game": "PS4", "ps5_native_game": "PS5"}.get(s.category.value if s.category else "", None),
            "hours": round(s.play_duration.total_seconds() / 3600, 1) if s.play_duration else 0,
            "first_played": iso(s.first_played_date_time),
            "last_played": iso(s.last_played_date_time),
        })
    print(f"  {len(stats)} played titles (PS4/PS5)"); lap("play time")

    owned = []
    def entitlements():
        """Everything you own, including add-ons and themes, so it's long: ask for big pages, the old size if PSN refuses."""
        try:
            return list(me.game_entitlements(limit=None, page_size=500))
        except Exception as e:
            print(f"  big pages refused for owned games ({str(e)[:80]}), using small ones")
            return list(me.game_entitlements(limit=None))
    try:
        for e in entitlements():
            if e.get("isBeta") or e.get("isGame") is False:
                continue
            tm, cm, gm = e.get("titleMeta") or {}, e.get("conceptMeta") or {}, e.get("gameMeta") or {}
            owned.append({
                "title_id": tm.get("titleId"),
                "concept_id": cm.get("conceptId"),
                "name": cm.get("name") or tm.get("name") or gm.get("name"),
                "image": tm.get("imageUrl") or cm.get("iconUrl") or gm.get("iconUrl"),
                "platform": "PS5" if gm.get("packageType") == "PSGD" else "PS4",
                "acquired": e.get("activeDate"),
                # claimed through PS Plus (monthly or catalog game) rather than bought: you keep it only while subscribed
                "plus": (e.get("rewardMeta") or {}).get("rewardMembershipType") == "PS_PLUS",
            })
        print(f"  {len(owned)} owned titles (PS4/PS5 digital)"); lap("owned games")
    except Exception as e:
        print(f"  owned games skipped: {e}")

    title_to_np = map_titles(me, stats, owned); lap("title matching")

    fetch_trophy_dates(me, trophies); lap("trophy details")
    fetch_group_names(me, trophies); lap("DLC names")

    return {"profile": profile, "trophies": trophies, "stats": stats, "owned": owned, "title_to_np": title_to_np}


# ---------------------------------------------------------------- title IDs -> trophy lists

TITLE_CACHE = ROOT / "title_map.json"   # {title id: trophy list id, or {"none": date checked}}
TITLE_RETRY_DAYS = 30


def map_titles(me, stats: list[dict], owned: list[dict]) -> dict:
    """Map PS4/PS5 title IDs to trophy lists so versions and names line up.

    A title's trophy list never changes, so known matches are kept and only new titles are
    looked up (5 per request). Titles without a list yet (often games never started) are
    checked again once you play them, or after 30 days.
    """
    cache = json.loads(TITLE_CACHE.read_text()) if TITLE_CACHE.exists() else {}
    today = datetime.now(timezone.utc).date().isoformat()
    last_played = {s["title_id"]: (s.get("last_played") or "")[:10] for s in stats if s.get("title_id")}

    def needs_lookup(tid: str) -> bool:
        hit = cache.get(tid)
        if hit is None:
            return True
        if isinstance(hit, str):
            return False
        checked = hit.get("none", "2000-01-01")
        played_since = last_played.get(tid, "") > checked
        old = (datetime.fromisoformat(today) - datetime.fromisoformat(checked)).days > TITLE_RETRY_DAYS
        return played_since or old

    ids = sorted(t for t in {x["title_id"] for x in stats + owned if x.get("title_id")} if needs_lookup(t))
    for i in range(0, len(ids), 5):
        batch = ids[i:i + 5]
        try:
            found = {t.np_title_id: t.np_communication_id for t in me.trophy_titles_for_title(batch)
                     if t.np_title_id and t.np_communication_id}
            for tid in batch:
                cache[tid] = found.get(tid) or {"none": today}
        except Exception as e:
            print(f"  trophy/title mapping batch skipped: {e}")
    TITLE_CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True))
    print(f"  title matching: {len(ids)} looked up, {sum(1 for v in cache.values() if isinstance(v, str))} known")
    return {tid: np for tid, np in cache.items() if isinstance(np, str)}


# ---------------------------------------------------------------- trophy dates

TIER_INDEX = {"bronze": 0, "silver": 1, "gold": 2, "platinum": 3}


TROPHY_VERSION = 2   # bump to re-read every trophy list (2: keep full trophy details)
TROPHY_DIR = ROOT / "docs" / "trophies"


def trophy_row(tr) -> dict:
    """One trophy, with short keys to keep the files small."""
    rate = tr.trophy_earn_rate
    row = {"id": tr.trophy_id, "n": tr.trophy_name, "d": tr.trophy_detail, "t": tr.trophy_type.value if tr.trophy_type else None,
           "i": tr.trophy_icon_url, "g": tr.trophy_group_id, "e": bool(tr.earned),
           "at": iso(tr.earned_date_time) if tr.earned else None,
           "r": round(float(rate), 1) if rate not in (None, "") else None}
    if tr.trophy_hidden:
        row["h"] = True
    target = getattr(tr, "trophy_progress_target_value", None)
    if target and not tr.earned:
        row["p"] = f"{tr.progress or 0}/{target}"
    return row


def fetch_trophy_dates(me, trophies: list[dict]) -> None:
    """Read each trophy list: save full details to docs/trophies/<list>.json and attach
    {"YYYY-MM": [bronze, silver, gold, platinum]} plus your rarest earned trophies.

    Only lists that changed since the last run are fetched (2 requests each), so the
    first run is slow and later runs are quick. Stops after a time budget and
    continues on the next refresh.
    """
    from psnawp_api.models.trophies import PlatformType

    cache = json.loads(TROPHY_CACHE.read_text()) if TROPHY_CACHE.exists() else {}
    started, fetched, pending = time.time(), 0, 0
    for t in trophies:
        entry = cache.get(t["np_id"])
        if not entry or entry.get("updated") != t["last_trophy"] or entry.get("v", 1) < TROPHY_VERSION:
            if time.time() - started > TROPHY_BUDGET_S:
                pending += 1
            else:
                try:
                    plats = [p for p in t["platforms"] if p != "UNKNOWN"]
                    plat = PlatformType("PS5" if "PS5" in plats else (plats[0] if plats else "PS4"))
                    months: dict[str, list[int]] = {}
                    rows = []
                    for tr in me.trophies(t["np_id"], plat, include_progress=True, trophy_group_id="all"):
                        rows.append(trophy_row(tr))
                        if tr.earned and tr.earned_date_time and tr.trophy_type:
                            m = months.setdefault(tr.earned_date_time.strftime("%Y-%m"), [0, 0, 0, 0])
                            m[TIER_INDEX[tr.trophy_type.value]] += 1
                    TROPHY_DIR.mkdir(parents=True, exist_ok=True)
                    (TROPHY_DIR / f"{t['np_id']}.json").write_text(json.dumps(
                        {"list": t["name"], "platforms": t["platforms"], "trophies": rows},
                        ensure_ascii=False, separators=(",", ":")))
                    rare = sorted((r for r in rows if r["e"] and r["r"] is not None), key=lambda r: r["r"])[:5]
                    entry = cache[t["np_id"]] = {"updated": t["last_trophy"], "months": months, "v": TROPHY_VERSION,
                                                 "rare": [{k: r[k] for k in ("n", "t", "r", "at", "i")} for r in rare]}
                    fetched += 1
                except Exception as e:
                    print(f"  trophy dates skipped for {t['name']!r}: {e}")
        t["months"] = (entry or {}).get("months", {})
        t["rare"] = (entry or {}).get("rare", [])
    TROPHY_CACHE.write_text(json.dumps(cache, sort_keys=True, separators=(",", ":")))
    print(f"  trophy dates: {fetched} lists fetched" + (f", {pending} left for the next refresh" if pending else ""))


def add_months(a: dict, b: dict) -> dict:
    out = {k: list(v) for k, v in a.items()}
    for k, v in b.items():
        out[k] = [x + y for x, y in zip(out.get(k, [0, 0, 0, 0]), v)]
    return out


def estimate_hours_by_year(g: dict) -> dict[str, float]:
    """Split a game's lifetime playtime across years (PSN only gives the total).

    Half is spread evenly over the days between first and last played, half follows
    when trophies were earned. Falls back to whichever signal exists.
    """
    hours = g["hours"]
    if not hours:
        return {}
    first, last = g.get("first_played"), g.get("last_played")
    by_days: dict[str, float] = {}
    if first and last:
        d0, d1 = datetime.fromisoformat(first).date(), datetime.fromisoformat(last).date()
        span = max((d1 - d0).days, 0) + 1
        for y in range(d0.year, d1.year + 1):
            a, b = max(d0, datetime(y, 1, 1).date()), min(d1, datetime(y, 12, 31).date())
            by_days[str(y)] = ((b - a).days + 1) / span
    elif last or first:
        by_days[(last or first)[:4]] = 1.0

    by_trophy: dict[str, float] = {}
    lo, hi = (first or "0000")[:4], (last or "9999")[:4]
    counts: dict[str, int] = {}
    for month, tiers in (g.get("months") or {}).items():
        if lo <= month[:4] <= hi:
            counts[month[:4]] = counts.get(month[:4], 0) + sum(tiers)
    total = sum(counts.values())
    if total:
        by_trophy = {y: n / total for y, n in counts.items()}

    if by_days and by_trophy:
        share = {y: 0.5 * by_days.get(y, 0) + 0.5 * by_trophy.get(y, 0) for y in set(by_days) | set(by_trophy)}
    else:
        share = by_days or by_trophy
    return {y: round(hours * s, 1) for y, s in sorted(share.items()) if round(hours * s, 1) > 0}


YEAR_HOURS = ROOT / "docs" / "year_hours.json"    # {year: {game: total hours at the last refresh of that year}}


def split_hours(g: dict, closed: dict[str, dict]) -> dict[str, float]:
    """Hours per year, with finished years frozen: a game you go on playing in January adds to the new year only,
    instead of having its total spread again over both. `closed` holds the totals of years that are over."""
    for y in sorted(closed, reverse=True):
        then = next((closed[y][n] for n in (g["name"], *g.get("aliases", [])) if n in closed[y]), None)
        if then is None:
            continue                                      # not known at the time: estimate as before
        end, start = f"{y}-12-31", f"{int(y) + 1}-01-01"
        first, last = g.get("first_played"), g.get("last_played")
        if not last or last[:10] < start:
            return split_hours(g, {k: v for k, v in closed.items() if k < y})
        months = g.get("months") or {}
        old = {**g, "hours": then, "first_played": min(first, end) if first else None, "last_played": end if then else None,
               "months": {m: t for m, t in months.items() if m[:4] <= y}}
        new = {**g, "hours": max(0, g["hours"] - then), "first_played": max(first or start, start),
               "months": {m: t for m, t in months.items() if m[:4] > y}}
        return {**split_hours(old, {k: v for k, v in closed.items() if k < y}), **estimate_hours_by_year(new)}
    return estimate_hours_by_year(g)


def year_split(games: list[dict], today: str | None = None) -> None:
    """Set hours_by_year on every game, and note this year's totals so far (the last note of the year becomes final)."""
    year = (today or datetime.now(timezone.utc).date().isoformat())[:4]
    totals = json.loads(YEAR_HOURS.read_text()) if YEAR_HOURS.exists() else {}
    closed = {y: t for y, t in totals.items() if y < year}
    for g in games:
        g["hours_by_year"] = split_hours(g, closed)
    totals[year] = {g["name"]: g["hours"] for g in games}
    YEAR_HOURS.write_text(json.dumps(totals, ensure_ascii=False, indent=0, sort_keys=True) + "\n")


def loose(name: str) -> str:
    """Compare names ignoring odd spaces (PSN uses non-breaking spaces in some titles)."""
    return re.sub(r"\s+", " ", (name or "").replace("\xa0", " ")).strip()


TRANSLATED = re.compile(r"[éèêàçùâîôû]|\b(l'|d'|le|la|les|du|des|et|de|el|los|der|die|und)\b", re.I)


PLATFORM_SUFFIX = re.compile(r"\s*[-–:]?\s*\b(PS4™?\s*(&|and)\s*PS5™?|PS5™?\s*(&|and)\s*PS4™?|PS[45] Version|\(PS[45]\))\s*$", re.I)


def looks_translated(name: str) -> bool:
    """The Swiss store translates some titles into French: prefer the playtime/trophy name for those."""
    return bool(TRANSLATED.search(name.replace("’", "'")))


def names_override() -> dict:
    return (json.loads(OVERRIDES.read_text()) if OVERRIDES.exists() else {}).get("names", {})


# ---------------------------------------------------------------- merge

def build_games(raw: dict) -> list[dict]:
    """Merge trophies, playtime and ownership into one row per game."""
    games: dict[str, dict] = {}
    key_of_title: dict[str, str] = {}   # title_id -> game key
    key_of_concept: dict[str, str] = {}
    key_of_np: dict[str, str] = {}

    NAME_RANK = {"owned": 2, "playtime": 1, "trophies": 0}  # store name first, unless it's translated

    def row(key: str, name: str, source: str) -> dict:
        g = games.setdefault(key, {
            "name": name, "names": {}, "image": None, "platforms": set(), "owned": False, "acquired": None,
            "hours": 0.0, "first_played": None, "last_played": None,
            "progress": None, "earned": None, "defined": None, "last_trophy": None, "has_trophies": False, "months": {}, "trophy_lists": [], "rare": [],
        })
        name = re.sub(r"\s+Trophies$", "", (name or "").strip())  # some trophy lists are called "<game> Trophies"
        if name:
            rank = -1 if source == "owned" and looks_translated(name) else NAME_RANK[source]
            g["names"][name] = max(g["names"].get(name, -9), rank)
        return g

    # 1. Owned games (group PS4/PS5 versions by concept)
    for o in raw["owned"]:
        key = key_of_concept.get(o["concept_id"]) or norm(o["name"])
        if o["concept_id"]:
            key_of_concept[o["concept_id"]] = key
        if o["title_id"]:
            key_of_title[o["title_id"]] = key
        g = row(key, o["name"], "owned")
        g["owned"] = True
        g.setdefault("_plus", []).append(bool(o.get("plus")))
        g["platforms"].add(o["platform"])
        g["image"] = g["image"] or o["image"]
        if o["acquired"] and (not g["acquired"] or o["acquired"] < g["acquired"]):
            g["acquired"] = o["acquired"]

    # 2. Playtime (summed across versions)
    for s in raw["stats"]:
        key = key_of_title.get(s["title_id"]) or norm(s["name"])
        key_of_title.setdefault(s["title_id"], key)
        g = row(key, s["name"], "playtime")
        if s["platform"]:
            g["platforms"].add(s["platform"])
        g["image"] = g["image"] or s["image"]
        g["hours"] = round(g["hours"] + s["hours"], 1)
        if s["first_played"] and (not g["first_played"] or s["first_played"] < g["first_played"]):
            g["first_played"] = s["first_played"]
        if s["last_played"] and (not g["last_played"] or s["last_played"] > g["last_played"]):
            g["last_played"] = s["last_played"]

    for tid, np_id in raw["title_to_np"].items():
        if tid in key_of_title:
            key_of_np.setdefault(np_id, key_of_title[tid])

    # 3. Trophies (if several lists map to one game, keep the most advanced one)
    for t in raw["trophies"]:
        key = key_of_np.get(t["np_id"]) or norm(t["name"])
        g = row(key, t["name"], "trophies")
        g["platforms"].update(p for p in t["platforms"] if p != "UNKNOWN")
        g["image"] = g["image"] or t["icon"]
        g["months"] = add_months(g["months"], t.get("months") or {})  # every list counts toward yearly stats
        g["trophy_lists"].append({"id": t["np_id"], "platforms": [p for p in t["platforms"] if p != "UNKNOWN"], "progress": t["progress"],
                                  "groups": t.get("group_names") or {}})
        g["rare"] = sorted(g["rare"] + (t.get("rare") or []), key=lambda r: r["r"])[:5]
        if g["progress"] is None or t["progress"] > g["progress"]:
            g.update(progress=t["progress"], earned=t["earned"], defined=t["defined"],
                     last_trophy=t["last_trophy"], has_trophies=True)

    english = {loose(k): v for k, v in names_override().items()}
    out = []
    for g in games.values():
        # Display the original name: your English-name list first, then playtime > trophy list > store name.
        seen = g.pop("names")
        plus = g.pop("_plus", [])
        if plus and all(plus):
            g["via_plus"] = True       # only through PS Plus: no bought copy
        best = max(seen, key=lambda n: seen[n]) if seen else g["name"]
        g["name"] = next((english[loose(n)] for n in seen if loose(n) in english), best)
        g["name"] = PLATFORM_SUFFIX.sub("", g["name"]).strip() or g["name"]   # "Kena PS4 & PS5" -> "Kena"
        g["aliases"] = sorted(n for n in seen if n != g["name"])
        g["trophy_lists"].sort(key=lambda x: -x["progress"])  # most advanced list first
        g["platforms"] = sorted(g["platforms"])
        if g["defined"]:
            earned_n = sum(g["earned"].values())
            total_n = sum(g["defined"].values())
            g["trophies_earned"], g["trophies_total"] = earned_n, total_n
            g["platinum"] = g["earned"]["platinum"] > 0
        else:
            g["trophies_earned"] = g["trophies_total"] = 0
            g["platinum"] = False
        played = g["hours"] > 0 or (g["progress"] or 0) > 0 or g["last_played"]
        if g["platinum"] or g["progress"] == 100:
            g["status"] = "completed"
        elif played:
            g["status"] = "started"
        else:
            g["status"] = "unplayed"
        g["last_activity"] = max(filter(None, [g["last_played"], g["last_trophy"]]), default=None)
        out.append(g)
    year_split(out)
    return out


# ---------------------------------------------------------------- RAWG / Metacritic

def enrich(games: list[dict], key: str | None) -> None:
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    overrides = json.loads(OVERRIDES.read_text()) if OVERRIDES.exists() else {}
    looked_up = again = 0
    today = datetime.now(timezone.utc).date()
    age = lambda d: (today - datetime.fromisoformat(d or "2000-01-01").date()).days

    for g in games:
        name = g["name"]
        info = cache.get(name)
        if name in overrides and (info or {}).get("slug") != overrides[name]:
            info = None  # override changed -> refetch
        elif info is not None and not info.get("slug") and name not in overrides and \
                age(info.get("tried")) > 30:
            info = None  # not on RAWG last time
        elif info and info.get("slug") and key and age(info.get("checked")) > 14 and (
                not info.get("genres") or not info.get("released") or (not info.get("metacritic") and age(info["released"]) < 400)):
            # a new release: RAWG fills in genres, date and score over the first months
            fresher = rawg_lookup(name, info["slug"], key, True)
            if fresher:
                info = cache[name] = {**fresher, **({"ask": info["ask"]} if info.get("ask") else {})}
            again += 1
            time.sleep(0.25)
        if info is None and key:
            info = rawg_lookup(name, overrides.get(name, ""), key, name in overrides, g["platforms"], min(filter(None, [g.get("first_played"), g.get("last_trophy"), g.get("last_played")]), default=None))
            if info is not None:
                cache[name] = info
            looked_up += 1
            time.sleep(0.25)
        info = info or {}
        g["metacritic"] = info.get("metacritic")
        g["genres"] = info.get("genres", [])
        g["released"] = info.get("released")
        g["rawg_slug"] = info.get("slug")
        g["ask"] = info.get("ask") if name not in overrides else None

    CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True, ensure_ascii=False))
    print(f"RAWG: {looked_up} new lookups, {again} recent releases read again, {len(cache)} cached")


ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8"}


def title_words(t: str) -> list[str]:
    t = re.sub(r"\((19|20)\d\d\)$|\bvr$", "", search_name(t).replace("’", "'").replace("'", "").replace("&", " and ").strip(), flags=re.I)
    return [ROMAN.get(w, w) for w in re.sub(r"[^a-z0-9]+", " ", norm(t)).split() if w not in ("the", "and")]


def title_match(ours: str, theirs: str) -> float:
    """1 for the same title (also with its parts swapped: "Hellblade II: Senua's Saga"), 0.88-1 for a near miss with the same
    numbers in it, 0 for another game."""
    a, b = title_words(ours), title_words(theirs)
    if not a or [w for w in sorted(a) if w.isdigit()] != [w for w in sorted(b) if w.isdigit()] or \
            sorted(re.findall(r"\d+", " ".join(a))) != sorted(re.findall(r"\d+", " ".join(b))):
        return 0
    if "".join(a) == "".join(b) or (len(a) > 2 and sorted(a) == sorted(b)):
        return 1
    ratio = difflib.SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
    return ratio if ratio >= .88 else 0


RAWG_PLATFORMS = {"PS5": 187, "PS4": 18, "PS3": 16, "PSVITA": 19}
EDITION = re.compile(r"\b(edition|bundle|deluxe|goty|demo|prologue|beta)\b", re.I)


def pick_match(name: str, results: list[dict], platforms: list[str], played: str | None = None) -> tuple[dict | None, list[dict]]:
    """Which RAWG result is our game, and the other possibilities when that isn't certain (the dashboard then asks you).

    Same title wins; among those, a game RAWG lists on our console. Two real candidates (DOOM 1993 / 2016), an old game that never
    came to our console, or only a similar title: take the likeliest for now and ask.
    """
    ids = {RAWG_PLATFORMS[p] for p in platforms if p in RAWG_PLATFORMS} or set(RAWG_PLATFORMS.values())
    here = lambda x: any(p["platform"]["id"] in ids for p in x.get("platforms") or [])
    year = lambda x: int((x.get("released") or "0")[:4])
    added = lambda x: x.get("added") or 0
    cands = [x for x in {x["slug"]: x for x in results}.values()
             if not (played and x.get("released") and x["released"][:4] > played[:4])]      # you can't have played it before it came out
    exact = [x for x in cands if title_match(name, x["name"]) == 1]
    if not EDITION.search(name):          # "Nioh: Complete Edition" is still Nioh: the plain entry is the one we want
        exact = [x for x in exact if not EDITION.search(x["name"])] or exact
    if exact:
        ours = [x for x in exact if here(x)] or exact
        best = max(ours, key=added)
        others = [x for x in ours if x is not best and added(x) >= max(20, .03 * added(best)) and abs(year(x) - year(best)) > 1]
        old = not here(best) and "PS3" not in platforms and 0 < year(best) < 2013
        return best, [best, *sorted(others, key=added, reverse=True)[:3]] if others or old else []
    a = title_words(name)
    def close(x: dict) -> float:
        b = title_words(x["name"])
        n = min(len(a), len(b))
        longer = n >= 2 and a[:n] == b[:n]                # "Dying Light 2" / "Dying Light 2 Stay Human", "Hunt: Showdown" / "... 1896"
        # a word more or less, wherever it is ("Resident Evil 9: Requiem")
        inside = n >= 3 and (set(a) <= set(b) or set(b) <= set(a))
        return max(title_match(name, x["name"]), .9 if longer and not EDITION.search(x["name"]) else 0, .87 if inside else 0,
                   difflib.SequenceMatcher(None, " ".join(a), " ".join(b)).ratio())
    near = sorted(((round(close(x), 2), (x.get("released") or "9999") <= datetime.now(timezone.utc).date().isoformat(), here(x), added(x), x["slug"], x) for x in cands), key=lambda t: t[:5], reverse=True)
    near = [t for t in near if t[0] >= .8][:4]
    # a different number is another game until you say so (Dying Light / Dying Light 2); a year like 1896 isn't one
    digits = lambda ws: sorted(d for d in re.findall(r"\d+", " ".join(ws)) if len(d) < 4)
    sure = [t for t in near if t[0] >= .88 and digits(title_words(t[5]["name"])) == digits(a)]
    return (sure[0][5] if sure else None), [t[5] for t in near]


def rawg_info(hit: dict) -> dict:
    return {"slug": hit.get("slug"), "metacritic": hit.get("metacritic"), "genres": [x["name"] for x in hit.get("genres") or []],
            "released": hit.get("released"), "checked": datetime.now(timezone.utc).date().isoformat()}


def rawg_lookup(name: str, slug: str | None, key: str, forced: bool, platforms: list[str] = (), played: str | None = None) -> dict | None:
    """{'slug','metacritic','genres','released','checked'}, plus 'ask' (the possible games) when the match isn't certain.
    Without a slug: no match, tried again in a month. None: RAWG didn't answer, tried again next run."""
    try:
        if forced:
            if not slug:
                return {}  # override set to null: deliberately no match
            r = requests.get(f"https://api.rawg.io/api/games/{slug}", params={"key": key}, timeout=20)
            r.raise_for_status()
            return rawg_info(r.json())
        results: list[dict] = []
        # our console first, then everything (RAWG often lacks the platforms of recent games)
        console = ",".join(str(RAWG_PLATFORMS[p]) for p in platforms if p in RAWG_PLATFORMS) or "187,18"
        q = search_name(name)
        swapped = " ".join(reversed(re.split(r"\s*:\s*", q))) if ":" in q else ""       # "Legendary Edition: Mass Effect"
        for search, extra in ((q, {"search_precise": "true", "platforms": console}), (q, {"platforms": console}), (q, {}),
                              (re.sub(r"[^\w']+", " ", q), {}), (swapped, {})):
            if not search:
                continue
            r = requests.get("https://api.rawg.io/api/games", timeout=20, params={"key": key, "search": search, "page_size": 12, **extra})
            r.raise_for_status()
            results += r.json().get("results", [])
            if any(title_match(name, x["name"]) == 1 for x in results):
                break
        hit, ask = pick_match(name, results, list(platforms), played)
        info = rawg_info(hit) if hit else {"tried": datetime.now(timezone.utc).date().isoformat()}
        if ask:
            info["ask"] = [{"slug": x["slug"], "name": x["name"], "year": (x.get("released") or "")[:4],
                            "platforms": [p["platform"]["name"] for p in x.get("platforms") or []][:6]} for x in ask]
        return info
    except Exception as e:
        print(f"  RAWG failed for {name!r}: {str(e).split('?')[0]}")
        return None  # not cached -> retried next run


# ---------------------------------------------------------------- HowLongToBeat

SEARCH_NOISE = re.compile(
    r"[™®©]|\((ps4|ps5)\)|\b(ps5|ps4) version\b|\b(ps4|ps5)( ?(&|and) ?(ps4|ps5))?\b|"
    r"\b(digital )?(deluxe|standard|gold|ultimate|complete|definitive|legacy|enhanced|game of the year|goty) edition\b",
    re.I)


def search_name(name: str) -> str:
    s = name.replace("’", "'").replace("\xa0", " ").replace("Ⅲ", "III")
    s = re.sub(r"\s+", " ", re.sub(r"[™®©]", " ", s))
    s = SEARCH_NOISE.sub(" ", s)
    s = re.sub(r"\s*[—–]\s*remastered$|\s+vr$|\s+\([^)]*\)$|\s+trophy set$", "", s.strip(), flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" -–:")


IGDB_PLATFORMS = {167: 187, 48: 18, 9: 16, 46: 19}      # IGDB's console ids -> RAWG's, so pick_match works for both


def igdb_session(ident: str, secret: str) -> requests.Session:
    r = requests.post("https://id.twitch.tv/oauth2/token", timeout=20,
                      data={"client_id": ident, "client_secret": secret, "grant_type": "client_credentials"})
    r.raise_for_status()
    s = requests.Session()
    s.headers.update({"Client-ID": ident, "Authorization": "Bearer " + r.json()["access_token"]})
    return s


def igdb_ask(s: requests.Session, endpoint: str, query: str) -> list[dict]:
    for attempt in range(4):
        time.sleep(.27)              # at most 4 requests a second
        r = s.post(f"https://api.igdb.com/v4/{endpoint}", data=query.encode(), timeout=30)
        if r.status_code != 429:
            break
        time.sleep(2)
    r.raise_for_status()
    return r.json()


def igdb_match(s: requests.Session, g: dict, name: str) -> dict | None:
    """Our game on IGDB, or None when it isn't there or isn't certain."""
    def shape(x: dict) -> dict:
        t = x.get("first_release_date")
        return {"slug": x["slug"], "name": x["name"], "id": x["id"], "added": x.get("total_rating_count") or 0,
                "released": datetime.fromtimestamp(t, timezone.utc).date().isoformat() if t else None,
                "platforms": [{"platform": {"id": IGDB_PLATFORMS.get(p, 0)}} for p in x.get("platforms", [])]}
    q = re.sub(r'["\\;]', " ", search_name(name)).strip()
    year = int((g.get("released") or "0")[:4])        # RAWG's, already checked: tells games with the same name apart
    for search in dict.fromkeys((q, " ".join(re.sub(r"[^\w']+", " ", q).split()))):
        hits = [shape(x) for x in igdb_ask(s, "games", f'search "{search}"; fields name,slug,first_release_date,platforms,total_rating_count; limit 30;')]
        same = [x for x in hits if year and x["released"] and abs(int(x["released"][:4]) - year) <= 1]
        best, options = pick_match(name, same or hits, g["platforms"], g.get("first_played"))
        if best and (same or not options):
            return best
    return None


def igdb_times(t: dict) -> dict | None:
    """IGDB's hastily / normally / completely are the main story / with extras / everything. Only believed when at least 3 players
    gave them and they make sense together (Battlefield 6: 182 h, but 65 h for everything)."""
    hours = lambda k: round(t[k] / 3600, 1) if t.get(k) else None
    main, extra, full = hours("hastily"), hours("normally"), hours("completely")
    known = [v for v in (main, extra, full) if v]
    if (t.get("count") or 0) < 3 or not (main or extra) or any(a > b * 1.05 for a, b in zip(known, known[1:])) or (extra or main) > 300:
        return None
    if full and full > 10 * (extra or main):          # Visage: 679 h
        full = None
    if main and extra and main < .35 * extra:         # Astro Bot: 2 h, a real speedrun and not the main story
        main = None
    return {k: v for k, v in (("main", main), ("extra", extra), ("complete", full)) if v} | {"players": t["count"]}


def igdb_lookup(games: list[dict], names: dict[str, str]) -> dict:
    """IGDB's times for these games ({name: {main, extra, complete, players, url}}). New games at once, the rest again every week."""
    cache = json.loads(IGDB_CACHE.read_text()) if IGDB_CACHE.exists() else {}
    today = datetime.now(timezone.utc).date()
    due = [g for g in games if (today - datetime.fromisoformat((cache.get(g["name"]) or {}).get("checked", "2000-01-01")).date()).days >= 7]
    ident, secret = (os.environ.get(k, "").strip() for k in ("IGDB_CLIENT_ID", "IGDB_CLIENT_SECRET"))
    if due and ident and secret:
        try:
            s = igdb_session(ident, secret)
            hits = {g["name"]: igdb_match(s, g, names.get(g["name"], g["name"])) for g in due[:100]}
            ids = sorted({h["id"] for h in hits.values() if h})
            rows = igdb_ask(s, "game_time_to_beats", f"fields *; where game_id = ({','.join(map(str, ids))}); limit 500;") if ids else []
            times = {t["game_id"]: igdb_times(t) for t in rows}
            for name, h in hits.items():
                found = times.get(h["id"]) if h else None
                cache[name] = {"checked": today.isoformat()} | ({"slug": h["slug"]} if h else {}) | (found or {})
            IGDB_CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True, ensure_ascii=False))
            print(f"IGDB: {len(hits)} looked up, {sum(1 for h in hits.values() if h)} matched, {sum(1 for h in hits.values() if h and times.get(h['id']))} with a usable time")
        except Exception as e:       # never block a refresh: the saved times stay
            print(f"::warning::IGDB times skipped: {short_error(e)}")
    return {n: {k: v for k, v in c.items() if k in ("main", "extra", "complete", "players")} | {"url": f"https://www.igdb.com/games/{c['slug']}"}
            for n, c in cache.items() if c.get("players")}


def enrich_hltb(games: list[dict]) -> None:
    """Time to beat, from the first that has it: the HowLongToBeat times we already have (no new lookups: since December 2026 the site
    refuses them, and its robots.txt forbids automated use), IGDB (its official API), then play_estimates.json (looked up on several
    sites). Games without any show the trophy guides' time instead (difficulty.json)."""
    cache = json.loads(HLTB_CACHE.read_text()) if HLTB_CACHE.exists() else {}
    overrides = {loose(k): v for k, v in ((json.loads(OVERRIDES.read_text()) if OVERRIDES.exists() else {}).get("hltb", {})).items()}
    f = ROOT / "play_estimates.json"
    estimates = json.loads(f.read_text()) if f.exists() else {}
    hidden = lambda g: loose(g["name"]) in overrides and not overrides[loose(g["name"])]      # you said "none": the time was wrong
    for g in games:
        info = {} if hidden(g) else next((cache[k] for k in (g["name"], *g.get("aliases", [])) if any((cache.get(k) or {}).get(t) for t in ("main", "extra", "complete"))), {})   # a page without any time says nothing (and was often another game)
        g["hltb"] = {k: info[k] for k in ("main", "extra", "complete", "url") if info.get(k)} or None
    # an estimate with a note is about something special (a bundle, one series among several with that name): it stays
    need = [g for g in games if not g["hltb"] and not hidden(g) and not (estimates.get(g["name"]) or {}).get("note")
            and (g.get("trophies_total") or g["status"] == "unplayed")]           # apps have no trophies
    igdb = igdb_lookup(need, {g["name"]: overrides[loose(g["name"])] for g in need if overrides.get(loose(g["name"]))})
    for g in need:
        g["hltb"] = igdb.get(g["name"])
    for g in games:
        est = None if hidden(g) or g["hltb"] else estimates.get(g["name"])
        if est:         # main story only, always shown as an estimate
            g["hltb"] = {"main": est["hours"], "est": est["range"], "src": est["sources"], **({"note": est["note"]} if est.get("note") else {})}
    count = lambda k: sum(1 for g in games if (g["hltb"] or {}).get(k))
    print(f"Time to beat: {sum(1 for g in games if g['hltb'])} of {len(games)} games ({count('players')} from IGDB, {count('est')} estimates)")


IGNORED_TAGS = {  # technical or too generic to describe taste
    "singleplayer", "multiplayer", "steam-achievements", "full-controller-support", "steam-cloud", "steam-trading-cards",
    "controller", "achievements", "partial-controller-support", "cloud-saves", "online-co-op", "co-op", "online-multiplayer",
    "great-soundtrack", "3d", "2d", "first-person", "third-person", "steam-leaderboards", "in-app-purchases", "console",
    "playstation-trophies", "ps4-pro", "hdr-available", "dualsense", "ray-tracing", "exclusive", "true-exclusive",
    "steam-workshop", "includes-level-editor", "stats", "remote-play-together", "split-screen", "pvp", "pve",
    "local-co-op", "local-multiplayer", "cross-platform-multiplayer", "online-pvp", "mmo", "free-to-play", "early-access",
    "tutorial", "voice-acting", "game-of-the-year", "remake", "remaster", "classic", "steam-turn-notifications",
}
TAGS_CACHE = ROOT / "rawg_tags.json"      # RAWG tags per game slug: [[slug, name], ...]


def enrich_tags(games: list[dict], key: str | None) -> None:
    """RAWG tags (story rich, open world, souls-like...) for every game, fetched once per game."""
    cache = json.loads(TAGS_CACHE.read_text()) if TAGS_CACHE.exists() else {}
    fetched, failures = 0, 0
    for g in games:
        slug = g.get("rawg_slug")
        if slug and slug not in cache and key and failures < 5:
            try:
                for attempt in range(4):   # RAWG sometimes asks to slow down: wait and retry
                    r = requests.get(f"https://api.rawg.io/api/games/{slug}", params={"key": key}, timeout=20)
                    if r.status_code != 429:
                        break
                    time.sleep(10 * (attempt + 1))
                r.raise_for_status()
                cache[slug] = [[t["slug"], t["name"]] for t in r.json().get("tags", []) if t.get("language") == "eng"]
                fetched += 1; failures = 0
                time.sleep(0.25)
            except Exception as e:
                failures += 1
                print(f"  tags skipped for {g['name']!r}: {e}")
        g["tags"] = [[s_, n] for s_, n in cache.get(slug or "", []) if s_ not in IGNORED_TAGS][:12]
    TAGS_CACHE.write_text(json.dumps(cache, sort_keys=True, indent=1))
    print(f"::notice::RAWG tags: {fetched} new, {sum(1 for g in games if g['tags'])} games with tags")


# ---------------------------------------------------------------- Wikidata (Metacritic gap filler)

WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
# Every Metacritic score (P444 "review score", qualified by P447 "review score by" = Metacritic Q150248),
# with the platform it's for (P400) and the game's RAWG ID (P9968) for exact matching.
WIKIDATA_QUERY = """
SELECT ?game ?score ?platform ?rawg WHERE {
  ?game p:P444 ?st .
  ?st ps:P444 ?score ; pq:P447 wd:Q150248 .
  OPTIONAL { ?st pq:P400 ?platform }
  ?game wdt:P9968 ?rawg .
}"""
PLATFORM_PREF = {"Q63184502": 0, "Q5014725": 1}  # PlayStation 5, PlayStation 4; anything else after


WIKIDATA_DAYS = 7     # Wikidata scores, series and studios change rarely: ask once a week, not on every refresh
WIKIDATA_SCORES = ROOT / "wikidata_scores.json"


def fresh(path: Path, key: str = "checked", days: int = WIKIDATA_DAYS) -> dict | None:
    """The cached answer in `path` if it was fetched less than `days` ago."""
    try:
        c = json.loads(path.read_text())
        age = datetime.now(timezone.utc) - datetime.fromisoformat(c[key])
        return c if age < timedelta(days=days) else None
    except Exception:
        return None


def fetch_wikidata_scores() -> dict:
    """Return {rawg_slug: score} for games with a Metacritic critic score and a RAWG ID (exact matches only)."""
    hit = fresh(WIKIDATA_SCORES)
    if hit:
        return hit["scores"]
    r = requests.get(WIKIDATA_SPARQL, params={"query": WIKIDATA_QUERY, "format": "json"}, timeout=90,
                     headers={"User-Agent": "GameShelf/1.0 (personal PSN dashboard; github.com)",
                              "Accept": "application/sparql-results+json"})
    r.raise_for_status()
    best: dict[str, tuple[int, int, str | None, str | None]] = {}  # game -> (rank, score, rawg, label)
    for b in r.json()["results"]["bindings"]:
        m = re.match(r"^\s*(\d{1,3})\s*/\s*100\s*$", b["score"]["value"])  # critic Metascore; skips x/10 user scores
        if not m:
            continue
        game = b["game"]["value"]
        plat = b.get("platform", {}).get("value", "").rsplit("/", 1)[-1]
        rank = PLATFORM_PREF.get(plat, 2)
        cand = (rank, int(m.group(1)), b["rawg"]["value"].lower())
        if game not in best or rank < best[game][0]:
            best[game] = cand
    print(f"Wikidata: {len(best)} games with a Metacritic score and a RAWG ID")
    scores = {rawg: score for _, score, rawg in best.values()}
    WIKIDATA_SCORES.write_text(json.dumps({"checked": datetime.now(timezone.utc).isoformat(timespec="seconds"), "scores": scores}, sort_keys=True, indent=1))
    return scores


def fill_metacritic(games: list[dict], previous_games: list[dict]) -> None:
    """Fill games RAWG has no score for: your manual scores first, then Wikidata."""
    overrides = (json.loads(OVERRIDES.read_text()) if OVERRIDES.exists() else {}).get("metacritic", {})
    for g in games:
        g["metacritic_source"] = "rawg" if g.get("metacritic") else None
        if g["name"] in overrides and overrides[g["name"]] is not None:
            g["metacritic"], g["metacritic_source"] = int(overrides[g["name"]]), "manual"

    missing = [g for g in games if not g.get("metacritic")]
    if not missing:
        return

    # 1. Wikidata, exact match on RAWG ID
    try:
        by_rawg = fetch_wikidata_scores()
    except Exception as e:
        print(f"Wikidata skipped ({e}); keeping previous scores")
        by_rawg = None
        old = {p["name"]: p["metacritic"] for p in previous_games if p.get("metacritic_source") == "wikidata"}
        for g in missing:
            if g["name"] in old:
                g["metacritic"], g["metacritic_source"] = old[g["name"]], "wikidata"
    for g in missing:
        if by_rawg and by_rawg.get((g.get("rawg_slug") or "").lower()):
            g["metacritic"], g["metacritic_source"] = by_rawg[g["rawg_slug"].lower()], "wikidata"

    # 2. Wikipedia's review box for what's still missing (cached, so it survives Wikipedia being down)
    enrich_wikipedia([g for g in missing if not g.get("metacritic")])
    print(f"::notice::Metacritic: {sum(1 for g in missing if g.get('metacritic'))} of {len(missing)} gaps filled "
          f"({sum(1 for g in missing if g.get('metacritic_source') == 'wikidata')} Wikidata, "
          f"{sum(1 for g in missing if g.get('metacritic_source') == 'wikipedia')} Wikipedia)")


# ---------------------------------------------------------------- Wikipedia (Metacritic from the review box)

WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKI_CACHE = ROOT / "wikipedia_cache.json"
WIKI_VERSION = 4       # bump to redo every lookup after improving matching
WIKI_RETRY_DAYS = 30  # retry games without a score after this long (new releases get reviewed)
WIKI_HEADERS = {"User-Agent": "GameShelf/1.0 (personal PSN dashboard; github.com)"}
PLATFORM_ORDER = ["PS5", "PS4"]
REFS = re.compile(r"<ref[^>]*/>|<ref.*?</ref>|\{\{\s*(cite|efn|sfn|refn|citation|dead link)[^{}]*\}\}|'{2,3}", re.S | re.I)
TEMPLATE_OPEN = re.compile(r"\{\{\s*[^{}|]*\|")  # {{nowrap| ... }} -> keep the inside


def parse_metacritic(wikitext: str) -> int | str | None:
    """Pick the Metacritic score from a game article's {{Video game reviews}} box: PS5, then PS4, then any.

    Returns "wikidata" when the box says to take the score from Wikidata.
    """
    if not re.search(r"\{\{\s*Video game (multiple console )?reviews", wikitext, re.I):
        return None
    # Per-platform fields: | MC_PS5 = 76/100
    per_plat = {p.upper(): int(v) for p, v in re.findall(r"\|\s*MC_(\w+)\s*=\s*[^\n|]*?\b(\d{1,3})\s*/\s*100", wikitext)}
    for plat in PLATFORM_ORDER:
        if plat in per_plat:
            return per_plat[plat]
    m = re.search(r"\|\s*MC\s*=(.*?)(?=\n\s*\||\n\s*\}\})", wikitext, re.S)
    if not m:
        return next(iter(per_plat.values()), None)
    if m.group(1).strip().lower() == "wikidata":
        return "wikidata"
    value = TEMPLATE_OPEN.sub(" ", REFS.sub(" ", m.group(1))).replace("}}", " ")
    # "PS5: 89/100" or "(PS5) 89/100" or just "89/100"
    scores = re.findall(r"(?:\(?\b([A-Za-z0-9]+)\)?\s*:?\s+)?\b(\d{1,3})\s*/\s*100\b", value)
    if not scores:
        return None
    by_plat = {p.upper(): int(v) for p, v in scores if p}
    for plat in PLATFORM_ORDER:
        if plat in by_plat:
            return by_plat[plat]
    return int(scores[0][1])


def wikidata_item_score(item: str) -> int | None:
    """Metacritic critic score stored on one Wikidata item (PS5, then PS4, then any)."""
    r = requests.get("https://www.wikidata.org/w/api.php", headers=WIKI_HEADERS, timeout=20,
                     params={"action": "wbgetentities", "ids": item, "props": "claims", "format": "json"})
    r.raise_for_status()
    best = None
    for c in r.json().get("entities", {}).get(item, {}).get("claims", {}).get("P444", []):
        q = c.get("qualifiers", {})
        by = [x.get("datavalue", {}).get("value", {}).get("id") for x in q.get("P447", [])]
        m = re.match(r"^\s*(\d{1,3})\s*/\s*100\s*$", c.get("mainsnak", {}).get("datavalue", {}).get("value", "") or "")
        if "Q150248" not in by or not m:
            continue
        plats = [x.get("datavalue", {}).get("value", {}).get("id") for x in q.get("P400", [])]
        rank = min((PLATFORM_PREF.get(p, 2) for p in plats), default=2)
        if best is None or rank < best[0]:
            best = (rank, int(m.group(1)))
    return best[1] if best else None


def clean_title(title: str) -> str:
    return norm(re.sub(r"\s*\((\d{4} )?video game\)$", "", title))


def wiki_get(params: dict) -> dict:
    """Call the Wikipedia API, waiting and retrying when it asks us to slow down."""
    for attempt in range(4):
        r = requests.get(WIKI_API, headers=WIKI_HEADERS, timeout=20, params={**params, "format": "json", "maxlag": 5})
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        throttled = r.status_code in (429, 503) or data.get("error", {}).get("code") in ("maxlag", "ratelimited")
        if not throttled:
            r.raise_for_status()
            if "error" in data:
                raise RuntimeError(data["error"].get("info", "Wikipedia API error"))
            return data
        time.sleep(int(r.headers.get("Retry-After", 0) or 0) or 5 * (attempt + 1))
    raise RuntimeError("Wikipedia kept asking to slow down")


def wikipedia_lookup(name: str, year: str | None = None) -> dict:
    """Find the game's Wikipedia article and read its Metacritic score."""
    query = search_name(name)
    data = wiki_get({"action": "query", "list": "search", "srsearch": f"{query} video game", "srlimit": 6})
    target = norm(query)
    titles = [h["title"] for h in data.get("query", {}).get("search", [])]
    other_year = lambda t: (m := re.search(r"\((\d{4}) video game\)$", t)) and year and abs(int(m.group(1)) - int(year)) > 1
    titles = [t for t in titles if not other_year(t)]         # "Saints Row (2022 video game)" isn't the 2006 one
    exact = [t for t in titles if clean_title(t) == target]
    # Remakes share a name with the original: prefer the article for the release year, e.g. "(2024 video game)".
    title = next((t for t in exact if year and f"({year} video game)" in t), None) or next(iter(exact), None)
    if not title:
        # same numbers: "Hello Neighbor" isn't the article about Hello Neighbor 2
        close = [(difflib.SequenceMatcher(None, clean_title(t), target).ratio(), t) for t in titles if title_match(clean_title(t), query)
                 or re.findall(r"\d+", clean_title(t)) == re.findall(r"\d+", target)]
        best = max(close, default=(0, None))
        title = best[1] if best[0] >= 0.85 else None
    if not title:
        return {}
    data = wiki_get({"action": "parse", "page": title, "prop": "wikitext|properties", "redirects": 1, "formatversion": 2})
    score = parse_metacritic(data.get("parse", {}).get("wikitext", ""))
    if score == "wikidata":  # the article pulls its score from its own Wikidata entry
        item = (data.get("parse", {}).get("properties") or {}).get("wikibase_item")
        score = wikidata_item_score(item) if item else None
    return {"title": title, "score": score} if score else {"title": title}


def enrich_wikipedia(games: list[dict]) -> None:
    cache = json.loads(WIKI_CACHE.read_text()) if WIKI_CACHE.exists() else {}
    today = datetime.now(timezone.utc).date()
    looked_up, failures, errors = 0, 0, []
    for g in games:
        info = cache.get(g["name"])
        stale = info is not None and not info.get("score") and (info.get("v", 1) < WIKI_VERSION or
            (today - datetime.fromisoformat(info.get("checked", "2000-01-01")).date()).days > WIKI_RETRY_DAYS)
        year = (g.get("released") or "")[:4] or None
        if info and info.get("score") and g.get("released"):
            seen = datetime.fromisoformat(info.get("checked", "2000-01-01")).date()
            # a score read in a game's first months still moves; and a corrected match can be another year's game
            early = (seen - datetime.fromisoformat(g["released"]).date()).days < 180 and (today - seen).days > WIKI_RETRY_DAYS
            stale = early or bool(info.get("year") and info["year"] != year)
        if (info is None or stale) and failures < 8:
            try:
                new = {**wikipedia_lookup(g["name"], year), "checked": today.isoformat(), "v": WIKI_VERSION, "year": year}
                if info and info.get("score") and not new.get("score") and info.get("year", year) == year:
                    new = {**info, "checked": today.isoformat()}       # the article is being edited: keep the score we had
                info = cache[g["name"]] = new
                looked_up += 1
                failures = 0
            except Exception as e:
                failures += 1
                errors.append(f"{g['name']}: {type(e).__name__}: {str(e)[:120]}")
                time.sleep(5 * failures)
            time.sleep(1)
        if info and info.get("score"):
            g["metacritic"], g["metacritic_source"] = info["score"], "wikipedia"
    WIKI_CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True, ensure_ascii=False))
    print(f"::notice::Wikipedia: {looked_up} lookups, {len(errors)} errors" + (f" (first: {errors[0]})" if errors else "")
          + (" - stopped early, the rest continue next refresh" if failures >= 8 else ""))




# ---------------------------------------------------------------- DLC group names

GROUP_CACHE = ROOT / "trophy_groups.json"   # {list id: {"v": trophy set version, "names": {group id: name}}}
GROUP_BUDGET_S = 10 * 60


def fetch_group_names(me, trophies: list[dict]) -> None:
    """Names of the base game and DLC packs for lists that have DLC (1 request each, cached)."""
    from psnawp_api.models.trophies import PlatformType
    cache = json.loads(GROUP_CACHE.read_text()) if GROUP_CACHE.exists() else {}
    started, fetched = time.time(), 0
    for t in trophies:
        entry = cache.get(t["np_id"])
        if t.get("has_groups") and (not entry or entry.get("v") != t.get("set_version")) and time.time() - started < GROUP_BUDGET_S:
            try:
                plats = [p for p in t["platforms"] if p != "UNKNOWN"]
                plat = PlatformType("PS5" if "PS5" in plats else (plats[0] if plats else "PS4"))
                summary = me.trophy_groups_summary(t["np_id"], plat)
                entry = cache[t["np_id"]] = {"v": t.get("set_version"),
                                             "names": {g.trophy_group_id: g.trophy_group_name for g in summary.trophy_groups}}
                fetched += 1
            except Exception as e:
                print(f"  DLC names skipped for {t['name']!r}: {e}")
        t["group_names"] = (entry or {}).get("names", {})
    GROUP_CACHE.write_text(json.dumps(cache, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
    print(f"  DLC names: {fetched} lists fetched")


# ---------------------------------------------------------------- Wikidata: franchise, developer, publisher

ABOUT_CACHE = ROOT / "wikidata_about.json"


def fetch_about(slugs: list[str]) -> dict:
    """{rawg slug: {"series": [...], "developers": [...], "publishers": [...]}} in one query; cached if Wikidata is down."""
    cache = json.loads(ABOUT_CACHE.read_text()) if ABOUT_CACHE.exists() else {}
    if not slugs:
        return cache
    key = hashlib.sha1(" ".join(sorted(set(slugs))).encode()).hexdigest()[:12]    # asked again when your library changes
    meta = fresh(ABOUT_CACHE.with_suffix(".checked.json"))
    if meta and meta.get("slugs") == key:
        return cache
    values = " ".join(json.dumps(s) for s in sorted(set(slugs)))
    query = f"""SELECT ?rawg ?seriesLabel ?devLabel ?pubLabel WHERE {{
      VALUES ?rawg {{ {values} }} ?g wdt:P9968 ?rawg .
      OPTIONAL {{ ?g wdt:P179 ?series }} OPTIONAL {{ ?g wdt:P178 ?dev }} OPTIONAL {{ ?g wdt:P123 ?pub }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en,mul" }} }}"""
    try:
        r = requests.post(WIKIDATA_SPARQL, data={"query": query, "format": "json"}, timeout=90,
                          headers={"User-Agent": "GameShelf/1.0 (https://github.com/astanos-git/gameshelf)",
                                   "Accept": "application/sparql-results+json"})
        r.raise_for_status()
        about: dict[str, dict[str, list[str]]] = {}
        for b in r.json()["results"]["bindings"]:
            a = about.setdefault(b["rawg"]["value"], {"series": [], "developers": [], "publishers": []})
            for label, field in (("seriesLabel", "series"), ("devLabel", "developers"), ("pubLabel", "publishers")):
                v = b.get(label, {}).get("value")
                if v and not re.fullmatch(r"Q\d+", v) and v not in a[field]:   # skip items without an English label
                    a[field].append(v)
        ABOUT_CACHE.write_text(json.dumps(about, sort_keys=True, ensure_ascii=False, indent=1))
        ABOUT_CACHE.with_suffix(".checked.json").write_text(json.dumps({"checked": datetime.now(timezone.utc).isoformat(timespec="seconds"), "slugs": key}))
        print(f"::notice::Wikidata: {sum(1 for a in about.values() if a['series'])} games with a series, "
              f"{sum(1 for a in about.values() if a['developers'])} with a developer")
        return about
    except Exception as e:
        print(f"::warning::Wikidata series/studios skipped ({e}); keeping the last ones")
        return cache


def add_about(games: list[dict]) -> None:
    about = fetch_about([g["rawg_slug"] for g in games if g.get("rawg_slug")])
    for g in games:
        a = about.get(g.get("rawg_slug") or "", {})
        g["series"], g["developers"], g["publishers"] = a.get("series", []), a.get("developers", []), a.get("publishers", [])


# ---------------------------------------------------------------- insights (from the saved trophy lists)

LOCAL_TZ = "Europe/Zurich"
COUNT_MILESTONES = [1, 100, 250, 500, 1000, 1500, 2000, 2500, 3000, 3500, 4000, 5000, 6000, 7500, 10000]


def load_trophy_file(list_id: str) -> list[dict]:
    path = TROPHY_DIR / f"{list_id}.json"
    return json.loads(path.read_text())["trophies"] if path.exists() else []


def hunter_points(rate: float) -> float:
    """0 for a trophy everyone has, 50 at 10% of players, 100 at 1% or rarer."""
    return max(0.0, min(100.0, 50 * math.log10(100 / max(rate, 0.01))))


def dlc_progress(g: dict) -> list[dict]:
    """Earned / total per DLC pack (every group except the base game), across the game's trophy lists."""
    out = []
    for lst in g.get("trophy_lists") or []:
        counts: dict[str, list[int]] = {}
        for t in load_trophy_file(lst["id"]):
            c = counts.setdefault(t.get("g") or "default", [0, 0])
            c[0] += 1 if t.get("e") else 0
            c[1] += 1
        for gid, (e, n) in sorted(counts.items()):
            if gid != "default":
                out.append({"list": lst["id"], "id": gid, "name": (lst.get("groups") or {}).get(gid) or f"DLC {gid}",
                            "platforms": lst["platforms"], "earned": e, "total": n})
    return out


def progress_pct(t: dict) -> int | None:
    """A trophy's own counter ("12/60", PS5 only) as a percentage."""
    try:
        done, target = (int(v) for v in (t.get("p") or "").split("/"))
        return min(99, round(done / target * 100)) if target > 0 else None
    except ValueError:
        return None


def build_insights(games: list[dict]) -> dict:
    """Activity by day / weekday / hour (Swiss time), milestones, and per-game trophy facts.

    Adds to each game: first_trophy_at, platinum_at, missing_n, easy (its most common missing trophies),
    doing (missing trophies with a counter you have started, e.g. 41/50) and, for games with DLC trophies,
    base (earned / total base-game trophies, the ones the platinum needs).
    While the platinum is still to get, missing_n / easy / rare_missing count only what the platinum needs
    (base-game trophies, not the platinum itself, which pops on its own); after that, everything left.
    """
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(LOCAL_TZ)
    earned = []                   # (local datetime, trophy, game)
    for g in games:
        first = plat = None
        best_missing, missing_n, doing, base = [], 0, [], None
        for i, lst in enumerate(g.get("trophy_lists") or []):
            rows = load_trophy_file(lst["id"])
            for t in rows:
                if t.get("e") and t.get("at"):
                    when = datetime.fromisoformat(t["at"]).astimezone(tz)
                    earned.append((when, t, g))
                    first = min(first, t["at"]) if first else t["at"]
                    if t.get("t") == "platinum":
                        plat = min(plat, t["at"]) if plat else t["at"]
            if i == 0:  # the most advanced list decides what's left to do
                plat_row = next((t for t in rows if t.get("t") == "platinum"), None)
                core = [t for t in rows if (t.get("g") or "default") == "default" and t.get("t") != "platinum"]
                if len(core) < len(rows) - (1 if plat_row else 0) and core:     # the list has DLC trophies
                    n = sum(1 for t in core if t.get("e"))
                    base = {"earned": n, "total": len(core), "pct": 100 if plat_row and plat_row.get("e") else min(99 if n < len(core) else 100, round(n / len(core) * 100))}
                goal = core if plat_row and not plat_row.get("e") else rows
                missing = [t for t in goal if not t.get("e")]
                missing_n = len(missing)
                g["plat_rate"] = plat_row.get("r") if plat_row else None
                g["rare_missing"] = sum(1 for t in missing if t.get("r") is not None and t["r"] < 10)
                best_missing = sorted(missing, key=lambda t: -(t.get("r") or 0))[:3]
                doing = sorted(((progress_pct(t), t) for t in rows if not t.get("e") and (progress_pct(t) or 0) > 0), key=lambda e: -e[0])[:3]
        g["first_trophy_at"], g["platinum_at"] = first, plat
        g["dlc"] = dlc_progress(g)
        g["missing_n"] = missing_n
        g["base"] = base
        g["easy"] = [{k: t.get(k) for k in ("n", "t", "r", "h", "p")} for t in best_missing]
        g["doing"] = [{**{k: t.get(k) for k in ("n", "t", "r", "h", "p")}, "d": None if t.get("h") else t.get("d"), "pct": pct} for pct, t in doing]   # trophies you've started, most advanced first

    earned.sort(key=lambda x: x[0])
    days: dict[str, int] = {}
    wh: dict[str, list[int]] = {}   # year -> 7x24 counts (Monday first), plus "all"
    for when, _, _ in earned:
        days[when.strftime("%Y-%m-%d")] = days.get(when.strftime("%Y-%m-%d"), 0) + 1
        for key in (str(when.year), "all"):
            wh.setdefault(key, [0] * 168)[when.weekday() * 24 + when.hour] += 1

    rarity: dict[str, dict] = {}   # year -> {"buckets": [ultra, very rare, rare, common], "score": hunter score}
    for when, t, _ in earned:
        if t.get("r") is None:
            continue
        for key in (str(when.year), "all"):
            e = rarity.setdefault(key, {"buckets": [0, 0, 0, 0], "sum": 0.0, "n": 0})
            e["buckets"][0 if t["r"] < 5 else 1 if t["r"] < 15 else 2 if t["r"] < 50 else 3] += 1
            e["sum"] += hunter_points(t["r"]); e["n"] += 1
    for e in rarity.values():
        e["score"] = round(e.pop("sum") / e.pop("n"))

    milestones = []
    for n, (when, t, g) in enumerate(earned, start=1):
        base = {"at": t["at"], "game": g["name"], "trophy": t.get("n"), "t": t.get("t"), "r": t.get("r"), "i": t.get("i")}
        if n in COUNT_MILESTONES:
            milestones.append({"kind": "first" if n == 1 else "count", "n": n, **base})
        if t.get("t") == "platinum":
            milestones.append({"kind": "platinum", **base})
    print(f"::notice::Insights: {len(earned)} dated trophies, {len(days)} active days, "
          f"{sum(1 for m in milestones if m['kind'] == 'platinum')} platinums")
    return {"tz": LOCAL_TZ, "days": days, "weekday_hour": wh, "milestones": milestones, "rarity": rarity}


# ---------------------------------------------------------------- main

TOKEN_DAYS = 60  # NPSSO tokens last roughly two months


def token_fingerprint(npsso: str) -> str:
    """Short one-way hash, so we can tell when the token changes without publishing it."""
    return hashlib.sha256(npsso.encode()).hexdigest()[:12]


def short_error(e: Exception) -> str:
    """One readable line: PlayStation's edge servers answer with an HTML error page."""
    msg = str(e)
    if "<HTML" in msg.upper():
        ref = re.search(r"Reference&#32;&#35;([^<\s]+)", msg)
        return "PlayStation's servers refused the request (temporary)" + (f", reference {html.unescape(ref.group(1))}" if ref else "")
    return re.sub(r"\s+", " ", msg)[:300]


def is_login_error(e: Exception) -> bool:
    name, msg = type(e).__name__, str(e).lower()
    return any(k in name for k in ("Authentication", "InvalidToken", "Unauthorized")) or "npsso" in msg


def prune_queue(before: list[dict], games: list[dict]) -> None:
    """Up next: a game you've just started (unplayed at the last refresh, not any more) leaves the list.
    Games already in progress when you added them stay."""
    q_file = ROOT / "docs" / "queue.json"
    queue = json.loads(q_file.read_text()) if q_file.exists() else []
    was_unplayed = {n for g in before if g.get("status") == "unplayed" for n in [g["name"], *g.get("aliases", [])]}
    started = {n: g["name"] for g in games if g.get("status") != "unplayed" for n in [g["name"], *g.get("aliases", [])]}
    gone = [q for q in queue if q in started and q in was_unplayed]
    if gone:
        q_file.write_text(json.dumps([q for q in queue if q not in gone], indent=1, ensure_ascii=False) + "\n")
        print(f"::notice::Started, so removed from Up next: {', '.join(gone)}")


def report_new(before: list[dict], games: list[dict]) -> None:
    """One line per new game in the run's log: what was found, what's missing, and whether the match needs you."""
    known = {n for g in before for n in (g["name"], *g.get("aliases", []))}
    for g in games if before else []:
        if g["name"] in known or any(a in known for a in g.get("aliases", [])):
            continue
        parts = {"game match": g["rawg_slug"], "genres": g["genres"], "release date": g["released"], "Metacritic": g["metacritic"],
                 "studio": g["developers"], "time to beat": g["hltb"]}
        print(f"::notice::New game: {g['name']} -> {g['rawg_slug'] or 'no match'} ({(g['released'] or '?')[:4]}) · missing: "
              + (", ".join(k for k, v in parts.items() if not v) or "nothing") + (" · match uncertain, asked on the dashboard" if g.get("ask") else ""))


def main() -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    previous = json.loads(OUT.read_text()) if OUT.exists() else {}
    npsso = os.environ.get("PSN_NPSSO", "").strip()

    raw, err = None, None
    for attempt in range(3):          # PlayStation's servers sometimes refuse a request for a minute: wait and try again
        try:
            if not npsso:
                raise LookupError("PSN_NPSSO secret is not set")
            raw = fetch_psn(npsso)
            break
        except Exception as e:
            err = e
            if is_login_error(e) or isinstance(e, LookupError) or attempt == 2:
                break
            print(f"  PSN error ({short_error(e)}), trying again in {45 * (attempt + 1)} s", flush=True)
            time.sleep(45 * (attempt + 1))
    if raw is None:
        e = err
        # Keep the last good data. A login problem is shown at once; a server hiccup only once the data is a day old,
        # so a scheduled refresh that fails now and then doesn't put a warning on the dashboard.
        login = is_login_error(e) or isinstance(e, LookupError)
        stale = (datetime.fromisoformat(now) - datetime.fromisoformat(previous.get("generated_at") or "2000-01-01T00:00:00+00:00")) > timedelta(hours=24)
        previous.setdefault("games", [])
        L = {k: v for k, v in previous.get("login", {}).items() if k not in ("error", "message", "failed_at")}
        if login or stale:
            L |= {"error": "login_expired" if login else "fetch_failed", "message": short_error(e), "failed_at": now}
        previous["login"] = L
        OUT.parent.mkdir(exist_ok=True)
        OUT.write_text(json.dumps(previous, indent=1, ensure_ascii=False))
        print(f"::{'error' if login or stale else 'warning'}::{'PSN login failed: renew your NPSSO token (see README).' if login else 'PSN fetch failed'} {short_error(e)}")
        return  # exit 0 so the status above gets published to the dashboard

    games = build_games(raw)
    enrich(games, os.environ.get("RAWG_API_KEY", "").strip() or None); lap("RAWG")
    fill_metacritic(games, previous.get("games", [])); lap("Metacritic gaps")
    add_about(games); lap("series and studios")
    enrich_tags(games, os.environ.get("RAWG_API_KEY", "").strip() or None); lap("RAWG tags")
    enrich_hltb(games); lap("time to beat")
    games.sort(key=lambda g: g["last_activity"] or g["acquired"] or "", reverse=True)
    try:
        insights = build_insights(games)
    except Exception as e:  # extras only: never block a refresh
        print(f"::warning::Insights skipped: {e}")
        insights = previous.get("insights", {})

    # Track when this token was first used to estimate when it expires.
    fp = token_fingerprint(npsso)
    old = previous.get("login", {})
    since = old.get("since") if old.get("fingerprint") == fp else now
    expires = (datetime.fromisoformat(since) + timedelta(days=TOKEN_DAYS)).isoformat(timespec="seconds")

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({
        "generated_at": now,
        "login": {"fingerprint": fp, "since": since, "expires_estimate": expires},
        "profile": raw["profile"],
        "games": games,
        "insights": insights,
    }, indent=1, ensure_ascii=False))
    print(f"Wrote {len(games)} games to {OUT.name}; token in use since {since[:10]}"); lap("done")
    report_new(previous.get("games", []), games)
    try:
        prune_queue(previous.get("games", []), games)
    except Exception as e:  # never block a refresh
        print(f"::warning::Up next clean-up skipped: {e}")


if __name__ == "__main__":
    main()
