from __future__ import annotations
from datetime import date, timedelta
from pathlib import Path
import pandas as pd
from nse import download_udiff, download_full, normalize

ROOT = Path(__file__).resolve().parents[1]
DAILY = ROOT / "data/processed/daily.csv"
RAW = ROOT / "data/raw"

def load_history() -> pd.DataFrame:
    if DAILY.exists():
        return pd.read_csv(DAILY, low_memory=False)
    return pd.DataFrame()

def fetch_day(day: date) -> pd.DataFrame:
    udiff = download_udiff(day)
    try:
        full = download_full(day)
    except Exception as exc:
        print(f"Full delivery file unavailable for {day}: {exc}")
        full = None
    return normalize(day, udiff, full)

def update_days(days: list[date]) -> tuple[int, list[str]]:
    existing = load_history()
    have = set(existing["date"].astype(str).unique()) if not existing.empty else set()
    new_frames, errors = [], []
    for day in days:
        key = day.isoformat()
        if key in have:
            continue
        try:
            df = fetch_day(day)
            if not df.empty:
                new_frames.append(df)
                print(f"Downloaded {key}: {len(df)} EQ rows")
            else:
                print(f"No eligible rows for {key}")
        except Exception as exc:
            errors.append(f"{key}: {exc}")
            print(f"Skipped {key}: {exc}")
    if new_frames:
        combined = pd.concat([existing, *new_frames], ignore_index=True) if not existing.empty else pd.concat(new_frames, ignore_index=True)
        combined["date"] = pd.to_datetime(combined["date"], errors="coerce").dt.strftime("%Y-%m-%d")
        combined = combined.drop_duplicates(["date","symbol"], keep="last").sort_values(["date","symbol"])
        DAILY.parent.mkdir(parents=True, exist_ok=True)
        combined.to_csv(DAILY, index=False)
        return sum(len(x) for x in new_frames), errors
    return 0, errors

def calendar_days(start: date, end: date) -> list[date]:
    return [d.date() for d in pd.date_range(start, end, freq="B")]
