import os,requests
K=os.environ["RAWG_API_KEY"]
def show(x): return f"{x.get('slug')} ~ {x.get('name')} ~ {x.get('released')} ~ MC {x.get('metacritic')} ~ {'/'.join(p['platform']['name'] for p in x.get('platforms') or [])[:60]} ~ {','.join(g['name'] for g in x.get('genres') or [])}"
for s in ["ratchet-clank","ratchet-clank-2","ratchet-clank-2016","ratchet-clank-ps4","lisa-the-joyful","lego-harry-potter-collection","lego-harry-potter-years-5-7","lego-harry-potter","lego-harry-potter-years-1-4","rivage","dreams","knowledge-is-power","will-follow-the-light","silver-pines","well-dweller","monster-train-2","earth-defense-force-world-brothers-2","f1-25","big-walk","despelote","tenebris-somnia-demo"]:
    try: print("SLUG",s,"=>",show(requests.get(f"https://api.rawg.io/api/games/{s}",params={"key":K},timeout=20).json()))
    except Exception as e: print("SLUG",s,"ERR",type(e).__name__)
for q,e in [("Ratchet & Clank",{"dates":"2016-01-01,2016-12-31"}),("LISA",{}),("LISA Joyful",{}),("LEGO Harry Potter Collection",{}),("LEGO Harry Potter",{"parent_platforms":2}),("Rivage",{"dates":"2025-06-01,2027-12-31"})]:
    print("SEARCH",q)
    for x in requests.get("https://api.rawg.io/api/games",params={"key":K,"search":q,"page_size":8,**e},timeout=20).json().get("results",[]): print("   ~",show(x))
