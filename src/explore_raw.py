"""Step 2: look at the newest raw file before designing tables."""

import json
from pathlib import Path

import pandas as pd

RAW_DIR = Path("data/raw")


def latest_raw_file() -> Path:
    files = sorted(RAW_DIR.glob("*/*.json"))

    if not files:
        raise SystemExit(
            "No raw files yet. Run src/ingest.py first."
        )

    return files[-1]




def main() -> None:
    path = latest_raw_file()

    data = json.loads(path.read_text(encoding="utf-8"))

    df = pd.DataFrame(data["records"])

    print(f"File: {path}")
    print(f"Rows: {len(df)} | Columns: {list(df.columns)}")
    print("\nReadings per pollutant:")
    print(df["pollutant_id"].value_counts())

    print("\nStations per state (top 10):")
    print(df.groupby("state")["station"].nunique().sort_values(ascending=False).head(10))

    print("\nCoimbatore rows:")
    print(df[df["city"].str.contains("Coimbatore", case=False, na=False)].head(10))

    print("\n'NA' text values per column:")
    print((df == "NA").sum())
if __name__ == "__main__":
    main()
