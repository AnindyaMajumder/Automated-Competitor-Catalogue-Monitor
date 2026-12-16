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
| AI accuracy, strict test | 64% exact match on 100 books with known categories (gate: 55%) |
| AI accuracy, review of 11 labels | 10 of 11 correct (90.9%) |
| Change detection demo | exactly 3 new, 2 removed, 5 price changes flagged on an edited copy |
| Tests | 105 (97 offline, 7 call the real Gemini API, 1 checks the live site) |

## Engineering decisions

Each decision states the choice and the reason for it.

### Extract

| Decision | Reason |
|---|---|
| **Scrapy** crawler | Built-in politeness controls (concurrency, delay, AutoThrottle, retries, robots.txt) and feed export, instead of hand-written request loops. |
| Visit every product page (1,000) plus the 50 listing pages | Stock quantity, description, category and UPC exist only on the product page. |
| **UPC** as the product key | The site's own unique ID. Titles and URLs can change; the UPC does not, so week-to-week matching stays correct. |
| Crawl path independent of the completeness check | Books are found through the 50 catalogue pages; expected counts are read separately from each category page. A missed page cannot hide itself. |
| Rate cap: 8 parallel requests, minimum 0.1 s gap | The gap caps the crawl at 10 requests/second on any network. Without it, GitHub's fast network reached ~70 requests/second, which is not a reasonable rate. |
| Raw output saved unchanged (`staging/books.jsonl`) | Cleaning rules can be fixed and re-run without crawling again; git history keeps every week's crawl. |

### Clean and validate

| Decision | Reason |
|---|---|
| **pydantic** model, strict mode | Every row is converted and checked by one definition. Unknown fields or unexpected text fail loudly instead of becoming wrong data. |
| Price stored as an exact decimal | `51.77` is stored exactly, so price-change detection never fires on floating-point noise. |
| Rating stored as 1–5, stock as a whole number | "Three" becomes 3; "In stock (22 available)" becomes 22. |
| Missing description → empty, row kept | 2 books have no description. They are real products, so they stay, and the gap is counted in the report. |
| Missing UPC, title or price → row rejected and reported | A row without identity or price is unusable. Rejections fail the completeness check. |
| Duplicates collapsed by UPC | Copies with conflicting data are flagged instead of silently merged. |
| Descriptions de-duplicated and normalised | The site prints a ~375-character preview before over 900 of the 998 descriptions, plus hidden characters. Both are removed. |
| Completeness proven by 4 checks | Row count = site total; every category count = the site's stated count; 0 rejected rows; 0 conflicting duplicates. Any failure stops the run. |

### Apply AI

| Decision | Reason |
|---|---|
| **Google Gemini** (free tier) via the official `google-genai` SDK | Free, callable from code, so the step is repeatable every week. |
| Closed list of categories, enforced by a JSON schema | The model can only answer with one of the site's 48 real categories, so it cannot invent labels. |
| Confidence as High / Medium / Low with a one-line reason | Percentages self-reported by a language model look precise but are poorly calibrated; three bands are easier to act on. The reason makes every label checkable. |
| Batches of 20, temperature 0 and a fixed seed, paced to the free-tier limit | Fewer requests, repeatable answers, and the run stays within free-tier limits. Sampling, thinking level, backoff and retry rounds are tunable in `config.yml`. |
| Primary model `gemini-3.8-flash`, fallback `gemini-3.5-flash-lite` | On overload the run switches to the fallback for the rest of the run. Every label records which model produced it. |
| Labels cached by UPC (`staging/ai/ai_cache.json`) | Weekly runs only label new books: stable results, minimal API use. Labels are redone automatically when the prompt or model changes. |
| Original category kept; AI columns added | Nothing is overwritten. `category_final` = AI category for vague books, the original otherwise. |

**How accuracy is measured**

1. **Strict test (gold set):** 100 books whose real category is known are classified with the category hidden. 64% match the site's label exactly. This is a lower bound: the site's categories overlap ("Historical" vs "Historical Fiction", "History" vs "Biography"), and several site labels are themselves wrong. `catalogue eval` fails below 55%; run it after any prompt or model change.
2. **Review of 11 labels:** a sample across confidence levels (5 High, 5 Medium, 1 Low) checked against a written rubric, manually: 10 of 11 correct. The one error was the only Low-confidence label, which shows the confidence levels carry real signal.

### Automate

| Decision | Reason |
|---|---|
| **GitHub Actions**, private repository | Runs every Monday 06:00 UTC on GitHub's servers, independent of any laptop or operating system. Free within the plan's limits. |
| Weekly snapshot saved as a dated CSV | `data/snapshots/YYYY-MM-DD.csv` is the full dataset for that week; the folder is the history. |
| Changes compared by UPC with exact prices | New = only this week; removed = only last week; price change = same UPC, different price. |
| Change demo on an edited **copy** | The site never changes, so a seeded script deletes 3 rows, adds 2 marked fake rows and changes 5 prices in a copy. The run must report exactly 3/2/5. |
| Report on the GitHub run page | Each run shows the week's counts, completeness checks and a table of every change. |
| Site-drift check before each run | One live page must still parse; otherwise the run stops before producing wrong data. |
| Actions pinned to exact commit hashes | A changed or compromised third-party action cannot alter what runs with the API key. |

### Quality and maintenance

| Decision | Reason |
|---|---|
| **uv** with a lock file | Identical package versions locally and in CI. |
| All settings in `config.yml`, validated at start-up | One place to tune; a mistyped key stops the program instead of being ignored. |
| Secrets only in environment / `.env` (git-ignored) / GitHub secret | The API key never enters the code or history. |
| **pytest**, **ruff** | Every stage is tested; style and lint are enforced in CI. |
| AI tests call the real Gemini API | Tests prove the real model accepts the schema and returns valid labels. |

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
  demo_changes.csv       change report of the edited-copy demo
.github/workflows/       ci.yml (tests on every push), scheduled-run.yml (Mondays by default)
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

- **When:** every Monday 06:00 UTC (the cron line in `scheduled-run.yml`; change it there), or on demand: GitHub → *Actions* → *Scheduled catalogue run* → *Run workflow*.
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
| other columns | As in the snapshot |

## Limitations

- **One site.** The parser matches this site's page layout; the weekly live check detects layout changes but does not adapt to them.
- **Free AI tier.** The primary model is often overloaded, so most labels come from the fallback model. Accuracy is measured on the models actually used.
- **Strict accuracy is a lower bound.** The site's own categories overlap and contain errors.
- **Static site.** Real week-to-week changes never occur here; detection is demonstrated on an edited copy.
- **Repository growth.** Each weekly snapshot adds ~1.3 MB.
- **Inactive repositories.** GitHub pauses scheduled workflows after 60 days without commits; the weekly data commit prevents this.
