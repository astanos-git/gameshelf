import json,os,sys,time,random
sys.path.insert(0,'.')
import fetch as f
K=os.environ["RAWG_API_KEY"];G=json.load(open('docs/data.json'))['games'];o=json.load(open('overrides.json'))
random.seed(4);fixed=[g for g in G if g['name'] in o and g['name'] not in('Spotify','YouTube','Netflix')];rest=[g for g in G if g['name'] not in o]
new=sorted(rest,key=lambda g:g['acquired'] or '',reverse=True)[:25];more=random.sample([g for g in rest if g not in new],90)
for lab,L in(("FIXED",fixed),("NEW",new),("OTHER",more)):
    ok=ask=0;bad=[]
    for g in L:
        r=f.rawg_lookup(g['name'],"",K,False,g['platforms'],min(filter(None,[g.get('first_played'),g.get('last_trophy'),g.get('last_played')]),default=None)) or {};time.sleep(.2)
        good=r.get('slug')==g['rawg_slug'];a=[x['slug']+' '+x['year'] for x in r.get('ask',[])]
        ok+=good;ask+=bool(a)
        if not good or a: bad.append((good,g['name'],'want',g['rawg_slug'],'got',r.get('slug'),r.get('released'),'ask',a))
    print("BLIND",lab,"right",ok,"of",len(L),"asked",ask)
    for b in bad: print("BLIND  ","ok " if b[0] else "BAD",*b[1:])
