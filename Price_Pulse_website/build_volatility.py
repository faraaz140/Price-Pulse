"""Compute a price-volatility indicator for every sneaker with enough
historical sales and store the result in a `volatility` table.

Schema notes
------------
The prompt references a `historical_sales (sneaker_id, sale_price, sale_date)`
table, but the actual SQLite DB shipped with Price Pulse stores sales in
a quoted `Order` table keyed by `Sneaker Name`. This script targets the
real schema — it groups by sneaker_name and writes both the name AND a
deterministic sneaker_id (1..N, ordered alphabetically like
price_api.build_sneakers_catalog) so the Flask API can join on either.

Volatility definition
---------------------
Coefficient of variation = std_dev / mean_price.
  * LOW    : CV < 15%
  * MEDIUM : 15% <= CV <= 30%
  * HIGH   : CV > 30%

Only sneakers with >= 10 historical sales are classified; the rest get
stored with NULL label so the frontend can show "insufficient data".

Run
---
    .venv/Scripts/python.exe build_volatility.py
"""
import json
import sqlite3
import statistics
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "db.db"
JSON_OUT = ROOT / "volatility.json"

MIN_SALES = 10
LOW_THRESHOLD = 0.15   # CV <  15% -> LOW
HIGH_THRESHOLD = 0.30  # CV >  30% -> HIGH


def parse_money(raw):
    """Strip '$' and ',' and return a float, or None if not parseable."""
    if raw is None:
        return None
    try:
        return float(str(raw).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def classify(cv):
    """Bucket a coefficient of variation into LOW / MEDIUM / HIGH."""
    if cv < LOW_THRESHOLD:
        return "LOW"
    if cv > HIGH_THRESHOLD:
        return "HIGH"
    return "MEDIUM"


def ensure_volatility_table(conn):
    """Create the volatility table on first run. Keyed by sneaker_id so
    there's one row per sneaker; sneaker_name is kept for joins against
    the Order table that doesn't have a numeric id column."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS volatility (
            sneaker_id       INTEGER PRIMARY KEY,
            sneaker_name     TEXT    NOT NULL UNIQUE,
            sample_size      INTEGER NOT NULL,
            mean_price       REAL,
            volatility_score REAL,
            coef_variation   REAL,
            volatility_label TEXT,
            last_updated     TEXT    NOT NULL
        )
        """
    )
    conn.commit()


def load_sales_by_sneaker(conn):
    """Return { sneaker_name: [sale_price_usd, ...] } from the Order table.
    Drops rows with unparseable prices so downstream stats stay honest."""
    rows = conn.execute(
        'SELECT "Sneaker Name", "Sale Price" FROM "Order" '
        'WHERE "Sneaker Name" IS NOT NULL AND "Sneaker Name" != ""'
    ).fetchall()

    grouped = {}
    for name, raw_price in rows:
        price = parse_money(raw_price)
        if price is None or price <= 0:
            continue
        grouped.setdefault(name.strip(), []).append(price)
    return grouped


def upsert_volatility(conn, rows):
    """Replace the full volatility table in one transaction so partial
    runs never leave stale rows behind."""
    conn.execute("DELETE FROM volatility")
    conn.executemany(
        """
        INSERT INTO volatility (
            sneaker_id, sneaker_name, sample_size, mean_price,
            volatility_score, coef_variation, volatility_label, last_updated
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()


def main():
    if not DB_PATH.exists():
        raise SystemExit(f"[build_volatility] No database at {DB_PATH}")

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        ensure_volatility_table(conn)
        grouped = load_sales_by_sneaker(conn)
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise SystemExit(f"[build_volatility] DB error: {exc}")

    # Assign deterministic sneaker_ids alphabetically so they line up with
    # the catalog IDs price_api.build_sneakers_catalog produces.
    ordered_names = sorted(grouped.keys())
    name_to_id = {name: idx for idx, name in enumerate(ordered_names, start=1)}

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    buckets = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "INSUFFICIENT_DATA": 0}
    rows = []

    for name in ordered_names:
        prices = grouped[name]
        n = len(prices)
        if n < MIN_SALES:
            # Still write a row so the API can say "not enough data" rather
            # than returning 404 for sneakers with a handful of sales.
            buckets["INSUFFICIENT_DATA"] += 1
            rows.append((
                name_to_id[name], name, n, None, None, None, None, now
            ))
            continue

        mean_price = statistics.fmean(prices)
        std_dev = statistics.pstdev(prices)  # population std dev: we have
                                             # the full history, not a sample
        cv = std_dev / mean_price if mean_price > 0 else 0.0
        label = classify(cv)
        buckets[label] += 1

        rows.append((
            name_to_id[name], name, n,
            round(mean_price, 2),
            round(std_dev, 2),
            round(cv, 4),
            label,
            now,
        ))

    try:
        upsert_volatility(conn, rows)
    finally:
        conn.close()

    # --- Static JSON fallback so product-detail pages can render the
    # volatility card even when the Flask API isn't running.
    explanations = {
        "LOW":    "Price has been stable with minimal fluctuations",
        "MEDIUM": "Price shows moderate movement over time",
        "HIGH":   "Price has swung significantly — expect volatility",
    }

    def dots_for(cv):
        pct = (cv or 0) * 100
        if pct >= 50: return 5
        if pct >= 35: return 4
        if pct >= 25: return 3
        if pct >= 15: return 2
        return 1

    entries = {}
    for (sid, name, n, mean_p, score, cv, label, ts) in rows:
        entry = {
            "status":           "ok" if label else "insufficient_data",
            "sneaker_id":       sid,
            "sneaker_name":     name,
            "sample_size":      n,
            "mean_price":       mean_p,
            "volatility_score": score,
            "coef_variation":   cv,
            "coef_variation_pct": round(cv * 100, 1) if cv is not None else None,
            "volatility_label": label,
            "dots":             dots_for(cv) if cv is not None else 0,
            "explanation":      explanations.get(label, "") if label else f"Need at least {MIN_SALES} sales to classify (have {n}).",
            "last_updated":     ts,
        }
        entries[name.lower()] = entry

    JSON_OUT.write_text(json.dumps({"entries": entries, "count": len(entries)}, indent=2))

    total = len(rows)
    classified = total - buckets["INSUFFICIENT_DATA"]
    print(f"Wrote {total} rows to `volatility` in {DB_PATH.name}")
    print(f"  classified    : {classified}")
    print(f"    LOW (<15%)  : {buckets['LOW']}")
    print(f"    MEDIUM      : {buckets['MEDIUM']}")
    print(f"    HIGH (>30%) : {buckets['HIGH']}")
    print(f"  insufficient  : {buckets['INSUFFICIENT_DATA']} (< {MIN_SALES} sales)")
    print(f"  wrote static fallback: {JSON_OUT}")


if __name__ == "__main__":
    main()
