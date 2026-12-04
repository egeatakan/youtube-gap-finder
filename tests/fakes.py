"""Fake Wikipedia / Wikimedia / YouTube responses so tests run offline."""
import json
import re
from urllib.parse import unquote

import requests

CATS = {
 ("en","Category:Computer errors"): ([("Therac-25",0),("Knight Capital Group",0),("Y2K",0)],[("Category:Software bugs",14)]),
 ("en","Category:Software bugs"): ([("Heartbleed",0),("Therac-25",0)],[]),
}
LINKS = {("en","List of software bugs"): ["Ariane flight V88","United States","NASA","Mariner 1"]}
SEARCH = {("tr","iflas"): ["İmar Bankası","Asil Nadir","Turkcell"], ("tr","intitle:skandalı"): ["Hortumculuk"],
          ("it","fallimento"): ["Parmalat","Crac Cirio","Udinese Calcio"]}
# visible categories per page (only pages that the category filter should look at need entries)
PAGE_CATS = {("it","Udinese Calcio"): ["Società calcistiche italiane"],
             ("it","Parmalat"): ["Aziende alimentari italiane"]}
INFO = {  # wiki,title -> (final_title, length, en_title, disambig)
 ("en","Therac-25"):("Therac-25",30000,None,False), ("en","Knight Capital Group"):("Knight Capital Group",15000,None,False),
 ("en","Y2K"):("Year 2000 problem",90000,None,False), ("en","Heartbleed"):("Heartbleed",70000,None,False),
 ("en","Ariane flight V88"):("Ariane flight V88",20000,None,False), ("en","United States"):("United States",400000,None,False),
 ("en","NASA"):("NASA",200000,None,False), ("en","Mariner 1"):("Mariner 1",6000,None,False),
 ("tr","İmar Bankası"):("İmar Bankası",9000,None,False), ("tr","Asil Nadir"):("Asil Nadir",5000,"Asil Nadir",False),
 ("tr","Turkcell"):("Turkcell",20000,"Turkcell",False), ("tr","Hortumculuk"):("Hortumculuk",3000,None,False),
 ("it","Parmalat"):("Parmalat",40000,"Parmalat",False), ("it","Crac Cirio"):("Cirio (azienda)",12000,"Cirio (company)",False),
 ("en","Asil Nadir"):("Asil Nadir",7000,None,False), ("en","Turkcell"):("Turkcell",25000,None,False),
 ("en","Parmalat"):("Parmalat",30000,None,False), ("en","Cirio (company)"):("Cirio (company)",4000,None,False),
 ("it","Udinese Calcio"):("Udinese Calcio",60000,None,False),
}
PV = {("en","Therac-25"):8000,("en","Knight_Capital_Group"):6000,("en","Year_2000_problem"):60000,("en","Heartbleed"):15000,
      ("en","Ariane_flight_V88"):9000,("en","United_States"):900000,("en","NASA"):300000,("en","Mariner_1"):1500,
      ("tr","İmar_Bankası"):3000,("tr","Asil_Nadir"):1000,("tr","Turkcell"):20000,("tr","Hortumculuk"):500,
      ("it","Parmalat"):5000,("it","Cirio_(azienda)"):1500,("en","Asil_Nadir"):4000,("en","Turkcell"):8000,
      ("en","Parmalat"):9000,("en","Cirio_(company)"):900,("it","Udinese_Calcio"):300000}
YT = {  # query -> list of (title, seconds, views, year)
 "Therac-25": [("The Therac-25 disaster explained",900,3_000_000,2021),("Therac-25 short",50,200000,2023),("Unrelated cooking",1200,9_000_000,2022)],
 "Year 2000 problem": [("The year 2000 problem: Y2K",1500,8_000_000,2019)],
 "İmar Bankası": [],
 "Turkcell": [("Turkcell ad",30,1000,2024)],
 "Parmalat": [("The Parmalat scandal - Europe's Enron",1300,400_000,2015)],
}
SEARCH_CALLS = 0
ALWAYS_429: set = set()  # (wiki, title) pairs that the pageviews API keeps rate-limiting

class R:
    def __init__(s, code, data): s.status_code=code; s._d=data; s.text=json.dumps(data); s.headers={}
    def json(s): return s._d
    def raise_for_status(s):
        if s.status_code>=400: raise requests.HTTPError(s.status_code)

def fake_get(self, url, params=None, timeout=None):
    global SEARCH_CALLS
    p = params or {}
    m = re.match(r"https://(\w+)\.wikipedia\.org/w/api\.php", url)
    if m:
        wiki = m.group(1)
        if p.get("list")=="categorymembers":
            pages, subs = CATS.get((wiki,p["cmtitle"]),([],[]))
            return R(200,{"query":{"categorymembers":[{"title":t,"ns":ns} for t,ns in pages+subs]}})
        if p.get("list")=="search":
            if p.get("srnamespace")=="14":
                return R(200,{"query":{"search":[{"title":"Kategori:Türkiye'de iflas eden şirketler"}]}})
            return R(200,{"query":{"search":[{"title":t} for t in SEARCH.get((wiki,p["srsearch"]),[])]}})
        if p.get("prop")=="categoryinfo":
            return R(200,{"query":{"pages":[{"title":t,"categoryinfo":{"pages":42,"subcats":3}} for t in p["titles"].split("|")]}})
        if p.get("prop")=="categories":
            return R(200,{"query":{"pages":[{"title":t,"categories":[{"title":"Categoria:"+c} for c in PAGE_CATS.get((wiki,t),[])]}
                                            for t in p["titles"].split("|")]}})
        if p.get("prop")=="links":
            return R(200,{"query":{"pages":[{"title":p["titles"],"links":[{"ns":0,"title":t} for t in LINKS.get((wiki,p["titles"]),[])]}]}})
        if p.get("prop","").startswith("info"):
            pages=[]; redirects=[]
            for t in p["titles"].split("|"):
                if (wiki,t) not in INFO: pages.append({"title":t,"missing":True}); continue
                final,length,en,dis = INFO[(wiki,t)]
                if final!=t: redirects.append({"from":t,"to":final})
                pg={"title":final,"length":length}
                if en: pg["langlinks"]=[{"lang":"en","title":en}]
                pages.append(pg)
            return R(200,{"query":{"pages":pages,"redirects":redirects}})
        raise AssertionError(("unhandled wiki", p))
    m = re.match(r"https://wikimedia\.org/.*/per-article/(\w+)\.wikipedia/all-access/user/([^/]+)/monthly/(\d+)/(\d+)", url)
    if m:
        wiki,title = m.group(1), unquote(m.group(2))
        assert len(m.group(3))==10 and len(m.group(4))==10
        if (wiki, title) in ALWAYS_429:
            return R(429, {})
        v = PV.get((wiki,title))
        if v is None: return R(404,{})
        return R(200,{"items":[{"views":v//12}]*12})
    if url.endswith("/search"):
        SEARCH_CALLS += 1
        vids = YT.get(p["q"],[])
        return R(200,{"items":[{"id":{"videoId":f"{p['q'][:3]}{i}"}} for i in range(len(vids))]})
    if url.endswith("/videos"):
        out=[]
        for vid in p["id"].split(","):
            q = next(k for k in YT if k[:3]==vid[:3]); t,sec,views,yr = YT[q][int(vid[3:])]
            out.append({"id":vid,"snippet":{"title":t,"description":"","publishedAt":f"{yr}-01-01T00:00:00Z"},
                        "statistics":{"viewCount":str(views)},"contentDetails":{"duration":f"PT{sec//60}M{sec%60}S"}})
        return R(200,{"items":out})
    raise AssertionError(url)
