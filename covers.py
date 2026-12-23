"""Small copies of the covers on each year's poster (Review) -> docs/covers/*.jpg and docs/covers.json {game: file}.

PlayStation's image server doesn't let a web page export its pictures, so "Share as image" needs copies from our own site.
Only each year's most played games are kept (the poster shows 7); a cover is downloaded once, and again only if it changes.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import requests
from PIL import Image

DOCS = Path(__file__).parent / "docs"
DIR, INDEX = DOCS / "covers", DOCS / "covers.json"
KEEP = 9        # a little more than the poster's 7, in case a cover can't be fetched


def wanted(games: list[dict]) -> dict[str, tuple[str, int]]:
    """{name: (cover address, size)}: the same ranking as the poster in review.html (hours, then trophies)."""
    out: dict[str, tuple[str, int]] = {}
    years = {m[:4] for g in games for m in g.get("months") or {}} | {y for g in games for y in g.get("hours_by_year") or {}}
    for y in years:
        hours = lambda g: (g.get("hours_by_year") or {}).get(y) or 0
        trophies = lambda g: sum(sum(t) for m, t in (g.get("months") or {}).items() if m.startswith(y))
        played = [g for g in games if hours(g) > 0 or trophies(g) > 0]
        rank = sorted((g for g in played if hours(g) > 0), key=hours, reverse=True) + sorted(played, key=trophies, reverse=True)
        top = list({g["name"]: g for g in rank if g.get("image")}.values())[:KEEP]
        for i, g in enumerate(top):
            size = 540 if i < 2 else 270
            out[g["name"]] = (g["image"], max(size, out.get(g["name"], ("", 0))[1]))
    return out


def main() -> None:
    games = json.loads((DOCS / "data.json").read_text())["games"]
    DIR.mkdir(exist_ok=True)
    index, new, failed = {}, 0, 0
    for name, (url, size) in sorted(wanted(games).items()):
        f = DIR / f"{hashlib.sha1(url.encode()).hexdigest()[:12]}-{size}.jpg"
        if not f.exists():
            try:
                r = requests.get(url, params={"w": 720}, timeout=20)
                r.raise_for_status()
                im = Image.open(io.BytesIO(r.content)).convert("RGB")
                side = min(im.size)         # square, cut from the middle, like on the page
                x, yy = (im.width - side) // 2, (im.height - side) // 2
                im.crop((x, yy, x + side, yy + side)).resize((size, size), Image.LANCZOS).save(f, quality=80, optimize=True, progressive=True)
                new += 1
            except Exception as e:
                failed += 1
                print(f"  cover skipped for {name}: {type(e).__name__}")
                continue
        index[name] = f.name
    if failed > len(index):         # image server down: keep what we have
        return
    for f in DIR.glob("*.jpg"):
        if f.name not in index.values():
            f.unlink()
    INDEX.write_text(json.dumps(index, ensure_ascii=False, indent=0, sort_keys=True))
    print(f"Covers: {len(index)} kept, {new} new, {failed} failed")


if __name__ == "__main__":
    main()
