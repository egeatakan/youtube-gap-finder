#!/usr/bin/env python3
"""
gap_finder.py - finds documentary topics with high demand and low YouTube supply.

  Demand : Wikipedia pageviews over the last N months (Wikimedia Pageviews API)
  Supply : relevant long-form English videos on YouTube (YouTube Data API v3)

Commands
  python gap_finder.py categories --wiki tr --search skandal
      -> lists Wikipedia categories matching a keyword (to find seed names)
  python gap_finder.py scan
      -> full scan using config.toml (needs YOUTUBE_API_KEY env var)
  python gap_finder.py scan --no-youtube
      -> demand-only scan, no API key needed

Everything is cached in gapfinder_cache.sqlite next to the config, so re-running
is cheap and YouTube quota is only spent on topics not checked before.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import tomllib
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests

WIKI_API = "https://{wiki}.wikipedia.org/w/api.php"
PAGEVIEWS_API = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
                 "{wiki}.wikipedia/all-access/user/{title}/monthly/{start}/{end}")
YT_SEARCH = "https://www.googleapis.com/youtube/v3/search"
YT_VIDEOS = "https://www.googleapis.com/youtube/v3/videos"

DAY = 86400
WIKI_TTL = 7 * DAY
YT_TTL = 30 * DAY
YT_SEARCH_COST = 100
YT_VIDEOS_COST = 1

STOPWORDS = {
    "the", "and", "for", "with", "from", "into", "that", "this", "how", "why", "what",
    "ile", "bir", "olan", "icin", "della", "delle", "degli", "dei", "per", "con", "nel", "una",
    # legal-form suffixes rarely appear in video titles ("Apple Inc." -> "Apple")
    "inc", "corp", "corporation", "company", "ltd", "llc", "plc", "spa", "s.p.a", "a.s", "holding",
}

# Words that describe what a thing is rather than which thing it is. Videos about "Saab Automobile"
# say "Saab", not "Saab Automobile", so these are left out when deciding if a video is on topic.
GENERIC = {
    "automobile", "automobiles", "motors", "motor", "group", "gruppo", "grubu", "calcio", "club",
    "scandal", "scandals", "scandalo", "skandali", "affair", "affaire", "case", "caso", "davasi",
    "bank", "banca", "banco", "bankasi", "airlines", "airline", "brand", "foundation",
}


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- cache + http

class Cache:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS http (k TEXT PRIMARY KEY, ts REAL, body TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS quota (day TEXT PRIMARY KEY, units INTEGER)")
            self.db.commit()

    def get(self, key: str, ttl: float):
        with self.lock:
            row = self.db.execute("SELECT ts, body FROM http WHERE k=?", (key,)).fetchone()
        if row and time.time() - row[0] < ttl:
            return True, json.loads(row[1])
        return False, None

    def put(self, key: str, value) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO http VALUES (?,?,?)",
                            (key, time.time(), json.dumps(value)))
            self.db.commit()

    @staticmethod
    def _quota_day() -> str:
        # YouTube quota resets at midnight Pacific time
        try:
            tz = ZoneInfo("America/Los_Angeles")
        except ZoneInfoNotFoundError:
            # Windows has no system tz database unless the "tzdata" package is installed;
            # a fixed UTC-8 is at most one hour off, which is fine for a daily budget counter
            tz = dt.timezone(dt.timedelta(hours=-8))
        return dt.datetime.now(tz).strftime("%Y-%m-%d")

    def units_today(self) -> int:
        with self.lock:
            row = self.db.execute("SELECT units FROM quota WHERE day=?", (self._quota_day(),)).fetchone()
        return row[0] if row else 0

    def add_units(self, n: int) -> None:
        day = self._quota_day()
        with self.lock:
            self.db.execute("INSERT INTO quota VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET units = units + ?",
                            (day, n, n))
            self.db.commit()


class QuotaExceeded(Exception):
    pass


class BudgetReached(Exception):
    pass


class Http:
    def __init__(self, cache: Cache, user_agent: str, requests_per_second: float = 4.0):
        self.cache = cache
        self.user_agent = user_agent
        self._local = threading.local()
        self._min_interval = 1.0 / max(requests_per_second, 0.1)
        self._next_slot: dict[str, float] = {}
        self._throttle_lock = threading.Lock()

    def _throttle(self, url: str) -> None:
        """Polite per-host rate limit, shared across threads."""
        host = urlsplit(url).netloc
        with self._throttle_lock:
            now = time.monotonic()
            slot = max(now, self._next_slot.get(host, 0.0))
            self._next_slot[host] = slot + self._min_interval
        if slot > now:
            time.sleep(slot - now)

    def _session(self) -> requests.Session:
        s = getattr(self._local, "s", None)
        if s is None:
            s = requests.Session()
            s.headers["User-Agent"] = self.user_agent
            self._local.s = s
        return s

    @staticmethod
    def key(url: str, params: dict | None) -> str:
        p = {k: v for k, v in (params or {}).items() if k != "key"}  # never key the cache on the API key
        return hashlib.sha1((url + "?" + json.dumps(p, sort_keys=True)).encode()).hexdigest()

    def is_cached(self, url: str, params: dict | None, ttl: float) -> bool:
        return self.cache.get(self.key(url, params), ttl)[0]

    def get_json(self, url: str, params: dict | None = None, ttl: float = WIKI_TTL):
        """Returns (data, from_cache). 404 -> (None, ...)."""
        k = self.key(url, params)
        hit, value = self.cache.get(k, ttl)
        if hit:
            return value, True
        delay, last_error = 2.0, ""
        for attempt in range(6):
            self._throttle(url)
            try:
                r = self._session().get(url, params=params, timeout=30)
            except requests.RequestException as e:
                last_error = type(e).__name__
                time.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            if r.status_code == 404:
                self.cache.put(k, None)
                return None, False
            if r.status_code == 403 and "googleapis" in url:
                reasons = [e.get("reason") for e in r.json().get("error", {}).get("errors", [])]
                if "quotaExceeded" in reasons or "dailyLimitExceeded" in reasons:
                    raise QuotaExceeded("YouTube daily quota exceeded")
                raise RuntimeError(f"YouTube API 403: {r.text[:300]}")
            if r.status_code in (429, 500, 502, 503, 504):
                last_error = f"HTTP {r.status_code}"
                retry_after = r.headers.get("Retry-After", "")
                time.sleep(min(float(retry_after), 60) if retry_after.isdigit() else delay)
                delay = min(delay * 2, 60)
                continue
            r.raise_for_status()
            data = r.json()
            self.cache.put(k, data)
            return data, False
        raise RuntimeError(f"Gave up after retries ({last_error}): {url}")


# --------------------------------------------------------------------------- text helpers

def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.replace("ı", "i")


def tokens(s: str) -> list[str]:
    return [t for t in re.findall(r"\w+", norm(s))
            if (len(t) >= 3 or t.isdigit()) and t not in STOPWORDS]


def clean_query(title: str) -> str:
    return re.sub(r"\s*\([^)]*\)\s*", " ", title).strip()


def relevance(query_tokens: list[str], text: str) -> float:
    if not query_tokens:
        return 0.0
    have = set(tokens(text))
    return sum(t in have for t in query_tokens) / len(query_tokens)


def _words(s: str) -> set[str]:
    # "AT&T's" -> {"att", "s"}: punctuation inside a word is dropped, so short brand names survive
    s = re.sub(r"['’]s\b", "", norm(s))
    return set(re.sub(r"[^\w\s]", "", s).split())


def topic_matcher(query: str, min_rel: float):
    """Return a predicate text -> bool telling whether a video is about this topic.

    - distinctive words only (generic ones like "Automobile" or "scandal" are dropped)
    - one or two distinctive words: all must appear; three or more: at least min_rel of them
    - no usable word at all ("AT&T"): the name with punctuation removed must appear as a word
    """
    toks = tokens(query)
    core = [t for t in toks if t not in GENERIC] or toks
    if core:
        need = 1.0 if len(core) <= 2 else min_rel
        return lambda text: relevance(core, text) >= need - 1e-9
    compact = re.sub(r"[^\w]", "", norm(query))
    if not compact:
        return lambda text: False
    return lambda text: compact in _words(text)


_DUR = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")


def iso_duration_seconds(s: str) -> int:
    m = _DUR.fullmatch(s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x) if x else 0 for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + se


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


# --------------------------------------------------------------------------- wikipedia

def wiki_query(http: Http, wiki: str, **params):
    base = {"action": "query", "format": "json", "formatversion": "2", **params}
    cont: dict = {}
    while True:
        data, _ = http.get_json(WIKI_API.format(wiki=wiki), {**base, **cont})
        data = data or {}
        yield data
        if "continue" in data:
            cont = data["continue"]
        else:
            break


def category_members(http: Http, wiki: str, title: str, depth: int) -> list[str]:
    if ":" not in title:
        title = "Category:" + title
    seen: set[str] = set()
    pages: list[str] = []
    frontier = [(title, 0)]
    while frontier:
        cat, d = frontier.pop()
        if cat in seen:
            continue
        seen.add(cat)
        for data in wiki_query(http, wiki, list="categorymembers", cmtitle=cat,
                               cmtype="page|subcat", cmlimit="500"):
            for m in data.get("query", {}).get("categorymembers", []):
                if m["ns"] == 14 and d < depth:
                    frontier.append((m["title"], d + 1))
                elif m["ns"] == 0:
                    pages.append(m["title"])
    return pages


def list_page_links(http: Http, wiki: str, title: str) -> list[str]:
    out = []
    for data in wiki_query(http, wiki, prop="links", titles=title, plnamespace="0",
                           pllimit="max", redirects="1"):
        for p in data.get("query", {}).get("pages", []):
            out += [l["title"] for l in p.get("links", [])]
    return out


def search_pages(http: Http, wiki: str, query: str, limit: int) -> list[str]:
    out: list[str] = []
    offset = 0
    while len(out) < limit:
        n = min(50, limit - len(out))
        data, _ = http.get_json(WIKI_API.format(wiki=wiki), {
            "action": "query", "format": "json", "formatversion": "2", "list": "search",
            "srsearch": query, "srnamespace": "0", "srlimit": str(n), "sroffset": str(offset)})
        hits = (data or {}).get("query", {}).get("search", [])
        out += [h["title"] for h in hits]
        if len(hits) < n or "continue" not in (data or {}):
            break
        offset += n
    return out


def page_info(http: Http, wiki: str, titles: list[str]) -> dict[str, dict]:
    """input title -> {title, missing, length, disambig, en_title}"""
    result: dict[str, dict] = {}
    for chunk in chunks(titles, 50):
        params = {"prop": "info|pageprops", "ppprop": "disambiguation|wikibase_item",
                  "titles": "|".join(chunk), "redirects": "1"}
        if wiki != "en":
            params["prop"] += "|langlinks"
            params.update(lllang="en", lllimit="max")
        normalized: dict[str, str] = {}
        redirects: dict[str, str] = {}
        pages: dict[str, dict] = {}
        for data in wiki_query(http, wiki, **params):
            q = data.get("query", {})
            normalized.update({n["from"]: n["to"] for n in q.get("normalized", [])})
            redirects.update({r["from"]: r["to"] for r in q.get("redirects", [])})
            for p in q.get("pages", []):
                rec = pages.setdefault(p["title"], {"title": p["title"], "en_title": None})
                rec["missing"] = bool(p.get("missing") or p.get("invalid"))
                if "length" in p:
                    rec["length"] = p["length"]
                rec["disambig"] = "disambiguation" in p.get("pageprops", {}) or rec.get("disambig", False)
                if p.get("pageprops", {}).get("wikibase_item"):
                    rec["qid"] = p["pageprops"]["wikibase_item"]
                for ll in p.get("langlinks", []):
                    if ll.get("lang") == "en":
                        rec["en_title"] = ll.get("title")
        for t in chunk:
            n = normalized.get(t, t)
            final = redirects.get(n, n)
            rec = pages.get(final, {"title": final, "missing": True})
            if wiki == "en" and not rec.get("missing"):
                rec["en_title"] = rec["title"]
            result[t] = rec
    return result


def page_categories(http: Http, wiki: str, titles: list[str]) -> dict[str, list[str]]:
    """title -> visible category names (without the "Category:" prefix)."""
    out: dict[str, list[str]] = {}
    for chunk in chunks(titles, 50):
        for data in wiki_query(http, wiki, prop="categories", titles="|".join(chunk),
                               clshow="!hidden", cllimit="max"):
            for p in data.get("query", {}).get("pages", []):
                cats = out.setdefault(p["title"], [])
                cats += [c["title"].split(":", 1)[-1] for c in p.get("categories", [])]
    return out


def month_range(months: int) -> tuple[str, str]:
    first_this = dt.date.today().replace(day=1)
    end = first_this - dt.timedelta(days=1)
    y, m = first_this.year, first_this.month - months
    while m <= 0:
        m += 12
        y -= 1
    return dt.date(y, m, 1).strftime("%Y%m%d00"), end.strftime("%Y%m%d00")


def pageviews(http: Http, wiki: str, title: str, start: str, end: str) -> int:
    url = PAGEVIEWS_API.format(wiki=wiki, title=quote(title.replace(" ", "_"), safe=""),
                               start=start, end=end)
    data, _ = http.get_json(url, ttl=WIKI_TTL)
    if not data:
        return 0
    return sum(int(i.get("views", 0)) for i in data.get("items", []))


# --------------------------------------------------------------------------- youtube

LANG_STOPWORDS = {
    "de": {"der", "die", "das", "und", "ist", "nicht", "mit", "ein", "eine", "wie", "für", "auf", "dem", "den", "zu"},
    "fr": {"le", "la", "les", "des", "est", "une", "et", "du", "dans", "qui", "pour", "sur", "au", "pas", "ce"},
    "it": {"il", "lo", "gli", "della", "che", "di", "un", "una", "è", "per", "del", "dei", "nel", "come", "non"},
    "es": {"el", "los", "las", "del", "que", "y", "una", "por", "con", "para", "es", "cómo", "su", "lo", "al"},
    "tr": {"ve", "bir", "bu", "için", "ile", "nasıl", "neden", "olan", "da", "de", "mi", "en", "çok", "gibi"},
    "en": {"the", "and", "of", "how", "why", "is", "was", "to", "in", "a", "that", "who", "what", "with", "for"},
}


def video_language(snippet: dict) -> str:
    """Two-letter language of a video: YouTube's own field if set, else a guess from the title."""
    for f in ("defaultAudioLanguage", "defaultLanguage"):
        if snippet.get(f):
            return snippet[f].lower()[:2]
    words = re.findall(r"[^\W\d_]+", (snippet.get("title", "") + " " + snippet.get("description", "")[:200]).lower())
    best, hits = "en", 0
    for lang, sw in LANG_STOPWORDS.items():
        n = sum(w in sw for w in words)
        if n > hits:
            best, hits = lang, n
    return best if hits >= 2 else "en"


def youtube_supply(http: Http, cache: Cache, cfg: dict, query: str, api_key: str) -> tuple[dict, bool]:
    """Returns (supply metrics, spent_new_quota)."""
    yt = cfg["youtube"]
    params = {"part": "snippet", "q": query, "type": "video",
              "maxResults": str(yt.get("results_per_search", 25)),
              "relevanceLanguage": "en", "key": api_key}
    cached = http.is_cached(YT_SEARCH, params, YT_TTL)
    if not cached and cache.units_today() + YT_SEARCH_COST + YT_VIDEOS_COST > yt.get("daily_unit_budget", 9000):
        raise BudgetReached()
    data, from_cache = http.get_json(YT_SEARCH, params, ttl=YT_TTL)
    if not from_cache:
        cache.add_units(YT_SEARCH_COST)
    ids = [it["id"]["videoId"] for it in (data or {}).get("items", []) if it.get("id", {}).get("videoId")]

    videos = []
    if ids:
        vparams = {"part": "snippet,statistics,contentDetails", "id": ",".join(ids), "key": api_key}
        vdata, vcached = http.get_json(YT_VIDEOS, vparams, ttl=YT_TTL)
        if not vcached:
            cache.add_units(YT_VIDEOS_COST)
        videos = (vdata or {}).get("items", [])

    on_topic = topic_matcher(query, yt.get("min_relevance", 0.6))
    long_min = yt.get("long_video_min_minutes", 8) * 60
    relevant, long_rel, long_other = [], [], []
    for v in videos:
        sn = v.get("snippet", {})
        text = sn.get("title", "") + " " + sn.get("description", "")[:500]
        if not on_topic(text):
            continue
        item = {
            "title": sn.get("title", ""),
            "id": v.get("id"),
            "views": int(v.get("statistics", {}).get("viewCount", 0) or 0),
            "seconds": iso_duration_seconds(v.get("contentDetails", {}).get("duration", "")),
            "year": int((sn.get("publishedAt") or "0")[:4] or 0),
            "lang": video_language(sn),
        }
        relevant.append(item)
        if item["seconds"] >= long_min:
            # an English channel only competes with English videos; the rest prove there is interest
            (long_rel if item["lang"] == "en" else long_other).append(item)

    top = max(long_rel, key=lambda x: x["views"], default=None)
    metrics = {
        "yt_relevant": len(relevant),
        "yt_long": len(long_rel),
        "yt_long_views_sum": sum(x["views"] for x in long_rel),
        "yt_top_views": top["views"] if top else 0,
        "yt_top_title": top["title"] if top else "",
        "yt_top_url": f"https://youtu.be/{top['id']}" if top else "",
        "yt_newest_long_year": max((x["year"] for x in long_rel), default=0) or "",
        "yt_other_long": len(long_other),
        "yt_other_views_sum": sum(x["views"] for x in long_other),
        "yt_other_langs": ",".join(sorted({x["lang"] for x in long_other})),
    }
    return metrics, not cached


# --------------------------------------------------------------------------- wikidata filter
WIKIDATA = "https://www.wikidata.org/w/api.php"
DATED = ("P571", "P576", "P580", "P582", "P585", "P577", "P793", "P1619", "P569")  # inception, dissolved, start...


def _ids(claims: dict, prop: str) -> set[str]:
    out = set()
    for c in claims.get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and v.get("id"):
            out.add(v["id"])
    return out


def classify_entity(claims: dict, rules: dict) -> str | None:
    """Why a topic is not a story for this channel, or None to keep it."""
    kinds = _ids(claims, "P31")
    if kinds & set(rules.get("drop_instance_of", [])):
        return "club, party or similar"
    if "Q5" in kinds:
        if rules.get("drop_living_politicians", True) and "Q82955" in _ids(claims, "P106") \
                and "P570" not in claims:
            return "living politician"
        return None
    if rules.get("drop_undated", True) and kinds and not any(p in claims for p in DATED):
        return "general concept"
    return None


def wikidata_filter(http: Http, pool: list[dict], rules: dict) -> list[dict]:
    """Drop football clubs, parties, living politicians and timeless concepts (never hand-picked topics)."""
    todo = [c for c in pool if c.get("qid") and not c["manual"]]
    todo_ids = {id(c) for c in todo}
    claims: dict[str, dict] = {}
    for i, part in enumerate(chunks([c["qid"] for c in todo], 50)):
        try:
            data, _ = http.get_json(WIKIDATA, {"action": "wbgetentities", "ids": "|".join(part),
                                               "props": "claims", "format": "json"})
        except RuntimeError as e:
            log(f"  ! Wikidata unavailable ({e.args[0][:60]}) - skipping this filter")
            return pool
        for qid, ent in (data or {}).get("entities", {}).items():
            claims[qid] = ent.get("claims", {})
        log(f"  checking what each topic is {min((i + 1) * 50, len(todo))}/{len(todo)}")
    reasons: dict[str, int] = {}
    keep = []
    for c in pool:
        why = classify_entity(claims[c["qid"]], rules) if id(c) in todo_ids and c["qid"] in claims else None
        if why:
            reasons[why] = reasons.get(why, 0) + 1
        else:
            keep.append(c)
    if reasons:
        log("  dropped by Wikidata: " + ", ".join(f"{n} {why}" for why, n in sorted(reasons.items())))
    return keep


# --------------------------------------------------------------------------- scoring

def pre_score(c: dict, sc: dict) -> float:
    s = math.log10(1 + c["demand"])
    if not c["en_title"]:
        s += sc.get("bonus_no_english_article", 0.75)
    elif c["en_bytes"] and c["en_bytes"] < sc.get("short_english_article_bytes", 8000):
        s += sc.get("bonus_short_english_article", 0.25)
    return s


def final_score(c: dict, sc: dict, stale_years: int) -> float:
    s = c["pre_score"] - sc.get("supply_weight", 0.5) * math.log10(1 + c["yt_long_views_sum"])
    newest = c.get("yt_newest_long_year") or 0
    if not newest or newest <= dt.date.today().year - stale_years:
        s += sc.get("bonus_stale", 0.5)
    if c.get("yt_other_views_sum", 0) >= sc.get("proven_abroad_views", 20000):
        s += sc.get("bonus_proven_abroad", 0.25)  # people watch it in other languages, nobody made it in English
    return round(s, 3)


# --------------------------------------------------------------------------- commands

# --------------------------------------------------------------------------- user sources
# The desktop app lets each user pick what to look for. The choice is saved in sources.toml next to
# config.toml; when that file exists its seeds replace the [[seeds]] in config.toml.

LANGUAGES = {"en": "English", "tr": "Türkçe", "it": "Italiano", "de": "Deutsch", "fr": "Français", "es": "Español"}

THEMES = {  # theme -> (label, description, {wiki: search query})
    "scandals": ("Scandals", "Political and business scandals", {
        "en": "intitle:scandal", "tr": "intitle:skandalı", "it": "intitle:scandalo",
        "de": "intitle:Affäre", "fr": "intitle:affaire", "es": "intitle:escándalo"}),
    "collapses": ("Company collapses", "Bankruptcies and failed companies", {
        "en": "bankruptcy company collapse", "tr": "iflas", "it": "fallimento", "de": "Insolvenz Unternehmen",
        "fr": "faillite entreprise", "es": "quiebra empresa"}),
    "fraud": ("Fraud & scams", "Ponzi schemes, swindles, fake companies", {
        "en": "Ponzi scheme fraud", "tr": "dolandırıcılık", "it": "truffa", "de": "Betrug",
        "fr": "escroquerie", "es": "estafa"}),
    "corruption": ("Corruption cases", "Bribery and corruption trials", {
        "en": "bribery scandal", "tr": "yolsuzluk davası", "it": "tangenti inchiesta", "de": "Korruptionsaffäre",
        "fr": "affaire de corruption", "es": "caso de corrupción"}),
    "disasters": ("Disasters", "Accidents and disasters people still look up", {
        "en": "intitle:disaster", "tr": "intitle:faciası", "it": "intitle:disastro", "de": "intitle:Unglück",
        "fr": "intitle:catastrophe", "es": "intitle:tragedia"}),
    "tech": ("Tech failures", "Software bugs, outages, computer errors", {
        "en": "software bug outage", "de": "Softwarefehler", "fr": "bogue informatique", "it": "bug software",
        "es": "error de software", "tr": "yazılım hatası"}),
}
DEFUNCT = {  # language chosen -> English Wikipedia categories of companies from those countries
    "tr": ["Turkey"], "it": ["Italy"], "es": ["Spain", "Argentina", "Mexico"], "de": ["Germany", "Austria"],
    "fr": ["France", "Belgium"], "en": [],
}
THEMES["defunct"] = ("Defunct companies", "Companies that no longer exist, by the countries of your languages", {})

TECH_EXTRA = [  # well-known English pages for the tech theme
    {"type": "category", "wiki": "en", "title": "Category:Computer errors", "depth": 1},
    {"type": "category", "wiki": "en", "title": "Category:Software bugs", "depth": 1},
    {"type": "list_page", "wiki": "en", "title": "List of software bugs"},
]


CATEGORY_PREFIX = {"category": "en", "kategori": "tr", "categoria": "it", "categoría": "es", "kategorie": "de",
                   "catégorie": "fr"}


def parse_tag(tag: str) -> dict:
    """Understand what the user typed in the topic box.

    - a Wikipedia link (page or category)        -> exactly that page / category on that wiki
    - "it:crac"                                 -> search "crac" only on the Italian Wikipedia
    - "Categoria:Aziende italiane"              -> that category (language from the prefix)
    - anything else                             -> search it on every chosen Wikipedia
    """
    t = tag.strip()
    m = re.match(r"https?://([a-z\-]+)\.(?:m\.)?wikipedia\.org/wiki/([^?#]+)", t)
    if m:
        wiki, title = m.group(1), unquote(m.group(2)).replace("_", " ")
        ns = title.split(":", 1)[0].lower() if ":" in title else ""
        return {"kind": "category" if ns in CATEGORY_PREFIX else "page", "wiki": wiki, "text": title}
    m = re.match(r"([a-z]{2,3}):(.+)$", t)
    wiki = None
    if m and m.group(1) in LANGUAGES:
        wiki, t = m.group(1), m.group(2).strip()
    if ":" in t and t.split(":", 1)[0].lower() in CATEGORY_PREFIX:
        return {"kind": "category", "wiki": wiki or CATEGORY_PREFIX[t.split(":", 1)[0].lower()], "text": t}
    return {"kind": "search", "wiki": wiki, "text": t}


def build_seeds(profile: dict) -> list[dict]:
    """Turn a profile (themes, languages, own keywords, own topics) into seeds."""
    seeds = []
    langs = [w for w in profile.get("languages", []) if w in LANGUAGES]
    for theme in profile.get("themes", []):
        if theme not in THEMES:
            continue
        for wiki in langs:
            q = THEMES[theme][2].get(wiki)
            if q:
                seeds.append({"type": "search", "wiki": wiki, "query": q, "limit": 100, "tag": theme})
        if theme == "defunct":
            seeds += [{"type": "category", "wiki": "en", "title": f"Category:Defunct companies of {c}", "depth": 1,
                       "tag": "defunct"} for w in langs for c in DEFUNCT.get(w, [])]
        if theme == "tech" and "en" in langs:
            seeds += [{**s, "tag": "tech"} for s in TECH_EXTRA]
    pages: dict[str, list[str]] = {}
    for kw in profile.get("keywords", []):
        if isinstance(kw, str):
            if not kw.strip():
                continue
            p = parse_tag(kw)
            if p["kind"] == "page":
                pages.setdefault(p["wiki"], []).append(p["text"])
            elif p["kind"] == "category":
                seeds.append({"type": "category", "wiki": p["wiki"], "title": p["text"], "depth": 1, "tag": "mine"})
            else:  # a plain keyword is searched on every chosen Wikipedia, "it:..." only on that one
                for w in ([p["wiki"]] if p["wiki"] else langs):
                    seeds.append({"type": "search", "wiki": w, "query": p["text"], "limit": 50, "tag": "mine"})
        elif kw.get("query", "").strip():
            seeds.append({"type": "search", "wiki": kw.get("wiki", "en"), "query": kw["query"].strip(),
                          "limit": int(kw.get("limit", 100)), "tag": "mine"})
    by_wiki: dict[str, list[str]] = pages
    for t in profile.get("topics", []):
        if t.get("title", "").strip():
            by_wiki.setdefault(t.get("wiki", "en"), []).append(t["title"].strip())
    for wiki, titles in by_wiki.items():
        seeds.append({"type": "topics", "wiki": wiki, "titles": titles, "tag": "mine"})
    return seeds


def _toml_str(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_str(x) for x in v) + "]"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_sources(path: Path, profile: dict) -> None:
    lines = ["# Written by the Gap Finder app. Delete this file to go back to the seeds in config.toml.", "",
             "[profile]", f"themes = {_toml_str(profile.get('themes', []))}",
             f"languages = {_toml_str(profile.get('languages', []))}", ""]
    plain = [k for k in profile.get("keywords", []) if isinstance(k, str)]
    lines.insert(-1, f"keywords = {_toml_str(plain)}")
    for kw in profile.get("keywords", []):
        if isinstance(kw, dict):
            lines += ["[[profile.keyword_rules]]", f"wiki = {_toml_str(kw['wiki'])}",
                      f"query = {_toml_str(kw['query'])}", ""]
    for t in profile.get("topics", []):
        lines += ["[[profile.topics]]", f"wiki = {_toml_str(t['wiki'])}", f"title = {_toml_str(t['title'])}", ""]
    for sd in build_seeds(profile):
        lines.append("[[seeds]]")
        lines += [f"{k} = {_toml_str(v)}" for k, v in sd.items()]
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def load_sources(path: Path) -> dict | None:
    """The saved profile and its seeds, or None if there is no sources.toml."""
    if not path.exists():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    prof = data.get("profile", {})
    return {"themes": prof.get("themes", []), "languages": prof.get("languages", []),
            "keywords": list(prof.get("keywords", [])) + list(prof.get("keyword_rules", [])),
            "topics": prof.get("topics", []),
            "seeds": data.get("seeds", [])}


def apply_sources(cfg: dict, cfg_path: Path) -> dict:
    src = load_sources(cfg_path.with_name("sources.toml"))
    if src is not None and src["seeds"]:
        log(f"Using your sources from sources.toml ({len(src['seeds'])} seeds)")
        return {**cfg, "seeds": src["seeds"]}
    return cfg


def load_dotenv(path: Path) -> None:
    """Read KEY=value lines from a local .env file into the environment (existing variables win)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))


def user_agent(general: dict) -> str:
    """Wikimedia asks for a contact address. Keep yours in .env (GAPFINDER_CONTACT) so config.toml can be shared."""
    contact = os.environ.get("GAPFINDER_CONTACT", "").strip()
    if contact:
        return f"YouTubeGapFinder/0.1 (contact: {contact})"
    return general.get("user_agent", "YouTubeGapFinder/0.1")


def collect_seeds(http: Http, cfg: dict) -> list[tuple[str, str, str, bool]]:
    out = []
    seeds = cfg.get("seeds", [])
    log(f"  {len(seeds)} sources")
    for seed in seeds:
        wiki, kind, tag = seed.get("wiki", "en"), seed["type"], seed.get("tag", "")
        if kind == "category":
            titles = category_members(http, wiki, seed["title"], int(seed.get("depth", 1)))
            label = seed["title"]
        elif kind == "list_page":
            titles = list_page_links(http, wiki, seed["title"])
            label = seed["title"]
        elif kind == "search":
            titles = search_pages(http, wiki, seed["query"], int(seed.get("limit", 100)))
            label = f'search "{seed["query"]}"'
        elif kind == "topics":
            titles = list(seed["titles"])
            label = "manual topics"
        else:
            log(f"  ! unknown seed type: {kind}")
            continue
        if not titles:
            hint = ("wrong name? try the 'categories' command" if kind == "category"
                    else "page missing?" if kind == "list_page" else "try other keywords")
            log(f"  ! {wiki}: {label} -> 0 pages ({hint})")
        else:
            log(f"  {wiki}: {label} -> {len(titles)} pages")
        out += [(wiki, t, tag, kind == "topics") for t in titles]
    return out


def cmd_scan(args, cfg: dict, http: Http, cache: Cache) -> None:
    g, sc, yt = cfg.get("general", {}), cfg.get("scoring", {}), cfg.get("youtube", {})
    excludes = [re.compile(p) for p in g.get("exclude_title_patterns", [])]

    only = {t.strip() for t in getattr(args, "tags", "").split(",") if t.strip()}
    if only:
        cfg = {**cfg, "seeds": [sd for sd in cfg.get("seeds", []) if sd.get("tag", "") in only]}
        log(f"Only seeds tagged: {', '.join(sorted(only))} ({len(cfg['seeds'])} seeds)")
    log("1/4 Collecting seed pages from Wikipedia...")
    raw = collect_seeds(http, cfg)

    log("2/4 Resolving pages (redirects, disambiguation, English versions)...")
    by_wiki: dict[str, list[tuple[str, str, bool]]] = {}
    for wiki, title, tag, manual in raw:
        by_wiki.setdefault(wiki, []).append((title, tag, manual))
    cands: dict[str, dict] = {}
    total = sum(len(set(t for t, _, _ in items)) for items in by_wiki.values())
    done = 0
    for wiki, items in by_wiki.items():
        uniq = list(dict.fromkeys(t for t, _, _ in items))
        info: dict = {}
        for part in chunks(uniq, 250):
            info.update(page_info(http, wiki, part))
            done += len(part)
            log(f"  resolving {done}/{total}")
        for title, tag, manual in items:
            rec = info.get(title)
            if not rec or rec.get("missing") or rec.get("disambig"):
                continue
            if any(p.search(rec["title"]) for p in excludes):
                continue
            key = "en:" + rec["en_title"] if rec.get("en_title") else f"{wiki}:{rec['title']}"
            c = cands.get(key)
            if c is None:
                c = cands[key] = {"source_wiki": wiki, "source_title": rec["title"],
                                  "en_title": rec.get("en_title"), "tags": set(), "qid": rec.get("qid"),
                                  "src_bytes": rec.get("length", 0), "manual": False}
            c["tags"].add(tag)
            c["manual"] = c["manual"] or manual
    en_titles = [c["en_title"] for c in cands.values() if c["en_title"]]
    en_info: dict = {}
    en_uniq = list(dict.fromkeys(en_titles))
    for i, part in enumerate(chunks(en_uniq, 250)):
        en_info.update(page_info(http, "en", part))
        log(f"  english versions {min((i + 1) * 250, len(en_uniq))}/{len(en_uniq)}")
    for c in cands.values():
        c["en_bytes"] = en_info.get(c["en_title"], {}).get("length", 0) if c["en_title"] else 0
    log(f"  {len(cands)} unique topics")

    log("3/4 Fetching pageviews (demand)...")
    start, end = month_range(int(g.get("months", 12)))

    failed: list[str] = []

    def fill_demand(c):
        try:
            c["pv_source"] = pageviews(http, c["source_wiki"], c["source_title"], start, end)
            if c["source_wiki"] != "en" and c["en_title"]:
                c["pv_en"] = pageviews(http, "en", c["en_title"], start, end)
            else:
                c["pv_en"] = c["pv_source"] if c["source_wiki"] == "en" else 0
        except RuntimeError as e:
            # one stubborn article must not kill the whole scan; it is retried on the next run
            failed.append(f"{c['source_wiki']}:{c['source_title']} ({e.args[0].split(':')[0]})")
            c["pv_source"] = c["pv_en"] = 0
        c["demand"] = c["pv_source"] + (c["pv_en"] if c["source_wiki"] != "en" else 0)

    done = 0
    with ThreadPoolExecutor(max_workers=3) as ex:
        for _ in ex.map(fill_demand, cands.values()):
            done += 1
            if done % 50 == 0 or done == len(cands):
                log(f"  {done}/{len(cands)}")
    if failed:
        log(f"  ! {len(failed)} topics failed (skipped, will retry next run): " + ", ".join(failed[:5])
            + (" ..." if len(failed) > 5 else ""))

    lo, hi = g.get("min_pageviews", 20000), g.get("max_pageviews", 3_000_000)
    # hand-picked topics skip the demand filter: you chose them on purpose
    pool = [c for c in cands.values() if c["manual"] or lo <= c["demand"] <= hi]

    # drop off-topic pages that keyword seeds drag in (football clubs, singers, elections...)
    cat_rx = [re.compile(p, re.I) for p in g.get("exclude_category_patterns", [])]
    if cat_rx:
        by_src: dict[str, list[dict]] = {}
        for c in pool:
            if not c["manual"]:
                by_src.setdefault(c["source_wiki"], []).append(c)
        dropped, checked, n_items = 0, 0, sum(len(v) for v in by_src.values())
        for wiki, items in by_src.items():
            cats: dict = {}
            for part in chunks([c["source_title"] for c in items], 200):
                cats.update(page_categories(http, wiki, part))
                checked += len(part)
                log(f"  checking categories {checked}/{n_items}")
            for c in items:
                names = [norm(x) for x in cats.get(c["source_title"], [])]
                if any(rx.search(n) for rx in cat_rx for n in names):
                    c["excluded"] = True
                    dropped += 1
        pool = [c for c in pool if not c.get("excluded")]
        if dropped:
            log(f"  {dropped} off-topic pages dropped by category (sports, music, elections, ...)")
    wd = cfg.get("filters", {})
    if wd.get("wikidata", True):
        pool = wikidata_filter(http, pool, wd)
    for c in pool:
        c["pre_score"] = pre_score(c, sc)
    pool.sort(key=lambda c: c["pre_score"], reverse=True)
    log(f"  {len(pool)} topics within pageview range [{lo:,} .. {hi:,}]")

    api_key = os.environ.get("YOUTUBE_API_KEY") or yt.get("api_key", "")
    use_yt = not args.no_youtube
    if use_yt and not api_key:
        log("  ! YOUTUBE_API_KEY not set -> running demand-only (same as --no-youtube)")
        use_yt = False

    if use_yt:
        log(f"4/4 Checking YouTube supply (quota used today: {cache.units_today()} units)...")
        new_searches, max_new = 0, int(yt.get("max_searches_per_run", 80))
        stale_years = int(yt.get("stale_after_years", 5))
        budget_hit = False
        for c in pool:
            overrides = cfg.get("youtube_queries", {})
            query = (overrides.get(c["source_title"]) or overrides.get(c["en_title"] or "")
                     or clean_query(c["en_title"] or c["source_title"]))
            params_probe = {"part": "snippet", "q": query, "type": "video",
                            "maxResults": str(yt.get("results_per_search", 25)), "relevanceLanguage": "en"}
            if new_searches >= max_new and not http.is_cached(YT_SEARCH, params_probe, YT_TTL):
                continue  # out of per-run allowance; cached topics still get scored
            try:
                metrics, spent = youtube_supply(http, cache, cfg, query, api_key)
            except BudgetReached:
                if not budget_hit:
                    log("  ! daily_unit_budget reached - only already-cached topics will be scored")
                    budget_hit = True
                continue
            except QuotaExceeded:
                log("  ! YouTube quota exhausted for today - saving what we have")
                break
            new_searches += spent
            c.update(metrics)
            c["yt_checked"] = True
            c["score"] = final_score(c, sc, stale_years)
            if spent and new_searches % 10 == 0:
                log(f"  {new_searches} new searches, quota today {cache.units_today()}")
        log(f"  done: {new_searches} new searches, quota used today {cache.units_today()} units")
    else:
        log("4/4 YouTube check skipped")

    for c in pool:
        c.setdefault("yt_checked", False)
        c.setdefault("score", "")
    pool.sort(key=lambda c: (c["yt_checked"], c["score"] if c["yt_checked"] else c["pre_score"]), reverse=True)
    write_csv(Path(args.out), pool, cfg)
    print_top(pool, 25)
    log(f"\nSaved {len(pool)} rows -> {args.out}")


COLUMNS = ["score", "pre_score", "tags", "source_wiki", "source_title", "en_title", "demand",
           "pv_source", "pv_en", "en_kb", "yt_checked", "yt_relevant", "yt_long", "yt_long_views_sum",
           "yt_top_views", "yt_top_title", "yt_top_url", "yt_newest_long_year", "yt_other_long",
           "yt_other_views_sum", "yt_other_langs", "wiki_url"]


def write_csv(path: Path, rows: list[dict], cfg: dict) -> None:
    delim = cfg.get("general", {}).get("csv_delimiter", ";")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=delim)
        w.writerow(COLUMNS)
        for c in rows:
            url = f"https://{c['source_wiki']}.wikipedia.org/wiki/{quote(c['source_title'].replace(' ', '_'))}"
            w.writerow([
                c.get("score", ""), round(c["pre_score"], 3), ",".join(sorted(t for t in c["tags"] if t)),
                c["source_wiki"], c["source_title"], c["en_title"] or "", c["demand"], c["pv_source"],
                c["pv_en"], round(c["en_bytes"] / 1024, 1), c["yt_checked"], c.get("yt_relevant", ""),
                c.get("yt_long", ""), c.get("yt_long_views_sum", ""), c.get("yt_top_views", ""),
                c.get("yt_top_title", ""), c.get("yt_top_url", ""), c.get("yt_newest_long_year", ""),
                c.get("yt_other_long", ""), c.get("yt_other_views_sum", ""), c.get("yt_other_langs", ""), url,
            ])


def print_top(rows: list[dict], n: int) -> None:
    print(f"\n{'score':>6}  {'demand/yr':>10}  {'yt long':>7}  {'long views':>11}  topic")
    print("-" * 90)
    for c in rows[:n]:
        score = c["score"] if c["yt_checked"] else f"~{c['pre_score']:.2f}"
        name = c["en_title"] or f"[{c['source_wiki']}] {c['source_title']} (no EN article)"
        print(f"{score!s:>6}  {c['demand']:>10,}  {c.get('yt_long', '-')!s:>7}  "
              f"{c.get('yt_long_views_sum', '-') if c['yt_checked'] else '-':>11}  {name[:55]}")


def cmd_categories(args, http: Http) -> None:
    data, _ = http.get_json(WIKI_API.format(wiki=args.wiki), {
        "action": "query", "format": "json", "formatversion": "2", "list": "search",
        "srsearch": args.search, "srnamespace": "14", "srlimit": "50"})
    titles = [h["title"] for h in (data or {}).get("query", {}).get("search", [])]
    if not titles:
        print("No categories found.")
        return
    rows = []
    for chunk in chunks(titles, 50):
        for d in wiki_query(http, args.wiki, prop="categoryinfo", titles="|".join(chunk)):
            for p in d.get("query", {}).get("pages", []):
                ci = p.get("categoryinfo", {})
                rows.append((ci.get("pages", 0), ci.get("subcats", 0), p["title"]))
    rows.sort(reverse=True)
    print(f"{'pages':>6} {'subcats':>7}  category")
    for pages, subcats, title in rows:
        print(f"{pages:>6} {subcats:>7}  {title}")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Find documentary topics with high demand and low YouTube supply.")
    ap.add_argument("--config", default=str(Path(__file__).with_name("config.toml")))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="run the full scan")
    s.add_argument("--no-youtube", action="store_true", help="demand only, no YouTube API calls")
    s.add_argument("--out", default="results.csv")
    s.add_argument("--tags", default="", help="comma-separated: only scan seeds with these tags, e.g. shortlist")
    c = sub.add_parser("categories", help="find Wikipedia category names by keyword")
    c.add_argument("--wiki", default="en", help="en, tr, it, ...")
    c.add_argument("--search", required=True)
    args = ap.parse_args()

    cfg_path = Path(args.config)
    load_dotenv(cfg_path.with_name(".env"))
    cfg = apply_sources(tomllib.loads(cfg_path.read_text(encoding="utf-8")), cfg_path)
    cache = Cache(cfg_path.with_name("gapfinder_cache.sqlite"))
    g = cfg.get("general", {})
    http = Http(cache, user_agent(g), float(g.get("requests_per_second", 4)))

    if args.cmd == "scan":
        cmd_scan(args, cfg, http, cache)
    else:
        cmd_categories(args, http)


if __name__ == "__main__":
    main()
