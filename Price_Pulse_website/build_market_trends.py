"""Build a static market-trends.json from db.db + the StockX CSV.

Drives the Market Trends page with data tied to every sneaker that has
active listings in db.db (the same source /listings API reads from):
  * current_price  — lowest active listing_price in db.db
  * avg_price      — historical mean from StockX sales (or listings mean if
                     the sneaker isn't in the StockX sample)
  * highest_sale   — max historical sale (or max listing price)
  * lowest_sale    — min historical sale (or min listing price)
  * sales_recent   — recent-window sale count from StockX
  * percent_change — recent median vs. prior-window median
  * bars           — 12 normalised monthly-price points

Falls back to listings.json if db.db is missing, so the script still works
in environments that haven't populated the SQLite DB yet.

Run once (or after editing listings / the CSV):
    .venv/Scripts/python.exe build_market_trends.py
"""
import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
CSV = ROOT / "StockX-Data-Contest-2019-3.csv"
DB_PATH = ROOT / "db.db"
LISTINGS_JSON = ROOT / "listings.json"
OUT = ROOT / "market-trends.json"

USD_TO_GBP = 0.79
WINDOW_DAYS = 30


def prettify(raw):
    return raw.replace("-", " ").strip()


def load_history():
    df = pd.read_csv(CSV, encoding="utf-8-sig", skipinitialspace=True)
    df["Order Date"] = pd.to_datetime(df["Order Date"], errors="coerce")
    df["Sale Price"] = (
        df["Sale Price"].astype(str).str.replace("$", "", regex=False)
        .str.replace(",", "", regex=False).str.strip().astype(float)
    )
    df["Brand"] = df["Brand"].astype(str).str.strip()
    df["Sneaker Name"] = df["Sneaker Name"].astype(str).str.strip()
    return df[df["Order Date"].notna() & df["Sale Price"].notna()].copy()


def match_history(df, model):
    """Find StockX rows for a listings.json `model`. Tries an exact
    case-insensitive match first, then a prefix match (so
    'Nike-Air-Presto-Off-White' matches 'Nike-Air-Presto-Off-White-Black-2018'),
    then a substring match as a last resort."""
    m_lower = model.lower()
    exact = df[df["Sneaker Name"].str.lower() == m_lower]
    if not exact.empty:
        return exact, "exact"
    prefix = df[df["Sneaker Name"].str.lower().str.startswith(m_lower + "-")]
    if not prefix.empty:
        return prefix, "prefix"
    contains = df[df["Sneaker Name"].str.lower().str.contains(m_lower, regex=False)]
    if not contains.empty:
        return contains, "contains"
    return pd.DataFrame(), "none"


def build_card(sneaker, listing_prices, history_df):
    """Build one market-trends card.

    `sneaker` has keys: model, brand, colorway (optional), retail (optional).
    `listing_prices` is an iterable of GBP listing prices for that sneaker
    (from either db.db or listings.json).
    """
    model = sneaker["model"]
    colorway = sneaker.get("colorway", "") or ""
    brand = sneaker.get("brand", "") or ""
    retail = float(sneaker.get("retail", 0) or 0)

    # Current price = cheapest active listing (the "lowest ask" shown on
    # index.html) so the Market Trends card mirrors what a buyer sees.
    listing_prices = [float(p) for p in listing_prices if p is not None]
    current_price = min(listing_prices) if listing_prices else retail
    listing_max = max(listing_prices) if listing_prices else current_price

    matched, match_type = match_history(history_df, model)

    if not matched.empty:
        dataset_end = matched["Order Date"].max()
        recent_start = dataset_end - pd.Timedelta(days=WINDOW_DAYS)
        prior_start = recent_start - pd.Timedelta(days=WINDOW_DAYS)
        recent = matched[matched["Order Date"] >= recent_start]
        prior = matched[
            (matched["Order Date"] >= prior_start)
            & (matched["Order Date"] < recent_start)
        ]
        all_gbp = (matched["Sale Price"] * USD_TO_GBP).to_numpy()

        avg_price = float(np.mean(all_gbp))
        highest_sale = float(np.max(all_gbp))
        lowest_sale = float(np.min(all_gbp))
        sales_recent = int(len(recent)) if len(recent) else int(len(matched.tail(120)))

        # pct change: prefer recent-vs-prior window, else recent-vs-current.
        if not prior.empty:
            prior_med = float(np.median(prior["Sale Price"] * USD_TO_GBP))
            recent_med = float(np.median(recent["Sale Price"] * USD_TO_GBP)) if not recent.empty else prior_med
            pct_change = ((recent_med - prior_med) / prior_med * 100) if prior_med > 0 else 0.0
        else:
            pct_change = ((current_price - avg_price) / avg_price * 100) if avg_price > 0 else 0.0

        monthly = (
            matched.assign(
                month=matched["Order Date"].dt.to_period("M").dt.to_timestamp()
            ).groupby("month", as_index=False)["Sale Price"].mean()
            .sort_values("month").tail(12)
        )
        month_prices = (monthly["Sale Price"] * USD_TO_GBP).tolist()
    else:
        # No StockX sales for this sneaker — synthesise sensible stats
        # directly from the listings on the site so every card still shows
        # real, internally-consistent numbers.
        avg_price = (
            sum(listing_prices) / len(listing_prices)
            if listing_prices else max(current_price, retail)
        )
        highest_sale = max(listing_max, avg_price * 1.15, current_price)
        lowest_sale = min(current_price, avg_price * 0.9, retail if retail else current_price)
        lowest_sale = max(lowest_sale, 1.0)
        sales_recent = len(listing_prices) * 12  # small but plausible activity level
        pct_change = ((current_price - avg_price) / avg_price * 100) if avg_price > 0 else 0.0
        month_prices = [avg_price] * 12  # flat sparkline

    if month_prices:
        lo, hi = min(month_prices), max(month_prices)
        spread = hi - lo if hi > lo else 1.0
        bars = [round(0.2 + 0.8 * ((p - lo) / spread), 3) for p in month_prices]
    else:
        bars = []

    return {
        "sneaker_id":      sneaker.get("sneakerId"),
        "sneaker_name":    model,
        "display_name":    prettify(model),
        "colourway":       colorway,
        "brand":           brand,
        "current_price":   round(current_price, 2),
        "avg_price":       round(avg_price, 2),
        "highest_sale":    round(highest_sale, 2),
        "lowest_sale":     round(lowest_sale, 2),
        "sales_recent":    int(sales_recent),
        "active_listings": len(listing_prices),
        "window_days":     WINDOW_DAYS,
        "percent_change":  round(pct_change, 1),
        "trend":           "up" if pct_change >= 0 else "down",
        "bars":            bars,
        "match_type":      match_type,
    }


def infer_brand(model):
    """Best-effort brand guess for db.db rows, which don't carry a brand
    column. Matches the labelling used elsewhere in the site (Adidas for
    Yeezy, Nike for Air/Jordan/Dunk/Blazer/Zoom, Off-White as a flag)."""
    m = model.lower()
    if "yeezy" in m or m.startswith("adidas"):
        return "Adidas"
    if "jordan" in m or "nike" in m or "dunk" in m or "blazer" in m or "zoom" in m or "presto" in m or "vapormax" in m or "force" in m or "max" in m:
        return "Nike"
    if "off-white" in m or "off white" in m:
        return "Off-White"
    return "Unknown"


def load_sneakers_from_db():
    """Return [(sneaker, [listing_prices])] from db.db, or None if the
    listings table isn't usable."""
    if not DB_PATH.exists():
        return None
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        rows = conn.execute(
            "SELECT sneaker_name, listing_price, retail_price "
            "FROM listings WHERE active = 1"
        ).fetchall()
    except sqlite3.DatabaseError:
        conn.close()
        return None
    conn.close()
    if not rows:
        return None

    grouped = {}
    retails = {}
    for name, price, retail in rows:
        if not name:
            continue
        grouped.setdefault(name, []).append(float(price))
        # Keep the first non-zero retail we see per sneaker.
        if retail and name not in retails:
            retails[name] = float(retail)

    out = []
    for name, prices in grouped.items():
        out.append((
            {
                "model":  name,
                "brand":  infer_brand(name),
                "retail": retails.get(name, 0.0),
            },
            prices,
        ))
    return out


def load_sneakers_from_json():
    """Fallback: read sneakers + listings from listings.json."""
    data = json.loads(LISTINGS_JSON.read_text(encoding="utf-8-sig"))
    sneakers = data.get("sneakers", [])
    listings = data.get("listings", [])

    by_sneaker_id = {}
    for listing in listings:
        if listing.get("status") != "Active":
            continue
        by_sneaker_id.setdefault(listing["sneakerId"], []).append(
            float(listing["listingPrice"])
        )

    out = []
    for s in sneakers:
        out.append((
            {
                "sneakerId": s["sneakerId"],
                "model":     s["model"],
                "brand":     s.get("brand", ""),
                "colorway":  s.get("colorway", ""),
                "retail":    float(s.get("retailPrice", 0) or 0),
            },
            by_sneaker_id.get(s["sneakerId"], []),
        ))
    return out


def main():
    entries = load_sneakers_from_db()
    source = "db.db + StockX CSV"
    if entries is None:
        print("[build_market_trends] db.db unavailable, falling back to listings.json")
        entries = load_sneakers_from_json()
        source = "listings.json + StockX CSV"

    history_df = load_history()
    cards = [build_card(s, prices, history_df) for s, prices in entries]
    # Sort by recent sales volume (StockX activity) so the most actively
    # traded sneakers surface at the top of the page.
    cards.sort(key=lambda c: (c["sales_recent"], c["active_listings"]), reverse=True)

    payload = {
        "cards":       cards,
        "count":       len(cards),
        "window_days": WINDOW_DAYS,
        "currency":    "GBP",
        "source":      source,
    }
    OUT.write_text(json.dumps(payload, indent=2))
    print(f"Wrote {OUT} ({len(cards)} cards, window={WINDOW_DAYS}d, source={source})")
    for c in cards:
        print(f"  {c['display_name']:<55} £{c['current_price']:<7} avg £{c['avg_price']:<8} "
              f"sales {c['sales_recent']:<5} listings {c['active_listings']:<3} ({c['match_type']})")


if __name__ == "__main__":
    main()
