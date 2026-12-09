# AIM Pitch Library (AIM 4330, Project 3)

A web app (hosted for the club, or run on a laptop) that stores AIM stock pitches and PM revisits, holds the thesis, growth drivers, risks, catalysts,
price target, KPIs and comps for each, and shows each stock's current "episode" (performance since the pitch vs. its
fund benchmark, key numbers, recent results, news) from Yahoo Finance.

**No API key and no shared AI account.** The AI reading happens in each student's own chatbot (ChatGPT, Claude,
Gemini, Copilot, free or paid): they paste the library's standard prompt together with the pitch files, and upload the
JSON reply (the "AI pitch file") next to the original documents. The library checks the file and explains any problem
field by field. Prompts live in `prompts/` and on the app's **AI prompts** page.

The **KPI tracking report** is one button on the KPI report page: it takes every stock whose latest pitch was
added, lists each growth driver and risk with the KPIs that track them (current value from Yahoo where measurable),
searches Google News and Yahoo Finance for news on each KPI, and builds a PDF (optionally emailed). The PDF is the
short version: a front page with the company events worth a look (deals, offerings, guidance, results, rating and
management changes, sorted by rules in `pitchlib/digest.py`), a one-line scoreboard per stock (price move vs. its
benchmark, latest SEC filing, events, KPI readings), then a compact note per stock. The long version with every
filing quote and headline is a separate "Full detail" download. An optional
step adds supports/challenges flags: copy the news pack into any chatbot with the report prompt and upload the reply.

## What you need

1. **Python 3.10 or newer** (python.org; on Windows tick "Add Python to PATH" during install).
2. Internet access (Yahoo Finance).

## Run it

1. Copy the `app` folder to your computer.
2. Start it:
   - **Windows:** double-click `run_windows.bat`
   - **Mac:** open Terminal in the folder and run `./run_mac_linux.sh`

   The first start installs the packages (a couple of minutes). Your browser then opens
   http://localhost:8501. To stop it, close the terminal window (or press Ctrl+C).

Manual alternative: `pip install -r requirements.txt` then `streamlit run app.py`.

Everything you upload is stored in `app/data/` (a SQLite database plus the original files). Back up that folder
to keep the library; delete it to start over. Keep it out of GitHub (it is in `.gitignore`), since pitches are AIM data.

## Host it for the club (free, permanent)

The hosted library runs on **Streamlit Community Cloud** (free) from this GitHub repository and saves everything
(the library database, original files, report PDFs and daily backups) in a private **Supabase Storage** bucket
(free plan: 1 GB of files, 50 MB per file). No paid API key, no credit card. Set every account up under a club email,
with the faculty advisor as a second owner, so nothing depends on one student.

1. **Supabase.** At supabase.com create a project (any name, e.g. `aim-pitch-library`). In *Project Settings >
   API Keys* copy the **Project URL** and a **secret key** (`sb_secret_...`; the legacy `service_role` key also
   works). Keep the secret key private: it gives full access to the stored pitches. The app creates its storage
   bucket (`pitchlib`, private) on first start.
2. **Deploy.** At https://share.streamlit.io sign in with the GitHub account that owns this repository, click
   *Create app* > *Deploy a public app from GitHub*, pick this repo, branch `main`, main file `app.py`.
   Under *Advanced settings* choose Python 3.12 and paste the secrets below (or add them later in the app's
   *Settings > Secrets*):
   ```toml
   SUPABASE_URL = "https://YOUR-PROJECT.supabase.co"
   SUPABASE_KEY = "sb_secret_..."
   EDITOR_CODE = "choose-a-code-for-editors"
   # Optional, to email the weekly report from the club Gmail (needs 2-step verification + an app password):
   SMTP_USER = "club-address@gmail.com"
   SMTP_PASSWORD = "the 16-letter app password"
   REPORT_TO = "pm1@school.edu, pm2@school.edu"
   ```
3. **Make it private.** In the app's *Settings > Sharing*, set who can view it and invite members by email
   (they sign in with Google or an emailed link). Everyone invited can search and read; only people who type the
   **editor code** in the sidebar can upload, edit KPIs, or make and send reports. Every change is logged with
   the editor's name on the **Activity** page.
4. **Daily backup + keep-awake.** In GitHub: *Settings > Secrets and variables > Actions > New repository secret*,
   add `SUPABASE_URL` and `SUPABASE_KEY` (same values). The workflow in `.github/workflows/daily.yml` then runs every
   morning: it reads the library (so Supabase never pauses the free project for inactivity), saves a dated copy
   under `backups/`, and removes daily copies older than 30 days (the 1st of each month is kept). Run it once by
   hand from the *Actions* tab to check it works.

**How the saving works.** On start the app downloads the library database from Supabase; after every page action
that changed something it uploads it again, plus one dated backup per day. If Supabase can't be reached at start,
the app stops with a message instead of starting empty, so it can never overwrite the real library.
The app sleeps after 12 hours without visitors; the first visitor clicks the wake-up button and waits about a minute.

**Restore a backup.** In Supabase *Storage > pitchlib > backups*, download the copy you want, then upload it over
`db/pitchlib.db.gz` (same name, replace) and reboot the app (*Manage app > Reboot*).

**Yearly handover.** Add the new editors to the app's viewer list and give them the editor code; change the editor
code and the club passwords when officers leave; check the Actions tab shows the daily job succeeding.

**Running on a laptop instead** (no Supabase settings): everything is stored in `app/data/` as before, and anyone
using the app can edit. Back up that folder to keep the library.

## Using it

**Make the AI pitch file** (each pitch or revisit, about 5 minutes):
1. Open the **AI prompts** page and copy the *New pitch* or *PM revisit* prompt (or download it as .txt).
2. In your own chatbot, start a new chat, attach the write-up, model and deck, and paste the prompt.
3. Save the reply: download the `.json` file if the chatbot offers one, or copy its code block into a text file.
4. Upload it with the pitch (or later on the stock page, *Pitch details* tab). *AI prompts > Check a file* checks one
   without saving.

The format is one JSON object (`"format": "aim-pitch-v1"`). The reader accepts the whole chat reply (text around the
code block is ignored) and quietly fixes curly quotes and trailing commas. It **rejects** the file, with a message naming
the field, if: it is for another ticker or the wrong type (pitch vs. revisit), the JSON is cut off, the summary is
missing, a price is not a number, a date can't be read, a KPI's direction isn't up/down/stable, a KPI names a paid source
(FactSet, Bloomberg, LSEG...), or the example text from the prompt was left in. It **warns** (and imports) when the
price target is missing, a quote isn't found word for word in the uploaded documents, a KPI source isn't a recognized
free source, or the chatbot says it couldn't read one of the files (often the Excel model: save it as PDF and rerun).
The vote (*Added: Yes/No*) and portfolio always come from the upload form, never from the AI file.

**Upload a pitch** (sidebar): choose *New pitch* or *Revisit by the PM team*, type the ticker in Yahoo format
(`AAPL`, `7203.T`, `SAP.DE`, `NESN.SW`), and the company name, sector and industry fill in. Pick the portfolio,
set *Added: Yes / No*, optionally the date (otherwise it comes from the AI pitch file), drop in the write-up,
model and deck in any mix of PDF, DOCX, XLSX and PPTX, and add the AI pitch file (optional at this point).

**Bulk upload**: three ways in, all ending in an editable table you check before importing:
- loose files or `.zip` archives (folders inside a zip are kept),
- a whole folder via the browser's folder picker,
- a folder path on your computer (best for large histories, no size limit).

The ticker is read from the file name or the nearest folder name, and the date from any `YYYY-MM-DD` in the path,
so a layout like `AIM History/NVDA/2024-03-15/writeup.pdf` fills in by itself. Anything with "revisit" in the
path is marked as a revisit. Fix blanks or wrong guesses in the table. With the merge option on (default), files that
match an existing pitch (same ticker, type and date) are **added to it** instead of creating a duplicate, so you
can re-run bulk upload whenever you find more material. AI pitch files (`.json`) can go in the same batch or zip; each
is matched to its pitch by ticker, type and date. *Library* also imports many AI pitch files at once.

**Bulk AI pitch files**: *AI prompts > Many pitches (bulk)* (also on the Bulk upload page) has one prompt for a whole
.zip or several pitches' files. The chatbot groups the files by ticker and date and replies with one `bulk_aim.json`
(format `aim-bulk-v1`, one entry per pitch or revisit). Put that file in the same bulk upload as the documents, or import
it later on the Library page; each entry is matched to its pitch by ticker, type and date. About 3 to 5 pitches per chat
works best; if the reply lists groups under `not_done`, ask the chatbot to continue and import that reply too.

**Add new info later**: on any stock page, each pitch and revisit has *➕ Add files*, which takes files or a zip, and
*Replace the AI pitch file* (rerun the prompt with all files if the new material changes the thesis). Pitch details can
also be corrected by hand.

**Search**: by ticker, company name, sector, industry or any keyword or theme (`pricing power`, `"AI buildout"`).
All matching pitches are listed, most relevant first (exact ticker, then matches in company, sector and
industry, then in the summary and drivers/risks, then in the full document text).

**Library** (editors see extra tabs):
- *Stocks*: every stock with a *Missing information* column and a toggle to show only stocks with blanks (company
  name, sector, industry, or on the latest original pitch the date, portfolio, price target, recommendation, analysts,
  summary, documents or AI pitch file). A vote of *Unknown* is a valid answer and is **not** counted as missing.
  Search has the same *Missing information* filter.
- *Bulk edit pitches*: filter, select rows (shift-click for a range, header box for all shown), then set one field
  for all of them, or edit cells one by one. **Delete selected** removes all selected pitches/revisits at once (files,
  drivers, risks and KPIs too) after you type `DELETE` to confirm; by default a stock left with no pitches is removed
  as well. Each deletion is logged under Activity.
- *Auto-fill missing info*: suggests blank company details, dates, portfolios, price targets and recommendations from
  Yahoo, the SEC and the write-ups; nothing is saved until you tick and save. Votes are never guessed.

**Trends > How the stocks did: added vs. not added**: turn on *Show performance* to compare the stocks the fund
added with the ones it turned down. Each pitch is measured from its pitch date (total return) and against its
portfolio's benchmark (IWM, ACWX...) over the same days; each group is an equal-weighted blend. Three views: the first
12 months after each pitch (pitches at least a year old; the fairest comparison), since pitch to today, and annualized
since pitch. Vote unknown is shown separately. It follows the Trends portfolio view and period filter. Prices come
from Yahoo in one download, cached for 6 hours; delisted tickers show "no price data".

**Duplicate checks**: uploads check the library before adding anything.
- *Same company, another ticker*: a ticker that isn't in the library but looks like one that is (`BRK-B` vs `BRK.B`,
  `NESN` vs `NESN.SW`, or the same company name) gets a warning, with a button on the upload page to use the existing
  ticker. Bulk upload and combined write-ups show the same warning before you import.
- *Same pitch again* (same ticker, type and date): the upload page asks whether to add the files to the existing pitch
  or save a separate one; bulk upload adds to it when the merge box is ticked (default); combined write-ups always add
  to it; *Record an earlier pitch* refuses a date that already exists.
- When an upload goes into an existing pitch, it **fills in that pitch's blank fields** (portfolio, vote, analysts,
  recommendation, price target, summary, and drivers/risks/KPIs if it has none). Values already there are kept, and
  any the upload disagrees with are listed so you can fix them by hand.
- *Library > Possible duplicates* finds the ones already in the library: merge two tickers of the same company, or
  combine copies of the same pitch into one (files move over, blanks are filled, the copies are deleted).

**Stock page** tabs:
- *Episode (now)*: return since the original pitch date, on its own and vs. the benchmark (ACWX for International,
  IWM for Small Cap; add more portfolios in Settings), upside to the pitch price target, key numbers, the last
  5 quarters of results, current values of the thesis KPIs, and recent news.
- *Pitch details*: dates, analysts, recommendation, price target, Added, portfolio, sector/industry,
  executive summary of the thesis, catalysts (each cited to file and page/slide).
- *Drivers, risks & KPIs*: 3 to 5 of each with a word-for-word quote and its location. A ✅ means the quote was
  found in the source text; ⚠️ means it wasn't, so check it. Each has 2 to 3 KPIs with source and "good if" direction.
  **Edit or add KPIs**: a KPI is saved only after a measurability check: if mapped to a Yahoo metric it must return a
  live value; otherwise its data source must be a recognized free one (filings, earnings releases, IR site, FRED, news).
- *Original documents* (download), *Revisits*, and *Peers* (the model's comps table first, then Yahoo
  same-industry names; anything already in the library gets an Open button).

## How it works

| File | Role |
|---|---|
| `app.py` | Streamlit UI (all pages) |
| `pitchlib/parsing.py` | Reads PDF, DOCX, XLSX, PPTX into text tagged with file and page/slide/sheet |
| `prompts/` | The two student prompts (pitch and PM revisit). Edit them here; the app shows them as written |
| `pitchlib/aifile.py` | Reads and checks AI pitch files (forgiving parse, strict validation, quote verification) |
| `pitchlib/extract.py` | Measurability check for hand-edited KPIs (Yahoo metric or named free source) |
| `pitchlib/market.py` | Yahoo Finance (yfinance): profile, returns vs. benchmark, results, KPI metrics, peers, news |
| `pitchlib/search.py` | Relevance-ranked full-text search (SQLite FTS5, BM25 with field weights) |
| `pitchlib/ingest.py` | Upload pipeline, zip/folder handling, ticker/date guessing, merge into existing pitches |
| `pitchlib/db.py` | SQLite tables: stocks, pitches, documents, items (drivers/risks), kpis, comps, search index, audit, reports |
| `pitchlib/cloud.py` | Supabase Storage: download/upload the database, original files, daily backups |
| `pitchlib/report.py` | KPI report: news pack (Yahoo + Google News RSS), chatbot reply check, full PDF, email |
| `pitchlib/digest.py` | Short KPI report: headline rules (relevant / event / noise), scoreboard, the PDF PMs read |
| `scripts/daily_job.py` | Daily backup and keep-awake, run by `.github/workflows/daily.yml` |

If you change the prompt's format, change `pitchlib/aifile.py` (and the copy in the web version) to match.

## Known limitations (draft)

- Scanned PDFs (images only) are stored and downloadable but not read; there is no OCR.
- Word files have no page numbers, so citations there point to paragraph numbers (PARA n).
- Yahoo Finance is free but unofficial: some international tickers lack sector, results or industry peers,
  and it occasionally rate-limits. Data is cached for an hour.
- The price target upside assumes the target is in the stock's trading currency.
- Returns use Yahoo adjusted closes (approximately total return).
- Editing is protected by one shared editor code (plus Streamlit's viewer list), not individual accounts.
- The hosted library is one database file saved after each change. Fine for a club's handful of editors; two
  people saving at the same second is handled, but a very large history (well over 1 GB of originals) needs the
  bigger storage described in the deployment plan.
- Files over 50 MB can't be stored on the Supabase free plan; save big decks as PDF or compress them.
- Output quality depends on the student's chatbot. Some free tiers can't open Excel files or limit uploads; the file
  lists what the AI couldn't read, and quotes are checked against the documents.
- The KPI report's news comes from free headline feeds (Yahoo Finance, Google News); paywalled articles are
  judged from the headline. The summary quality depends on the chatbot used.
