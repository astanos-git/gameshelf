import os,requests,time
K=os.environ["RAWG_API_KEY"]
def show(x): return f"{x.get('slug')} ~ {x.get('name')} ~ {x.get('released')} ~ MC {x.get('metacritic')} ~ {'/'.join(p['platform']['name'].replace('PlayStation ','PS') for p in x.get('platforms') or [] if 'PlayStation' in p['platform']['name'])} ~ {','.join(g['name'] for g in x.get('genres') or [])}"
for s in """bright-lights-of-svetlov the-case-of-the-golden-idol grime i-have-no-mouth-and-i-must-scream-2 core-keeper need-for-speed-unbound pepper-grinder wrc ark-survival-ascended hot-wheels-unleashed-2-turbocharged skul-the-hero-slayer fifa-23-2 weird-west saints-row-2022 moss before-your-eyes lego-builders-journey song-in-the-smoke the-last-of-us the-last-of-us-remastered bioshock-infinite horizon-zero-dawn death-stranding doom battlefield-1 star-wars-battlefront dead-space-2 assassins-creed-ii assassins-creed-iii-2 hitman-2 life-is-strange-episode-1-2 batman-the-telltale-series batman-arkham-vr batman-arkham-knight lisa until-dawn""".split():
    try: print("SLUG",s,"=>",show(requests.get(f"https://api.rawg.io/api/games/{s}",params={"key":K},timeout=20).json()))
    except Exception as e: print("SLUG",s,"ERR",type(e).__name__)
    time.sleep(.2)
for q in ["WILL Follow The Light","LISA Definitive Edition","LISA The Painful Definitive Edition","Bright Lights of Svetlov","Rivage","Silver Pines","Well Dweller","Tenebris Somnia","Monster Train 2","Earth Defense Force World Brothers 2","F1 25","Big Walk","despelote","Rad TV","Dreams","Knowledge is Power","Ratchet & Clank","Until Dawn","Batman","Powers","Song in the Smoke Rekindled","BioShock Infinite Complete Edition","I Have No Mouth and I Must Scream","Moss Book II","YouTube","Resident Evil Re Verse","Fortnite"]:
    print("SEARCH",q)
    for prec in ("true","false"):
        try:
            for x in requests.get("https://api.rawg.io/api/games",params={"key":K,"search":q,"search_precise":prec,"page_size":8,**({"parent_platforms":2} if prec=="true" else {})},timeout=20).json().get("results",[]): print("  ",prec[0],show(x))
        except Exception as e: print("   ERR",type(e).__name__)
        time.sleep(.2)
