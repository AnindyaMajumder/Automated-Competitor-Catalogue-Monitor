# Automated Competitor Catalogue Monitor

A weekly, automated replacement for copying competitor product data into a spreadsheet by hand.
It collects every product from [books.toscrape.com](https://books.toscrape.com), cleans and
validates the data, uses AI to fix vague categories, and reports new products, removed products
and price changes.

```
crawl  ─►  validate  ─►  classify (AI)  ─►  monitor  ─►  weekly report
1,000      proves the      Gemini labels      compares       GitHub run page
products   data complete   vague categories   with last week + dated CSVs
```

## Results at a glance

| Measure | Result |
|---|---|
| Products collected | 1,000 of 1,000 (site total), all 50 category counts match the site |
| Crawl | 1,100 requests, 0 errors, capped at 10 requests/second (~2 min) |
| Products in vague categories | 219 (152 "Default", 67 "Add a comment"), all 219 given an AI category |
| AI accuracy, strict test | 60% exact match on 100 books with known categories (gate: 55%) |
| AI accuracy, review of 11 labels | 10 of 11 correct (90.9%) |
| Change detection demo | exactly 3 new, 2 removed, 5 price changes flagged on an edited copy |
| Tests | 110 (100 offline, 9 call the real Gemini API, 1 checks the live site) |

## Engineering decisions

| Stage | Decision | Reason |
|---|---|---|
| Extract | **Scrapy**; visit all 1,000 product pages via the 50 listing pages | Built-in politeness (rate limits, retries, robots.txt). Stock, description and UPC exist only on product pages. |
| Extract | Max 10 requests/s (8 parallel, 0.1 s minimum gap) | Without the gap, GitHub's runners reached ~70 requests/s. |
| Extract | **UPC** as the product key | The site's stable ID; titles and URLs can change. |
| Validate | Strict **pydantic** model, prices as exact decimals | One definition checks every row; unexpected data fails loudly; no false price changes from float rounding. |
| Validate | Missing description → empty, row kept; missing UPC, title or price → rejected | 2 real books have no description; a row without identity or price is unusable. |
| Validate | Completeness proven, else the run stops | Row count = site total, all 50 category counts match, 0 rejects, 0 conflicting duplicates. Counts are read separately from the crawl path, so a missed page cannot hide. |
| AI | **Gemini** free tier; answers limited to the site's 48 categories by a JSON schema | $0 and repeatable; the model cannot invent labels. |
| AI | Confidence High / Medium / Low plus a one-line reason | Self-reported percentages are poorly calibrated; the reason makes each label checkable. |
| AI | Temperature 0, fixed seed; fallback model when the primary is overloaded or its daily quota is used up | Repeatable answers; the free tier is often congested and caps the primary at 20 requests a day. |
| AI | Labels cached by UPC; original category kept, AI columns added | Weekly runs label only new books (relabelled if the prompt or model changes); nothing is overwritten. |
| Automate | **GitHub Actions**, weekly cron | Runs on GitHub's servers for free, no laptop needed. |
| Automate | Dated snapshot and change CSV per run, compared by UPC | The folder is the history. |
| Automate | Live-site parse check before each run | A layout change stops the run before wrong data is written. |
| Automate | Actions pinned to commit hashes | A changed third-party action cannot touch the API key. |
| Quality | **uv** lock file, **pytest**, **ruff**; `config.yml` validated at start-up | Same versions locally and in CI; a mistyped setting fails instead of being ignored. |
| Quality | AI tests call the real Gemini API | Proves the real model accepts the schema. |

**AI accuracy.** On 100 books with known categories (hidden from the model), 60% match the site exactly;
`catalogue eval` fails below 55%. This is a lower bound, since the site's categories overlap and some are
wrong. In a rubric review of 11 labels, 10 were correct; the one error was the only Low-confidence label.

## Where things are

```
config.yml               all tunable settings
src/catalogue/
  extract/               1. Extract: Scrapy spider and crawl settings
  clean.py               2. Clean and validate: Book model, completeness checks
  ai.py                  3. Apply AI: Gemini classification
  ai_eval.py             3. Apply AI: accuracy test and review sheet
  monitor.py             4. Automate: weekly comparison, change demo, run report
  pipeline.py            runs the stages in order; cli.py is the command line
tests/                   unit, real-Gemini and live-site tests
data/                    deliverables
  snapshots/             weekly full dataset
  changes/               weekly change reports
staging/                 pipeline internals
  books.jsonl, expected.json, catalogue.csv, validation_report.json   stage handoff files
  ai/                    AI label cache, accuracy results, review sheet
  demo_changes.csv       change report of the edited-copy demo (created by `demo`)
.github/workflows/       ci.yml (tests on every push), scheduled-run.yml (every 7 days by default)
```

`staging/` holds the files each stage hands to the next (`books.jsonl` and `expected.json` from the
crawl, `catalogue.csv`, `validation_report.json`). They keep fixed names and are overwritten and
committed every week, so git history is their archive. Only `logs/` is not committed; each weekly
run keeps it for 90 days as a downloadable artifact.

## Running it

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                          # install
cp .env.example .env                             # then set GEMINI_API_KEY (free key from Google AI Studio)

uv run python -m catalogue run                   # full pipeline: crawl, validate, classify, monitor
uv run python -m catalogue summary               # this week's report as Markdown
```

Individual stages:

| Command | Does |
|---|---|
| `crawl [--dev]` | Collect all products into `staging/books.jsonl` (`--dev` caches pages on disk) |
| `validate` | Clean the newest crawl and prove it is complete |
| `classify` | Give vague-category books an AI category (cached books are skipped) |
| `monitor` | Save this week's snapshot and list changes since last week |
| `eval` | Measure AI accuracy on the 100-book test set and apply the 55% gate |
| `review [--score]` | Create the review sheet, or score it once verdicts are filled in |
| `demo` | Demonstrate change detection on an edited copy of the data |

Tests:

```bash
uv run pytest                     # all tests except the live-site check (needs GEMINI_API_KEY)
uv run pytest -m "not gemini and not live"   # offline tests only, under 1 second
uv run pytest -m live             # check the live site still parses
```

## Weekly automation

- **When:** every 7 days, at 06:00 UTC (the cron line in `scheduled-run.yml`; change it there), or on demand: GitHub → *Actions* → *Scheduled catalogue run* → *Run workflow*.
- **Where to read results:** open the latest run of *Scheduled catalogue run*. The page shows the week's counts, the completeness checks and a table of all changes, with a link to the full dataset.
- **If it fails:** GitHub emails the repository owner. Nothing is committed from a failed run.

## Data dictionary

`data/snapshots/YYYY-MM-DD.csv`: one row per product.

| Column | Meaning |
|---|---|
| `upc` | Product ID on the site (unique) |
| `title` | Book title |
| `price` | Price in GBP, number with 2 decimals |
| `rating` | Star rating, 1–5 |
| `category` | Category exactly as shown on the site |
| `stock` | Units in stock |
| `description` | Product description (empty for 2 books) |
| `url` | Product page |
| `scraped_at` | Collection time (UTC) |
| `ai_category` | AI-assigned category (vague-category books only) |
| `ai_confidence` | High, Medium or Low |
| `ai_reason` | One-line reason for the AI category |
| `category_final` | Category to use: `ai_category` if present, otherwise `category` |

`data/changes/YYYY-MM-DD.csv`: one row per change since the previous snapshot.

| Column | Meaning |
|---|---|
| `change_type` | `new`, `removed` or `price_changed` |
| `old_price`, `new_price` | GBP; empty where not applicable |
| `change_gbp`, `change_pct` | Price difference in GBP and percent (price changes only) |
| `upc`, `title`, `category_final`, `url` | As in the snapshot |

## AI use

Code written with AI assistance in Antigravity (free tier). Categories are labelled by Gemini through a free Google AI Studio API key.

## Limitations

- **One site.** The parser matches this site's page layout; the weekly live check detects layout changes but does not adapt to them.
- **Free AI tier.** The primary model is often overloaded, so most labels come from the fallback model. Accuracy is measured on the models actually used.
- **Strict accuracy is a lower bound.** The site's own categories overlap and contain errors.
- **Static site.** Real week-to-week changes never occur here; detection is demonstrated on an edited copy.
- **Repository growth.** Each weekly snapshot adds ~1.3 MB.
- **Inactive repositories.** GitHub pauses scheduled workflows after 60 days without commits; the weekly data commit prevents this.
