"""Metacritic page of each game that has a score -> docs/metacritic.json {"games": {name: page id}, "slugs": {rawg slug: page id}}.

Page ids come from Wikidata (P12054, "Metacritic game ID"), never guessed. A page is only used when its game's title is ours:
RAWG sometimes hands us another game (Well Dweller -> Animal Well), and its page would be the wrong one.
Games without an id are left out; the dashboard then links to Metacritic's search for the name.
"""
from __future__ import annotations

import difflib
import json
import re
from datetime import datetime, timezone

import requests

from fetch import ROOT, WIKI_HEADERS, WIKIDATA_SPARQL, fresh, norm, search_name

DOCS = ROOT / "docs"
OUT = DOCS / "metacritic.json"
CACHE = ROOT / "wikidata_metacritic.json"
QUERY = """SELECT ?game ?mc ?label ?rawg (YEAR(?d) AS ?year) WHERE {
  ?game wdt:P12054 ?mc ; rdfs:label ?label . FILTER(LANG(?label) IN ("en", "mul"))
  OPTIONAL { ?game wdt:P9968 ?rawg } OPTIONAL { ?game wdt:P577 ?d } }"""
NUM = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ⅲ": "3"}


def key(name: str) -> str:
    """Loose title: no accents-in-the-way, roman numerals as digits, no edition words."""
    s = re.sub(r"\s*\((\d{4} )?video game\)$", "", name)
    s = re.sub(r"^AC (?=[A-Z])", "Assassin's Creed ", search_name(s))
    s = re.sub(r"(?i)^marvel['’]s ", "", s)
    s = re.sub(r"(?i)\bremastered\b.*starring.*$", "remastered", s)
    return "".join(NUM.get(w, w) for w in norm(s).split() if w not in ("the", "and"))


def pages() -> list[dict]:
    """Every game with a Metacritic page: {mc: [ids], keys, rawg: [slugs], years}. Asked once a week, only our own games kept."""
    r = requests.get(WIKIDATA_SPARQL, params={"query": QUERY, "format": "json"}, timeout=120,
                     headers={**WIKI_HEADERS, "Accept": "application/sparql-results+json"})
    r.raise_for_status()
    items: dict[str, dict] = {}
    for b in r.json()["results"]["bindings"]:
        v = lambda k: b.get(k, {}).get("value")
        it = items.setdefault(v("game"), {"mc": set(), "labels": set(), "rawg": set(), "years": set()})
        it["mc"].add(v("mc"))
        it["labels"].add(v("label"))
        if v("rawg"):
            it["rawg"].add(v("rawg").lower())
        if v("year"):
            it["years"].add(int(v("year")))
    return list(items.values())


def ours() -> list[dict]:
    """Games with a score: library, wishlist, picks and coming soon."""
    load = lambda f: json.loads((DOCS / f).read_text()) if (DOCS / f).exists() else {}
    wiki = json.loads((ROOT / "wikipedia_cache.json").read_text()) if (ROOT / "wikipedia_cache.json").exists() else {}
    fixed = json.loads((ROOT / "overrides.json").read_text()) if (ROOT / "overrides.json").exists() else {}
    out = [{"name": g["name"], "slug": g.get("rawg_slug"), "year": (g.get("released") or "")[:4], "platforms": g.get("platforms"), "sure": bool(fixed.get(g["name"])), "wiki": wiki.get(g["name"], {}).get("title")
            if g.get("metacritic_source") == "wikipedia" else None, "lib": True} for g in load("data.json").get("games", []) if g.get("metacritic")]
    up = load("upcoming.json")
    rest = {**{k: v for k, v in load("wishlist.json").items() if isinstance(v, dict)}, **{g["slug"]: g for g in up.get("upcoming", [])},
            **{p["slug"]: p for p in load("recommendations.json").get("picks", [])}, **up.get("details", {})}
    return out + [{"name": g["name"], "slug": s, "year": (g.get("released") or "")[:4]} for s, g in rest.items() if g.get("metacritic") and g.get("name")]


def match(g: dict, by_key: dict, by_rawg: dict) -> str | None:
    want = {key(g["name"])} | ({key(g["wiki"])} if g.get("wiki") else set())
    same = [it for k in want for it in by_key.get(k, [])]
    linked = by_rawg.get((g.get("slug") or "").lower(), [])
    both = [it for it in linked if it in same]
    # RAWG's game under a slightly longer or shorter title ("Dying Light 2" / "Dying Light 2 Stay Human"), same numbers in it
    near = [it for it in linked if any(re.findall(r"\d+", l) == re.findall(r"\d+", k) and
            difflib.SequenceMatcher(None, l, k).ratio() >= .85 for k in want for l in map(key, it["labels"]))]
    wy = re.search(r"\((\d{4}) video game\)", g.get("wiki") or "")
    year = int(wy.group(1)) if wy else int(g["year"]) if g["year"] else None
    if g.get("sure") and linked:       # you (or we) checked this RAWG match by hand: overrides.json
        pool = linked
    elif both and not wy:
        pool = both
    elif len(same) > 1:       # several games share the title (God of War, Dead Space): the year decides, or nothing does
        pool = [it for it in same if year in it["years"]]
        pool = pool if len(pool) == 1 else []
    else:
        pool = same or near
    # "star-wars-battlefront-2004" is never the PS4 game: a page dated years away from ours is another game
    old = lambda i: (m := re.search(r"-((?:19|20)\d\d)$", i)) and int(m.group(1)) < 2010 and g.get("platforms") and "PS3" not in g["platforms"]
    dated = lambda i: old(i) or (m := re.search(r"-((?:19|20)\d\d)$", i)) and year and abs(int(m.group(1)) - year) > 1
    ids = sorted({i for it in pool for i in it["mc"] if not dated(i)})
    if not ids:
        return None
    name = re.sub(r"[^a-z0-9]+", "-", re.sub(r"[™®©'’:.]", "", search_name(g["name"]).lower())).strip("-")
    return max(ids, key=lambda i: (i == name, difflib.SequenceMatcher(None, i, name).ratio(), -len(i)))


def main() -> None:
    games = ours()
    names = sorted({g["name"] for g in games})
    hit = fresh(CACHE)
    if hit and set(names) <= set(hit["asked"]):
        return
    by_key: dict[str, list] = {}
    by_rawg: dict[str, list] = {}
    for it in pages():
        for k in {key(l) for l in it["labels"]}:
            by_key.setdefault(k, []).append(it)
        for s in it["rawg"]:
            by_rawg.setdefault(s, []).append(it)
    found = {"games": {}, "slugs": {}}
    for g in games:
        m = match(g, by_key, by_rawg)
        if m:
            found["games" if g.get("lib") else "slugs"][g["name"] if g.get("lib") else g["slug"]] = m
    OUT.write_text(json.dumps(found, ensure_ascii=False, indent=0, sort_keys=True))
    CACHE.write_text(json.dumps({"checked": datetime.now(timezone.utc).isoformat(timespec="seconds"), "asked": names}, ensure_ascii=False, indent=0))
    print(f"::notice::Metacritic pages: {len(found['games'])} of {sum(1 for g in games if g.get('lib'))} library games, "
          f"{len(found['slugs'])} of {sum(1 for g in games if not g.get('lib'))} others; the rest link to a search")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:          # links are a nicety: never fail a refresh over them
        print(f"Metacritic pages skipped: {type(e).__name__}: {e}")
