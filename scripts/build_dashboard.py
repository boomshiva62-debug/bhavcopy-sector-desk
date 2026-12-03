# Dashboard JSON is produced by update.py; retained as a separate workflow hook.
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
required = [ROOT/"data/dashboard/stocks.json", ROOT/"data/dashboard/sectors.json", ROOT/"data/dashboard/meta.json"]
missing = [str(p) for p in required if not p.exists()]
if missing:
    raise SystemExit("Missing dashboard data: " + ", ".join(missing))
print("Dashboard data ready.")
