# Official NSE NIFTY 50 EOD input

1. Open https://www.niftyindices.com/reports/historical-data
2. Choose **Historical Index Data**, select **NIFTY 50**, and choose the desired date range through the latest completed trading session.
3. Submit and download the CSV export.
4. Add the downloaded file to this folder with the exact filename **nifty50_historical.csv**.
5. Run **Actions → NIFTY Quant · Daily Update → Run workflow**.

Required columns: Date, Open, High, Low, Close. Additional columns are ignored.

This workflow intentionally processes a user-downloaded official CSV. It does not scrape the public website or call undocumented endpoints. Follow the NSE/NSE Indices data terms for permitted use.
