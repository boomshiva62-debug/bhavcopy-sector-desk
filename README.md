# Market Intelligence

An Indian equities end-of-day (EOD) market intelligence dashboard, hosted on GitHub Pages and powered by NSE cash-market Bhavcopy files.

## What it does
- Downloads NSE CM UDiFF Bhavcopy (OHLC, volume, ISIN) and the full security Bhavcopy (delivery quantity / delivery % where published).
- Maintains daily processed CSV history in the repository.
- Calculates stock returns, moving averages, 52-week highs/lows, relative volume, sector strength and market breadth.
- Runs a transparent EOD breakout/pullback scan and a simple forward-return backtest.
- Publishes JSON files for a static GitHub Pages dashboard.

> This is an analytical/research tool, not investment advice. Signals are rule-based and are not recommendations. NSE access, formats, availability and redistribution terms can change. Review NSE's current data terms before publishing.

## NIFTY Quant swing dashboard

The `nifty-quant.html` page adds a 14-model NIFTY 50 daily swing dashboard. `scripts/build_nifty_quant.py` reads the official NSE Indices Historical Data CSV export from `data/raw/nifty50_historical.csv` and publishes `data/dashboard/nifty_quant.json`. Nine price/statistical models are calculated when data is sufficient; VWAP, option Greeks, dealer gamma, put/call OI and Kelly sizing remain explicitly pending until the required volume, verified options-chain or out-of-sample strategy data is connected. The page is research-only, does not place orders, and distinguishes historical up-day frequency / Monte Carlo terminal probabilities from calibrated trade-win probabilities. Download NIFTY 50 daily OHLC CSV from https://www.niftyindices.com/reports/historical-data and add it as `data/raw/nifty50_historical.csv`; then run `python scripts/build_nifty_quant.py` or the **NIFTY Quant · Daily Update** workflow. The scheduled workflow skips calculation until that official CSV is present.

## Quick start
1. Create a new **public** GitHub repository (or private repo if you will not use GitHub Pages publicly).
2. Upload this project to the repository root.
3. In GitHub: **Settings → Pages → Build and deployment → Deploy from a branch → `main` → `/ (root)`**.
4. In **Settings → Actions → General**, allow workflow write permissions (the workflow commits processed data).
5. In **Settings → Secrets and variables → Actions → Variables**, optionally set:
   - `HISTORY_DAYS`: backfill horizon, default `420`
   - `MAX_BACKFILL_DAYS_PER_RUN`: maximum calendar days processed per run, default `20`
6. Run **Actions → Market Intelligence · Daily EOD Update → Run workflow** once. The first run backfills the configured history in batches. Re-run until `data/processed/daily.csv` contains the desired period.
7. Open the GitHub Pages URL for **Market Intelligence**.

## Data source / file formats
The downloader uses NSE archive paths:
- UDiFF CM Bhavcopy: `https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_YYYYMMDD_F_0000.csv.zip`
- Full Bhavcopy + delivery: `https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_DDMMYYYY.csv`

The full file is used when available; the UDiFF archive is the price/volume fallback. Non-trading days are skipped. NSE may rate-limit or change archive access; the workflow retries and logs missing days rather than fabricating data.

## Sector and industry classification
Bhavcopy does not provide sector classification. `scripts/build_sector_master.py` now supplements the EQ universe with the **Industry** label published in available NSE index constituent files (including broad-market and size-segment indices). Source observations are written to `data/nse_index_industry_sources.csv`; their provenance is recorded in `data/sector_map.csv`.

Important distinctions:
- An NSE index constituent **Industry** label is not the same as the complete four-level NSE Indices hierarchy (Macro-economic Sector → Sector → Industry → Basic Industry).
- The constituent-file `Industry` field is not guaranteed to represent the same level for every label. Exact matches to reviewed NSE Indices taxonomy **Sector** names are stored at Sector level (with the corresponding macro-economic parent); other labels remain partial industry observations.
- This is a transparent level-matching crosswalk, not a company-by-company NSE Indices classification feed. It does not infer missing Industry or Basic Industry values.
- Existing manually maintained sector mappings are preserved. Symbols with no usable source label remain **Unclassified**; conflicting source labels are marked for review.
- The dashboard reports sector coverage separately from industry-label coverage. Industry-only rows do not enter sector-strength rankings.
- For full four-level coverage, maintain reviewed mappings from an authoritative, licensed NSE Indices classification source. Do not infer sectors from ticker names or company names.

## Backtesting methodology
The included baseline strategy is deliberately simple and auditable:
- Signal: close crosses above the prior 20-session high, close above 50-day SMA, and volume is at least 1.5× its 20-session average.
- Entry: next trading session's open.
- Exit: close after 5, 10 and 20 sessions.
- No transaction costs, slippage, taxes, market impact or survivorship-bias correction are modelled.
- Signals are generated using end-of-day information; no same-day close execution is assumed.
- Results are descriptive historical simulations, not forecasts.

## Local run
Python 3.11+:
```bash
pip install -r requirements.txt
python scripts/update.py --mode latest
python scripts/build_dashboard.py
```
For a bounded backfill:
```bash
python scripts/update.py --mode backfill --days 420 --max-days 20
```

## Repository layout
```text
.
├── .github/workflows/daily.yml
├── data/
│   ├── raw/                 # downloaded daily files (git-ignored)
│   ├── processed/daily.csv  # normalized daily history
│   ├── sector_map.csv
│   └── dashboard/           # JSON consumed by Pages
├── scripts/
│   ├── nse.py
│   ├── pipeline.py
│   ├── analytics.py
│   ├── update.py
│   └── build_dashboard.py
├── site/
│   ├── index.html
│   └── assets/{app.js,style.css}
└── requirements.txt
```

## Important
- GitHub Actions scheduled runs use UTC and may be delayed. The workflow is scheduled for weekdays after the NSE close; it also has a manual trigger.
- GitHub repositories have storage / bandwidth limits. For longer histories or large universes, consider Git LFS or object storage instead of committing every raw file.
- The workflow only commits normalized data and dashboard JSON; raw archives are temporary.
- The dashboard is static. It does not provide real-time prices or broker integration.

## Market Intelligence industry leadership methodology
The **Industry Leadership Board** is an additional, transparent 0–100 model calculated from the NSE EOD history. It does not replace the existing sector radar, stock radar, or backtest.

- **P — Participation (30%)**: percentage of industry constituents with a positive 5-session return and a close above SMA20.
- **H — Near highs (20%)**: percentage of constituents within 10% of their rolling 252-session high.
- **T — Thrust (25%)**: percentage with at least two positive sessions accompanied by relative volume of at least 1.5× the 20-session average during the last five sessions.
- **M — Money flow (25%)**: percentage with positive 20-session Chaikin Money Flow (CMF), a price/volume accumulation-distribution proxy.
- **Composite**: weighted average of available P/H/T/M components, with weights renormalized when a component lacks sufficient history.

Classification rules:
- **Leader**: composite >=75, P >=60, and 21-session composite change > -5 points (or no comparison yet).
- **Emerging**: composite >=60 and 21-session composite improvement >=3 points or P improvement >=5 points.
- **Fading**: 21-session composite deterioration >=7 points or P deterioration >=10 points.
- **Neutral**: composite >=45 when no earlier rule applies.
- **Lagging**: composite <45.

Industry scores use the INDUSTRY field in the reviewed security classification map. Constituent count and data availability are displayed so narrow or incomplete groups can be interpreted cautiously. CMF is not actual institutional cash-flow data; these are descriptive EOD breadth measures, not investment recommendations.


## NIFTY Quant — official NSE EOD refresh

The NIFTY Quant builder reads the official NSE Indices Historical Data CSV at `data/raw/nifty50_historical.csv`. To refresh: download Historical Index Data for NIFTY 50 from https://www.niftyindices.com/reports/historical-data, select the desired date range through the latest completed session, export CSV, commit the file to that path, then run **Actions → NIFTY Quant · Daily Update → Run workflow**. This is intentionally a manual download/import: the public portal's terms do not authorise automated scraping, and this project does not call undocumented endpoints. The workflow processes only the supplied CSV and commits the generated snapshot. Options Greeks, dealer gamma and option-chain OI remain pending unless supported by an authorised source.
