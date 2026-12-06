# YouTube Gap Finder

[![tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)

**Find documentary topics people are curious about but YouTube hasn't covered well.**

🇹🇷 [Türkçe README](README.tr.md)

Picking a topic is the hardest part of starting a documentary channel. Most "untouched" topics are untouched because nobody cares, and most popular topics already have a 10M-view video. This tool looks for the space in between: **high demand, weak supply**.

| Signal | Source |
|---|---|
| **Demand** | Wikipedia pageviews over the last 12 months (Wikimedia Pageviews API) |
| **Supply** | Relevant English long-form videos (8+ min) on YouTube and their total views (YouTube Data API v3) |
| **Untold-story bonus** | Topics that exist on Turkish / Italian / any-language Wikipedia but have **no or only a stub English article**, i.e. stories the English-speaking internet hasn't told yet |
| **Staleness bonus** | The newest competing long video is 5+ years old |

```
score = log10(demand) + bonuses − 0.5 × log10(views of competing long videos)
```

## Download & run

You don't need to know any programming to use it.

### Windows: the ready-made app

1. Open **[Releases](../../releases/latest)** and download **`GapFinder.exe`**.
2. Put it in its own folder (for example `Documents\GapFinder`). It saves its settings and results next to itself.
3. Double-click it. Windows may show a blue **"Windows protected your PC"** box, because the app isn't signed by a
   paid certificate. Click **More info → Run anyway**.
   - If Windows says **"Smart App Control blocked"** instead, there is no "run anyway" button. Use the Python way below.

### Any computer: with Python (Windows, macOS, Linux)

1. Install **Python 3.11 or newer** from [python.org](https://www.python.org/downloads/).
   On Windows, tick **"Add python.exe to PATH"** during setup.
2. On this page click **Code → Download ZIP** and unzip it.
3. Open a terminal in that folder (Windows: right-click inside the folder → *Open in Terminal*) and run:
   ```
   pip install -r requirements.txt -r requirements-app.txt
   ```
4. Start the app: on Windows double-click **`start.bat`**; on macOS or Linux run `python3 gap_finder_gui.py`.

### First time in the app

1. **Settings → YouTube API key.** Get a free key: [Google Cloud Console](https://console.cloud.google.com) →
   create a project → *APIs & Services → Library* → enable **YouTube Data API v3** → *Credentials → Create
   credentials → API key*. Paste it and press **Save**.
2. **What to look for:** type topics like YouTube tags (press Enter after each), pick ready-made ones, and pick
   the languages to search. Press **Save**.
3. **Scan → Start scan.** It takes a few minutes; the list opens by itself when it's done.

YouTube gives each key about **10,000 units a day** (roughly 90 topics). The quota resets at midnight Pacific
time; results are cached, so the next day's scan continues where the last one stopped.

## What counts as competition

Only **English** long videos (8+ min) count against a topic, because the channel this was built for is in
English. Long videos in other languages count only 30% (`foreign_views_weight`): YouTube auto-dubs some of
them into English, and big coverage abroad usually means some in English too, but a topic covered only in
Italian is still a much better gap than one covered in English. A video's language
comes from YouTube's own field, or is guessed from its title.

Before YouTube is checked, Wikidata is asked what each page is about. Football and sports clubs, political
parties, living politicians and timeless concepts ("Chapter 11", "private company") are left out; hand-picked
topics never are. Turn this off or change it under `[filters]` in `config.toml`.

## How it works

```
seeds (categories, list pages, keyword searches, manual topics)
   │
   ▼
Wikipedia API ── resolve redirects, drop disambiguation pages, find English counterparts,
   │             merge duplicates across languages
   ▼
Pageviews API ── yearly demand (source language + English)
   │
   ▼
Categories ───── drop off-topic pages keyword seeds drag in (sports clubs, singers, elections)
   │
   ▼
YouTube API ──── search each topic, keep videos that name it (generic words like
   │             "Automobile" or "scandal" ignored, "AT&T"-style names handled),
   │             measure long-form competition. Highest-demand topics go first.
   ▼
results.csv + top 25 in terminal
```

Everything is cached in SQLite, and YouTube quota use is tracked per Pacific-time day. You can re-run it daily: each run continues where the last one stopped and never pays twice for the same topic.

## Command line quick start

Requires Python 3.11+.

```bash
pip install -r requirements.txt

# demand-only scan, no API key needed
python gap_finder.py scan --no-youtube

# full scan
export YOUTUBE_API_KEY="AIza..."        # Windows: $env:YOUTUBE_API_KEY="AIza..."
python gap_finder.py scan

# find category names in other languages
python gap_finder.py categories --wiki tr --search iflas
```

Get a free API key: Google Cloud Console → new project → enable **YouTube Data API v3** → Credentials → API key.

Wikimedia's API policy asks for a contact address. Put it in a `.env` file next to the script as `GAPFINDER_CONTACT=you@example.com` (in the app: Settings → Your e-mail). `.env` is git-ignored, so `config.toml` stays shareable.

## Desktop app

`GapFinder.exe` is a small window for the whole workflow: paste your YouTube API key (saved in a local,
git-ignored `.env`), see today's quota, press **Start scan** and browse the results.

- **Start screen:** one **Start scan** button with a progress bar, and **Show list** to open the results.
- **Topic list:** sort by any column, search, and filter to the best topics, topics with no English
  article or your starred ones. Rows with score 4+ are green. Selecting a topic shows its details with
  buttons to open the Wikipedia page or the strongest competing video.
- **What to look for:** pick kinds of story (scandals, company collapses, fraud, corruption, disasters,
  tech failures) and which Wikipedias to search (English, Turkish, Italian, German, French, Spanish), and type
  your own topics like YouTube tags (Enter or comma adds one). A topic is searched on every chosen
  language, or only on one if you pick it next to the box (`it:crac`); a pasted Wikipedia link adds exactly
  that page or category. The choice is saved in `sources.toml` and replaces the seeds in
  `config.toml`; delete it (or press "Use the default list") to go back.
- **★** adds a topic to your shortlist (saved in `starred.txt`); "Export…" saves the list as CSV.

Get the exe either from the repository's Releases / Actions artifacts, or build it yourself on Windows:

```
build_exe.bat
```

This puts `GapFinder.exe` next to `config.toml`; keep them in the same folder (the cache and results are
written there too). Without building, `pip install -r requirements-app.txt` and then `python gap_finder_gui.py` (or double-clicking `start.bat`) opens the
same window. The command line keeps working exactly as before.

## Configuration

`config.toml` holds the seeds and scoring weights. The default seeds cover two areas:

- **Software failures**: `Category:Computer errors`, `List of software bugs`, …
- **Corporate collapses & scandals in Turkey and Italy**: keyword searches on tr/it Wikipedia plus English categories

Add your own area with a `[[seeds]]` block:

```toml
[[seeds]]
type = "category"        # category | list_page | search | topics
wiki = "en"
title = "Category:Bridge disasters"
depth = 1
tag = "engineering"
```

## Output

| column | meaning |
|---|---|
| `score` | opportunity score. ~4+ is promising, below 2 is probably saturated |
| `demand` | yearly Wikipedia pageviews (source language + English) |
| `en_title` empty | no English Wikipedia article, likely an untold story |
| `yt_long`, `yt_long_views_sum` | how many relevant long videos exist and how strong they are |
| `yt_top_url` | the strongest competitor. Watch it: if it's weak, there's still room |
| `yt_newest_long_year` | when the topic was last covered |

## Quota

The default YouTube quota is 10,000 units/day. One topic costs ~101 units (search + video details), so **~88 topics per day**. `daily_unit_budget` keeps a safety margin.

## Tests

```bash
pip install pytest
pytest
```

The tests run fully offline against fake Wikipedia/YouTube responses.

## Limitations

- The score is a filter, not a decision. Watch the top competitors yourself before committing.
- Topics without an English title are searched on YouTube by their original title, which can under-count competition. Double-check with a few English searches.
- `list_page` seeds are noisy because they take every link on the page. High competition usually pushes the noise down.

## License

MIT
