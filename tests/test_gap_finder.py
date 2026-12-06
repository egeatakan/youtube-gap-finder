import csv
import shutil
import sys
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

import fakes  # noqa: E402
import gap_finder as gf  # noqa: E402


# ------------------------------------------------------------------ unit tests

@pytest.mark.parametrize("s,expected", [
    ("PT15M", 900), ("PT1H2M3S", 3723), ("P1DT1S", 86401), ("PT45S", 45), ("", 0), ("garbage", 0),
])
def test_iso_duration(s, expected):
    assert gf.iso_duration_seconds(s) == expected


def test_tokens_fold_turkish_and_accents():
    assert gf.tokens("İmar Bankası skandalı") == ["imar", "bankasi", "skandali"]
    assert gf.tokens("Crac Cirio, l'azienda") == ["crac", "cirio", "azienda"]


def test_relevance():
    q = gf.tokens("Knight Capital Group")
    assert gf.relevance(q, "How Knight Capital lost $440M in 45 minutes") == pytest.approx(2 / 3)
    assert gf.relevance(q, "Cooking pasta") == 0


def test_legal_suffixes_ignored():
    q = gf.tokens(gf.clean_query("Apple Inc."))
    assert gf.relevance(q, "The rise of Apple: full documentary") == 1


def test_topic_matcher_ignores_generic_words():
    saab = gf.topic_matcher("Saab Automobile", 0.6)
    assert saab("The rise and fall of Saab | Documentary")
    assert not saab("Volvo history")


def test_topic_matcher_handles_symbol_names():
    att = gf.topic_matcher("AT&T", 0.6)
    assert att("How AT&T became a monopoly")
    assert att("The breakup of AT&T's Bell System")
    assert not att("Attack of the clones")


def test_topic_matcher_needs_both_words_of_a_two_word_name():
    knight = gf.topic_matcher("Knight Capital Group", 0.6)
    assert knight("How Knight Capital lost $440M in 45 minutes")
    assert not knight("Capital One review")


def test_category_filter_drops_football_clubs(workdir, monkeypatch):
    titles = {r["source_title"] for r in run(workdir, monkeypatch, "--tags", "italia")}
    assert "Udinese Calcio" not in titles
    assert "Parmalat" in titles


def test_clean_query():
    assert gf.clean_query("Cirio (company)") == "Cirio"


# ------------------------------------------------------------------ end-to-end with fake APIs

@pytest.fixture
def workdir(tmp_path, monkeypatch):
    shutil.copy(ROOT / "config.toml", tmp_path / "config.toml")
    monkeypatch.setattr(requests.Session, "get", fakes.fake_get)
    monkeypatch.setenv("YOUTUBE_API_KEY", "fake")
    fakes.SEARCH_CALLS = 0
    fakes.ALWAYS_429.clear()
    monkeypatch.setattr(gf.time, "sleep", lambda s: None)
    return tmp_path


def run(workdir, monkeypatch, *extra):
    out = workdir / "results.csv"
    monkeypatch.setattr(sys, "argv", ["gap_finder.py", "--config", str(workdir / "config.toml"),
                                      "scan", "--out", str(out), *extra])
    gf.main()
    with open(out, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=";"))


def test_scan_end_to_end(workdir, monkeypatch):
    rows = run(workdir, monkeypatch)
    by_topic = {r["en_title"] or r["source_title"]: r for r in rows}

    # redirect Y2K -> Year 2000 problem, and tr/en duplicates merged into one row
    assert "Year 2000 problem" in by_topic
    assert len([r for r in rows if r["en_title"] == "Turkcell"]) == 1

    # a topic with a strong existing video scores below one with no competition
    assert float(by_topic["Year 2000 problem"]["score"]) < float(by_topic["Heartbleed"]["score"])
    assert by_topic["Year 2000 problem"]["yt_long"] == "1"
    assert by_topic["Year 2000 problem"]["yt_top_url"].startswith("https://youtu.be/")

    # rows are sorted by score
    scores = [float(r["score"]) for r in rows]
    assert scores == sorted(scores, reverse=True)


def test_second_run_uses_cache(workdir, monkeypatch):
    run(workdir, monkeypatch)
    first = fakes.SEARCH_CALLS
    assert first > 0
    run(workdir, monkeypatch)
    assert fakes.SEARCH_CALLS == first  # no new YouTube searches, no quota spent


def test_no_youtube_mode(workdir, monkeypatch):
    rows = run(workdir, monkeypatch, "--no-youtube")
    assert fakes.SEARCH_CALLS == 0
    assert all(r["yt_checked"] == "False" for r in rows)


def test_rate_limited_topic_does_not_kill_scan(workdir, monkeypatch):
    fakes.ALWAYS_429.add(("en", "Heartbleed"))
    rows = run(workdir, monkeypatch)
    titles = {r["en_title"] for r in rows}
    assert "Heartbleed" not in titles          # skipped this run ...
    assert "Year 2000 problem" in titles       # ... but everything else still finished


def test_quota_day_without_tz_database(monkeypatch):
    def no_tz(key):
        raise gf.ZoneInfoNotFoundError(key)
    monkeypatch.setattr(gf, "ZoneInfo", no_tz)
    assert len(gf.Cache._quota_day()) == 10  # YYYY-MM-DD, no crash


def test_tags_filter(workdir, monkeypatch):
    rows = run(workdir, monkeypatch, "--tags", "italia")
    assert rows and all("italia" in r["tags"] for r in rows)


def test_youtube_query_override(workdir, monkeypatch):
    cfg = (workdir / "config.toml").read_text(encoding="utf-8")
    assert cfg.rstrip().splitlines()[-1].startswith('"')  # [youtube_queries] is the last table
    cfg += '\n"Turkcell" = "Therac-25"\n'   # route Turkcell to a query with known fake videos
    (workdir / "config.toml").write_text(cfg, encoding="utf-8")
    rows = {r["en_title"]: r for r in run(workdir, monkeypatch)}
    assert rows["Turkcell"]["yt_long"] == "1"


def test_manual_topics_skip_demand_filter(workdir, monkeypatch):
    cfg = (workdir / "config.toml").read_text(encoding="utf-8")
    cfg = cfg.replace("[youtube_queries]", '[[seeds]]\ntype = "topics"\nwiki = "en"\ntag = "pick"\n'
                      'titles = ["Mariner 1"]\n\n[youtube_queries]')
    (workdir / "config.toml").write_text(cfg, encoding="utf-8")
    rows = run(workdir, monkeypatch, "--tags", "pick")   # Mariner 1 has only 1,500 views/yr in the fakes
    assert [r["en_title"] for r in rows] == ["Mariner 1"]


def test_build_seeds_from_profile():
    prof = {"themes": ["scandals", "tech"], "languages": ["en", "it"],
            "keywords": [{"wiki": "es", "query": "caso Nóos"}], "topics": [{"wiki": "it", "title": "Felice Riva"}]}
    seeds = gf.build_seeds(prof)
    queries = {(s["wiki"], s.get("query")) for s in seeds if s["type"] == "search"}
    assert ("en", "intitle:scandal") in queries and ("it", "intitle:scandalo") in queries
    assert ("es", "caso Nóos") in queries
    assert any(s["type"] == "category" and s["tag"] == "tech" for s in seeds)
    assert {"type": "topics", "wiki": "it", "titles": ["Felice Riva"], "tag": "mine"} in seeds


def test_sources_file_roundtrip_and_override(tmp_path):
    prof = {"themes": ["fraud"], "languages": ["tr"], "keywords": [{"wiki": "en", "query": 'say "hi"'}], "topics": []}
    gf.save_sources(tmp_path / "sources.toml", prof)
    back = gf.load_sources(tmp_path / "sources.toml")
    assert back["themes"] == ["fraud"] and back["keywords"][0]["query"] == 'say "hi"'
    cfg = gf.apply_sources({"seeds": [{"type": "topics"}]}, tmp_path / "config.toml")
    assert len(cfg["seeds"]) == 2
    assert gf.apply_sources({"seeds": [1]}, tmp_path / "other" / "config.toml") == {"seeds": [1]}


def test_plain_keywords_are_searched_in_every_language(tmp_path):
    prof = {"themes": [], "languages": ["en", "it"], "keywords": ["Parmalat", "crac"], "topics": []}
    seeds = gf.build_seeds(prof)
    assert {(s["wiki"], s["query"]) for s in seeds} == {("en", "Parmalat"), ("it", "Parmalat"),
                                                        ("en", "crac"), ("it", "crac")}
    gf.save_sources(tmp_path / "sources.toml", prof)
    assert gf.load_sources(tmp_path / "sources.toml")["keywords"] == ["Parmalat", "crac"]


def test_contact_from_dotenv(tmp_path, monkeypatch):
    monkeypatch.delenv("GAPFINDER_CONTACT", raising=False)
    (tmp_path / ".env").write_text("YOUTUBE_API_KEY=abc\nGAPFINDER_CONTACT=me@example.org\n", encoding="utf-8")
    gf.load_dotenv(tmp_path / ".env")
    assert "me@example.org" in gf.user_agent({"user_agent": "fallback"})
    monkeypatch.delenv("GAPFINDER_CONTACT")
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    assert gf.user_agent({"user_agent": "fallback"}) == "fallback"


def test_defunct_companies_follow_the_chosen_languages():
    seeds = gf.build_seeds({"themes": ["defunct"], "languages": ["tr", "it"], "keywords": [], "topics": []})
    assert [s["title"] for s in seeds] == ["Category:Defunct companies of Turkey", "Category:Defunct companies of Italy"]
    assert all(s["type"] == "category" and s["wiki"] == "en" for s in seeds)


@pytest.mark.parametrize("tag,expected", [
    ("Parmalat", {"kind": "search", "wiki": None, "text": "Parmalat"}),
    ("it:crac", {"kind": "search", "wiki": "it", "text": "crac"}),
    ("Categoria:Aziende italiane fallite", {"kind": "category", "wiki": "it", "text": "Categoria:Aziende italiane fallite"}),
    ("https://tr.wikipedia.org/wiki/Kategori:T%C3%BCrkiye%27de_bat%C4%B1k_bankalar",
     {"kind": "category", "wiki": "tr", "text": "Kategori:Türkiye'de batık bankalar"}),
    ("https://it.m.wikipedia.org/wiki/Felice_Riva", {"kind": "page", "wiki": "it", "text": "Felice Riva"}),
])
def test_parse_tag(tag, expected):
    assert gf.parse_tag(tag) == expected


def test_tags_become_the_right_seeds():
    prof = {"themes": [], "languages": ["en", "it"], "topics": [],
            "keywords": ["Parmalat", "it:crac", "https://it.wikipedia.org/wiki/Felice_Riva", "Categoria:Truffe"]}
    seeds = gf.build_seeds(prof)
    assert {"type": "search", "wiki": "it", "query": "crac", "limit": 50, "tag": "mine"} in seeds
    assert not any(s.get("query") == "crac" and s["wiki"] == "en" for s in seeds)
    assert {"type": "topics", "wiki": "it", "titles": ["Felice Riva"], "tag": "mine"} in seeds
    assert any(s["type"] == "category" and s["title"] == "Categoria:Truffe" and s["wiki"] == "it" for s in seeds)
    assert sum(1 for s in seeds if s.get("query") == "Parmalat") == 2


def test_video_language():
    assert gf.video_language({"defaultAudioLanguage": "de-DE", "title": "The story"}) == "de"
    assert gf.video_language({"title": "Wie dieser Mann mit fake Bohrern Milliarden macht und die Bank"}) == "de"
    assert gf.video_language({"title": "Le plus grand casse fiscal de la France : la fraude"}) == "fr"
    assert gf.video_language({"title": "How a fake drill company fooled the banks"}) == "en"
    assert gf.video_language({"title": "FlowTex"}) == "en"   # too little to tell: counted as competition


def _claim(prop, *vals):
    return {prop: [{"mainsnak": {"datavalue": {"value": {"id": v}}}} for v in vals]}


def test_classify_entity():
    rules = {"drop_instance_of": ["Q476028"], "drop_living_politicians": True, "drop_undated": True}
    club = _claim("P31", "Q476028")
    politician = {**_claim("P31", "Q5"), **_claim("P106", "Q82955")}
    dead_politician = {**politician, "P570": [{}]}
    businessman = {**_claim("P31", "Q5"), **_claim("P106", "Q43845")}
    concept = _claim("P31", "Q1269299")
    scandal = {**_claim("P31", "Q1920219"), "P585": [{}]}
    assert gf.classify_entity(club, rules) == "club, party or similar"
    assert gf.classify_entity(politician, rules) == "living politician"
    assert gf.classify_entity(dead_politician, rules) is None
    assert gf.classify_entity(businessman, rules) is None
    assert gf.classify_entity(concept, rules) == "general concept"
    assert gf.classify_entity(scandal, rules) is None


def test_wikidata_filter_keeps_manual_topics():
    class H:
        def get_json(self, url, params, ttl=None):
            return {"entities": {"Q1": {"claims": _claim("P31", "Q476028")},
                                 "Q2": {"claims": {**_claim("P31", "Q4830453"), "P571": [{}]}}}}, False
    pool = [{"qid": "Q1", "manual": False, "t": "club"}, {"qid": "Q2", "manual": False, "t": "company"},
            {"qid": "Q1", "manual": True, "t": "my club"}, {"qid": None, "manual": False, "t": "no id"}]
    kept = [c["t"] for c in gf.wikidata_filter(H(), pool, {"drop_instance_of": ["Q476028"]})]
    assert kept == ["company", "my club", "no id"]


def test_foreign_videos_count_less_than_english_ones():
    sc = {"supply_weight": 0.5, "bonus_stale": 0.5, "foreign_views_weight": 0.3}
    base = {"pre_score": 5.0, "yt_newest_long_year": ""}
    en = gf.final_score({**base, "yt_long_views_sum": 100000, "yt_other_views_sum": 0}, sc, 5)
    foreign = gf.final_score({**base, "yt_long_views_sum": 0, "yt_other_views_sum": 100000}, sc, 5)
    none = gf.final_score({**base, "yt_long_views_sum": 0, "yt_other_views_sum": 0}, sc, 5)
    assert en < foreign < none
