"""
Price Pulse — seeding script for demo sellers and listings.

Populates two tables in db.db:

  sellers  — fake marketplace seller accounts across gold/silver/bronze tiers.
  listings — at least four listings per in-sample sneaker, each with its own
             seller, condition, size, and tier-driven listing_price.

Listing prices are derived from the Random Forest model's prediction for the
sneaker, scaled by the seller's chosen condition (perfect / like_new /
lightly_used / used) and then nudged by a tier-specific random variance:

  gold   (rating 4.0-5.0): ±5%   — confident, market-accurate pricing
  silver (rating 3.0-3.9): ±15%  — moderately accurate
  bronze (rating <3.0):    ±30%  — can significantly overprice or underprice

Random variance is seeded per-sneaker (not globally) so that the same
sneaker always renders with the same four prices across reloads, but
different sneakers still show different spreads. Running this script is
idempotent — re-running wipes the demo rows and recreates them.
"""

import random
import sqlite3
from pathlib import Path

import joblib
import numpy as np
import pandas as pd


SCRIPT_DIR = Path(__file__).resolve().parent
DB_PATH = SCRIPT_DIR / "db.db"
ASSETS_DIR = SCRIPT_DIR / "model_assets"

USD_TO_GBP = 0.79  # mirror price_api.py — single source would be nicer but
                    # duplicating here keeps this script runnable standalone.

CONDITIONS = [
    ("perfect",      1.00),
    ("like_new",     0.90),
    ("lightly_used", 0.85),
    ("used",         0.75),
]

SIZES = ["8.0", "9.0", "9.5", "10.0", "10.5", "11.0", "12.0"]

# Sellers must match the hardcoded names on the detail-page HTML exactly so
# the JS can look them up by name and inject fairness badges + updated prices
# into the existing seller cards. Tier is taken from the HTML badge text (not
# computed from rating) because the detail pages label some 3.6-rated sellers
# as "Bronze" even though our numeric threshold would call them silver.
DEMO_SELLERS = [
    {"display_name": "SneakerVault",       "rating": 3.9, "tier": "bronze",  "badge": "Standard"},
    {"display_name": "UrbanSole",          "rating": 4.3, "tier": "silver",  "badge": "Standard"},
    {"display_name": "Kick Avenue",        "rating": 4.4, "tier": "silver",  "badge": "Standard"},
    {"display_name": "Sole Society",       "rating": 4.1, "tier": "silver",  "badge": "Standard"},
    {"display_name": "Footwear Finesse",   "rating": 4.5, "tier": "gold",    "badge": "Verified"},
    {"display_name": "Street Heat",        "rating": 3.6, "tier": "bronze",  "badge": "Standard"},
    {"display_name": "Fresh Footwear",     "rating": 3.8, "tier": "bronze",  "badge": "Standard"},
    {"display_name": "Authentic Soles",    "rating": 4.4, "tier": "silver",  "badge": "Standard"},
    {"display_name": "HypeHub",            "rating": 5.0, "tier": "gold",    "badge": "Verified"},
    {"display_name": "The Sneaker Lounge", "rating": 3.9, "tier": "bronze",  "badge": "Standard"},
    {"display_name": "Elite Footwear",     "rating": 4.6, "tier": "gold",    "badge": "Verified"},
    {"display_name": "Premium Kicks",      "rating": 4.2, "tier": "silver",  "badge": "Standard"},
    {"display_name": "SneakPeak",          "rating": 3.8, "tier": "bronze",  "badge": "Standard"},
    {"display_name": "Grail Status",       "rating": 3.7, "tier": "bronze",  "badge": "Standard"},
    {"display_name": "The Kick Spot",      "rating": 3.7, "tier": "bronze",  "badge": "Standard"},
]


def tier_for_rating(rating: float) -> str:
    if rating >= 4.0:
        return "gold"
    if rating >= 3.0:
        return "silver"
    return "bronze"


def tier_variance_pct(tier: str) -> float:
    # Half-width of the uniform random band applied to each tier.
    return {"gold": 0.05, "silver": 0.15, "bronze": 0.30}[tier]


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create sellers and listings tables if they don't already exist."""
    conn.execute(
        'CREATE TABLE IF NOT EXISTS sellers ('
        'seller_id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'display_name TEXT NOT NULL UNIQUE, '
        'rating REAL NOT NULL, '
        'tier TEXT NOT NULL, '
        'badge TEXT NOT NULL)'
    )
    conn.execute(
        'CREATE TABLE IF NOT EXISTS listings ('
        'listing_id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'seller_id INTEGER NOT NULL, '
        'sneaker_name TEXT NOT NULL, '
        'shoe_size TEXT NOT NULL, '
        'condition TEXT NOT NULL, '
        'listing_price REAL NOT NULL, '
        'retail_price REAL NOT NULL, '
        'active INTEGER NOT NULL DEFAULT 1, '
        'FOREIGN KEY (seller_id) REFERENCES sellers(seller_id))'
    )
    conn.commit()


def seed_sellers(conn: sqlite3.Connection) -> dict:
    """Replace the seller table with demo rows. Returns {name: seller_id}."""
    conn.execute("DELETE FROM sellers")
    for s in DEMO_SELLERS:
        conn.execute(
            "INSERT INTO sellers (display_name, rating, tier, badge) "
            "VALUES (?, ?, ?, ?)",
            (s["display_name"], s["rating"], s["tier"], s["badge"]),
        )
    conn.commit()
    rows = conn.execute(
        "SELECT display_name, seller_id FROM sellers"
    ).fetchall()
    return {name: sid for name, sid in rows}


def predict_base_gbp(model, encoders, feature_columns, sneaker_name, brand):
    """Run the RF model once for a given sneaker and return the base GBP
    prediction. Uses neutral feature defaults (size 10, California, 365 days
    since release, current-ish month/year) since we only need a baseline
    price to scale condition/tier variance against — not a per-listing fit."""
    eb, es, ez, er = encoders
    retail_usd_default = 220  # overwritten by real retail below if known
    row = {
        "brand_encoded":        int(eb.transform([brand])[0]),
        "sneaker_encoded":      int(es.transform([sneaker_name])[0]),
        "retail_price":         retail_usd_default,
        "shoe_size_encoded":    int(ez.transform(["10.0"])[0]) if "10.0" in ez.classes_ else 0,
        "days_since_release":   365,
        "sale_month":           6,
        "sale_year":            2024,
        "buyer_region_encoded": int(er.transform(["California"])[0]) if "California" in er.classes_ else 0,
    }
    X = pd.DataFrame([[row[c] for c in feature_columns]], columns=feature_columns)
    pred_usd = float(model.predict(X)[0])
    return pred_usd * USD_TO_GBP


def seed_listings(conn: sqlite3.Connection, seller_ids: dict) -> int:
    """Generate four listings per in-sample sneaker. Seeded per-sneaker so
    the same sneaker shows the same four prices on every reload."""
    model = joblib.load(ASSETS_DIR / "random_forest_model.pkl")
    eb = joblib.load(ASSETS_DIR / "encoder_brand.pkl")
    es = joblib.load(ASSETS_DIR / "encoder_sneaker.pkl")
    ez = joblib.load(ASSETS_DIR / "encoder_shoe_size.pkl")
    er = joblib.load(ASSETS_DIR / "encoder_buyer_region.pkl")
    feature_columns = joblib.load(ASSETS_DIR / "feature_columns.pkl")
    encoders = (eb, es, ez, er)

    # Retail prices per sneaker can vary wildly; pull them from the Order
    # table so listings reflect actual MSRP. Falls back to 220 USD.
    retail_lookup_usd = {}
    try:
        order_df = pd.read_sql_query(
            'SELECT "Sneaker Name", "Retail Price" FROM "Order"', conn
        )
        order_df["Sneaker Name"] = order_df["Sneaker Name"].astype(str).str.strip()
        order_df["Retail Price"] = (
            order_df["Retail Price"].astype(str)
            .str.replace("$", "", regex=False)
            .str.replace(",", "", regex=False)
            .astype(float)
        )
        retail_lookup_usd = (
            order_df.groupby("Sneaker Name")["Retail Price"].first().to_dict()
        )
    except Exception:
        pass

    seller_id_list = list(seller_ids.values())

    conn.execute("DELETE FROM listings")

    sneakers_seeded = 0
    for sneaker_name in es.classes_:
        # Deterministic per-sneaker RNG so prices are stable across reloads.
        seed = abs(hash(sneaker_name)) % (2**32)
        rng = random.Random(seed)

        brand = "Off-White" if "Off-White" in sneaker_name else "Yeezy"
        try:
            base_gbp = predict_base_gbp(model, encoders, feature_columns,
                                        sneaker_name, brand)
        except Exception:
            continue

        retail_usd = retail_lookup_usd.get(sneaker_name, 220.0)
        retail_gbp = retail_usd * USD_TO_GBP

        # Every seller gets a listing for every sneaker so all seller cards
        # on the detail page receive a price + fairness band.
        chosen_sellers = list(seller_id_list)
        rng.shuffle(chosen_sellers)

        for seller_id in chosen_sellers:
            rating = conn.execute(
                "SELECT rating FROM sellers WHERE seller_id = ?", (seller_id,)
            ).fetchone()[0]
            tier = tier_for_rating(rating)
            half_width = tier_variance_pct(tier)

            condition_name, condition_mult = rng.choice(CONDITIONS)
            size = rng.choice(SIZES)

            condition_adjusted = base_gbp * condition_mult
            variance = rng.uniform(-half_width, half_width)
            listing_price = round(condition_adjusted * (1 + variance), 2)

            conn.execute(
                "INSERT INTO listings (seller_id, sneaker_name, shoe_size, "
                "condition, listing_price, retail_price, active) "
                "VALUES (?, ?, ?, ?, ?, ?, 1)",
                (seller_id, sneaker_name, size, condition_name,
                 listing_price, round(retail_gbp, 2)),
            )

        sneakers_seeded += 1

    conn.commit()
    return sneakers_seeded


def main():
    if not DB_PATH.exists():
        raise SystemExit(f"db.db not found at {DB_PATH}")
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        ensure_schema(conn)
        seller_ids = seed_sellers(conn)
        n = seed_listings(conn, seller_ids)
        listings_count = conn.execute(
            "SELECT COUNT(*) FROM listings"
        ).fetchone()[0]
        print(
            f"[seed_listings] Seeded {len(seller_ids)} sellers and "
            f"{listings_count} listings across {n} sneakers."
        )
    finally:
        conn.close()


if __name__ == "__main__":
    main()
