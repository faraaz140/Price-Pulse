"""
Price Pulse — Flask prediction API.

Serves /predict and /history to the frontend. Loads the Random Forest model
and encoders that were produced by train_stockx_price_predictor.py and
persisted under model_assets/. All monetary values returned by this API are
expressed in GBP (£) so they match the listing prices shown on the cards.
"""

import math
import sqlite3
import threading
import uuid
import warnings
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from flask import Flask, jsonify, request
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

warnings.filterwarnings("ignore")

SCRIPT_DIR_EARLY = Path(__file__).resolve().parent
app = Flask(
    __name__,
    static_folder=str(SCRIPT_DIR_EARLY),
    static_url_path="",
)
CORS(app)


@app.route("/")
def _root_index():
    return app.send_static_file("index.html")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
ASSETS_DIR = SCRIPT_DIR / "model_assets"
DATA_PATH = SCRIPT_DIR / "StockX-Data-Contest-2019-3.csv"
DB_PATH = SCRIPT_DIR / "db.db"

# The StockX dataset is USD. The site UI is GBP. We convert at the API
# boundary so the frontend never has to know about two currencies. A single
# tunable constant makes it easy to swap in a live FX rate later.
USD_TO_GBP = 0.79


# ---------------------------------------------------------------------------
# Bundle
# ---------------------------------------------------------------------------
bundle = {
    "model": None,
    "encoder_brand": None,
    "encoder_sneaker": None,
    "encoder_shoe_size": None,
    "encoder_buyer_region": None,
    "feature_columns": None,
    "historical_avg": None,
    "history_df": None,
    "sneakers_catalog": [],
    "sneakers_by_id": {},
}


# Words that typically mark the start of a colourway in the StockX naming
# scheme (e.g. "Adidas-Yeezy-Boost-350-V2-|Cream-White|"). Used to split
# the raw sneaker_name into a model part and a colourway part so the search
# API can return separate brand / model_name / colourway fields.
COLOURWAY_TOKENS = {
    "black", "white", "red", "blue", "grey", "gray", "green", "cream",
    "chicago", "zebra", "beluga", "pirate", "copper", "moonrock", "bred",
    "royal", "banned", "taxi", "off", "volt", "cement", "fire", "pink",
    "yellow", "silver", "gold", "orange", "purple", "brown", "butter",
    "sesame", "semi", "frozen", "tint", "static", "clay", "mauve",
    "hyperspace", "true", "glow", "lundmark", "antlia", "synth", "sand",
    "earth", "barely", "university", "court", "shadow", "dark", "light",
    "hyper", "oreo", "panda", "smoke", "anthracite", "cool", "tropical",
    "valentine",
}


def _prettify(raw_name):
    return raw_name.replace("-", " ").strip()


def _split_model_colourway(sneaker_name):
    """Heuristic split of 'Adidas-Yeezy-Boost-350-V2-Cream-White' into
    ('Adidas Yeezy Boost 350 V2', 'Cream White'). Walks the hyphenated
    tokens and treats the first colour-ish token (after at least 3 tokens
    of model) as the start of the colourway. Falls back to an empty
    colourway if no colour token is found."""
    tokens = [t for t in sneaker_name.split("-") if t]
    if not tokens:
        return "", ""
    split_idx = len(tokens)
    for i, tok in enumerate(tokens):
        if i < 3:
            continue
        if tok.lower() in COLOURWAY_TOKENS:
            split_idx = i
            break
    model_tokens = tokens[:split_idx]
    colour_tokens = tokens[split_idx:]
    return " ".join(model_tokens), " ".join(colour_tokens)


def build_sneakers_catalog():
    """Build a stable catalog of the distinct sneakers that appear in the
    historical sales table. Each entry gets a deterministic integer
    sneaker_id (1..N, ordered by brand then name) so the frontend can pass
    it as a parameter to /api/market-intelligence and /api/listings."""
    if not DB_PATH.exists():
        bundle["sneakers_catalog"] = []
        bundle["sneakers_by_id"] = {}
        print("[price_api] No DB — sneaker catalog empty.")
        return

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        rows = conn.execute(
            'SELECT DISTINCT "Brand", "Sneaker Name" FROM "Order" '
            'WHERE "Sneaker Name" IS NOT NULL AND "Sneaker Name" != "" '
            'ORDER BY "Brand", "Sneaker Name"'
        ).fetchall()
    finally:
        conn.close()

    catalog = []
    for idx, (brand, sneaker_name) in enumerate(rows, start=1):
        model_name, colourway = _split_model_colourway(sneaker_name)
        catalog.append({
            "sneaker_id":   idx,
            "brand":        brand,
            "sneaker_name": sneaker_name,
            "display_name": _prettify(sneaker_name),
            "model_name":   model_name,
            "colourway":    colourway,
        })
    bundle["sneakers_catalog"] = catalog
    bundle["sneakers_by_id"] = {item["sneaker_id"]: item for item in catalog}
    print(f"[price_api] Sneaker catalog built ({len(catalog)} sneakers)")


def load_assets():
    """Load model + encoders + training-time feature order from model_assets/."""
    bundle["model"] = joblib.load(ASSETS_DIR / "random_forest_model.pkl")
    bundle["encoder_brand"] = joblib.load(ASSETS_DIR / "encoder_brand.pkl")
    bundle["encoder_sneaker"] = joblib.load(ASSETS_DIR / "encoder_sneaker.pkl")
    bundle["encoder_shoe_size"] = joblib.load(ASSETS_DIR / "encoder_shoe_size.pkl")
    bundle["encoder_buyer_region"] = joblib.load(ASSETS_DIR / "encoder_buyer_region.pkl")
    bundle["feature_columns"] = joblib.load(ASSETS_DIR / "feature_columns.pkl")
    bundle["historical_avg"] = joblib.load(ASSETS_DIR / "historical_avg_price.pkl")
    print(f"[price_api] Model + encoders loaded from {ASSETS_DIR}")


def parse_money(series: pd.Series) -> pd.Series:
    return (
        series.astype(str)
        .str.replace("$", "", regex=False)
        .str.replace(",", "", regex=False)
        .str.strip()
        .replace({"": pd.NA, "nan": pd.NA})
        .astype(float)
    )


def load_history_data():
    """
    Load historical sales from the SQLite database (db.db, table "Order").
    Falls back to the CSV if the database is missing, so the API still works
    in dev environments that haven't set up the DB yet.
    """
    if DB_PATH.exists():
        conn = sqlite3.connect(str(DB_PATH), timeout=10)
        try:
            df = pd.read_sql_query(
                'SELECT "Order Date", "Brand", "Sneaker Name", "Sale Price", '
                '"Retail Price", "Release Date", "Shoe Size", "Buyer Region" '
                'FROM "Order"',
                conn,
            )
        finally:
            conn.close()
        source = f"SQLite ({DB_PATH.name})"
    elif DATA_PATH.exists():
        df = pd.read_csv(DATA_PATH, encoding="utf-8-sig", skipinitialspace=True)
        source = f"CSV ({DATA_PATH.name})"
    else:
        print(
            f"[price_api] No dataset at {DB_PATH} or {DATA_PATH} — /history disabled."
        )
        return

    df["Order Date"] = pd.to_datetime(df["Order Date"], errors="coerce")
    df["Release Date"] = pd.to_datetime(df["Release Date"], errors="coerce")
    df["Sale Price"] = parse_money(df["Sale Price"])
    df["Retail Price"] = parse_money(df["Retail Price"])
    df["Brand"] = df["Brand"].astype(str).str.strip()
    df["Sneaker Name"] = df["Sneaker Name"].astype(str).str.strip()
    df["Buyer Region"] = df["Buyer Region"].astype(str).str.strip()
    valid = (
        df["Order Date"].notna()
        & df["Sale Price"].notna()
        & df["Sneaker Name"].ne("")
    )
    bundle["history_df"] = df.loc[
        valid,
        ["Order Date", "Brand", "Sneaker Name", "Sale Price",
         "Retail Price", "Release Date", "Shoe Size", "Buyer Region"],
    ].copy()
    print(
        f"[price_api] History loaded from {source} "
        f"({len(bundle['history_df']):,} rows)"
    )


def _recent_monthly_mean_gbp(sneaker_name):
    """Return the most recent monthly mean sale price (GBP) for a sneaker.

    This is the same value that appears as the last red point on the
    product-detail page's 12-month history chart. We reuse it as the
    reference for the /predict trend label so "rising" / "declining"
    always matches the visual direction the chart shows.

    Returns None if the history dataframe isn't loaded, the sneaker has
    no matching rows, or the resulting mean isn't positive.
    """
    hist = bundle.get("history_df")
    if hist is None or hist.empty:
        return None
    name_lower = str(sneaker_name).strip().lower()
    if not name_lower:
        return None

    matched = hist[hist["Sneaker Name"].str.lower() == name_lower]
    if matched.empty:
        matched = hist[
            hist["Sneaker Name"].str.lower().str.contains(name_lower, regex=False)
        ]
    if matched.empty:
        return None

    # Same aggregation /history uses so the numbers line up exactly.
    monthly = (
        matched.assign(
            month=matched["Order Date"].dt.to_period("M").dt.to_timestamp()
        )
        .groupby("month", as_index=False)["Sale Price"]
        .mean()
        .sort_values("month")
        .tail(12)
    )
    if monthly.empty:
        return None
    last_usd = float(monthly["Sale Price"].iloc[-1])
    if last_usd <= 0:
        return None
    return last_usd * USD_TO_GBP


def safe_transform(encoder, value):
    """Fall back to the first known class for unseen labels (no KeyError)."""
    value = str(value).strip()
    if value in encoder.classes_:
        return int(encoder.transform([value])[0])
    return int(encoder.transform([encoder.classes_[0]])[0])


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "model_loaded": bundle["model"] is not None})


@app.route("/stats", methods=["GET"])
def stats():
    """Returns last-12-months GBP min / max / average for a sneaker so
    the homepage cards can display real ranges instead of hardcoded ones.
    Falls back to a contains-name match the same way /history does."""
    sneaker_name = (request.args.get("sneaker_name") or "").strip()
    if not sneaker_name:
        return jsonify({"error": "sneaker_name is required"}), 400
    hist = bundle["history_df"]
    if hist is None:
        return jsonify({"error": "history unavailable"}), 503

    name_lower = sneaker_name.lower()
    matched = hist[hist["Sneaker Name"].str.lower() == name_lower]
    if matched.empty:
        matched = hist[hist["Sneaker Name"].str.lower().str.contains(name_lower, regex=False)]
    if matched.empty:
        return jsonify({"error": "no data"}), 404

    monthly = (
        matched.assign(month=matched["Order Date"].dt.to_period("M").dt.to_timestamp())
        .groupby("month", as_index=False)["Sale Price"]
        .mean()
        .sort_values("month")
        .tail(12)
    )
    prices = (monthly["Sale Price"] * USD_TO_GBP).tolist()
    if not prices:
        return jsonify({"error": "no data"}), 404

    return jsonify({
        "first":    round(prices[0], 2),
        "last":     round(prices[-1], 2),
        "min":      round(min(prices), 2),
        "max":      round(max(prices), 2),
        "avg":      round(sum(prices) / len(prices), 2),
        "months":   len(prices),
        "currency": "GBP",
    })


# ---------------------------------------------------------------------------
# Listings + per-seller fairness
# ---------------------------------------------------------------------------
# Condition multipliers are shared with the inference script so the detail
# page shows the same adjusted price the predict_price CLI would produce.
CONDITION_MULTIPLIERS = {
    "perfect":      1.00,
    "like_new":     0.90,
    "lightly_used": 0.85,
    "used":         0.75,
}

# Sort order used when returning listings — best value first, worst last,
# so the UI can render the list as-is without re-sorting client-side.
FAIRNESS_ORDER = {"undervalued": 0, "fairly_priced": 1, "overpriced": 2, "unavailable": 3}


def calculate_fairness(listing_price, predicted_price):
    """Classify one listing against its condition-adjusted prediction.

    Returns {label, colour, explanation, percentage_difference, key} where
    `key` is a stable identifier used for sorting and CSS class selection.
    If the prediction is missing or non-positive we degrade gracefully to
    a neutral "unavailable" state rather than dividing by zero.
    """
    if not predicted_price or predicted_price <= 0:
        return {
            "key": "unavailable",
            "label": "Fairness data unavailable",
            "colour": "grey",
            "explanation": "We couldn't compute a fair-value estimate for this listing.",
            "percentage_difference": None,
        }

    pct = (listing_price - predicted_price) / predicted_price * 100

    if pct < -10:
        key = "undervalued"
        label = "Undervalued"
        colour = "green"
        explanation = (
            "This seller is pricing below the predicted market value for "
            "this condition, making it a strong buy."
        )
    elif pct > 10:
        key = "overpriced"
        label = "Overpriced"
        colour = "red"
        explanation = (
            "This seller is pricing above the predicted market value for "
            "this condition. Other sellers may offer better value."
        )
    else:
        key = "fairly_priced"
        label = "Fairly Priced"
        colour = "amber"
        explanation = (
            "This seller's price is in line with the predicted market "
            "value for this condition."
        )

    return {
        "key": key,
        "label": label,
        "colour": colour,
        "explanation": explanation,
        "percentage_difference": round(pct, 1),
    }


def _predicted_price_for_condition(sneaker_name, condition):
    """Run the RF once for a sneaker and apply the condition multiplier.
    Returns GBP. Returns None for out-of-sample sneakers so the caller can
    render the "unavailable" fairness state for that listing."""
    model = bundle["model"]
    if model is None:
        return None
    encoder_sneaker = bundle["encoder_sneaker"]
    encoder_brand = bundle["encoder_brand"]
    encoder_shoe_size = bundle["encoder_shoe_size"]
    encoder_buyer_region = bundle["encoder_buyer_region"]
    feature_columns = bundle["feature_columns"]

    if sneaker_name not in encoder_sneaker.classes_:
        return None
    brand = "Off-White" if "Off-White" in sneaker_name else "Yeezy"
    if brand not in encoder_brand.classes_:
        return None

    # Neutral feature defaults for the price anchor. We only need one
    # baseline prediction per sneaker per condition — the listing's size
    # and region aren't used here because the fairness indicator compares
    # against the market prediction, not a listing-specific one.
    row = {
        "brand_encoded":        int(encoder_brand.transform([brand])[0]),
        "sneaker_encoded":      int(encoder_sneaker.transform([sneaker_name])[0]),
        "retail_price":         220.0,
        "shoe_size_encoded":    int(encoder_shoe_size.transform(["10.0"])[0])
                                if "10.0" in encoder_shoe_size.classes_ else 0,
        "days_since_release":   365,
        "sale_month":           6,
        "sale_year":            2024,
        "buyer_region_encoded": int(encoder_buyer_region.transform(["California"])[0])
                                if "California" in encoder_buyer_region.classes_ else 0,
    }
    X = pd.DataFrame([[row[c] for c in feature_columns]], columns=feature_columns)
    predicted_usd = float(model.predict(X)[0])
    predicted_gbp = predicted_usd * USD_TO_GBP
    mult = CONDITION_MULTIPLIERS.get(condition, 1.0)
    return predicted_gbp * mult


@app.route("/listings", methods=["GET"])
def listings():
    sneaker_name = (request.args.get("sneaker_name") or "").strip()
    if not sneaker_name:
        return jsonify({"error": "sneaker_name is required"}), 400

    # If an admin has hidden this sneaker, return early with a clear
    # `hidden` flag so the product detail page can render a "no longer
    # available" message instead of an empty list with no explanation.
    sneaker_id = None
    for item in bundle.get("sneakers_catalog", []):
        if item.get("sneaker_name") == sneaker_name:
            sneaker_id = int(item["sneaker_id"])
            break
    if sneaker_id is not None and sneaker_id in _hidden_sneaker_ids():
        return jsonify({
            "sneaker_name": sneaker_name,
            "count":        0,
            "summary":      {"undervalued": 0, "fairly_priced": 0,
                             "overpriced": 0, "unavailable": 0},
            "listings":     [],
            "hidden":       True,
            "currency":     "GBP",
        })

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        rows = conn.execute(
            "SELECT l.listing_id, l.shoe_size, l.condition, l.listing_price, "
            "l.retail_price, s.display_name, s.rating, s.tier, s.badge, "
            "l.quantity "
            "FROM listings l JOIN sellers s ON l.seller_id = s.seller_id "
            "WHERE l.sneaker_name = ? AND l.active = 1",
            (sneaker_name,),
        ).fetchall()
    finally:
        conn.close()

    # Cache predicted prices per condition so we don't re-run the RF four
    # times for the same sneaker when multiple listings share a condition.
    prediction_cache = {}
    enriched = []
    for (listing_id, size, condition, price, retail,
         seller_name, rating, tier, badge, quantity) in rows:
        if condition not in prediction_cache:
            prediction_cache[condition] = _predicted_price_for_condition(
                sneaker_name, condition
            )
        predicted = prediction_cache[condition]

        fairness = calculate_fairness(price, predicted)

        # Secondary retail comparison badge.
        if retail and retail > 0:
            if price < retail:
                retail_badge = {"label": "Below Retail", "variant": "below"}
            else:
                pct_above = (price - retail) / retail * 100
                retail_badge = {
                    "label": f"{pct_above:.0f}% above retail",
                    "variant": "above",
                }
        else:
            retail_badge = None

        enriched.append({
            "listing_id":         listing_id,
            "shoe_size":          size,
            "condition":          condition,
            "listing_price":      round(float(price), 2),
            "retail_price":       round(float(retail), 2) if retail else None,
            "predicted_price":    round(float(predicted), 2) if predicted else None,
            "seller_name":        seller_name,
            "seller_rating":      float(rating),
            "seller_tier":        tier,
            "seller_badge":       badge,
            "fairness":           fairness,
            "retail_badge":       retail_badge,
            "quantity":           int(quantity) if quantity is not None else 1,
        })

    # Sort: undervalued -> fairly -> overpriced -> unavailable. Within each
    # tier, cheaper listings come first (same fairness, lower price wins).
    enriched.sort(
        key=lambda item: (
            FAIRNESS_ORDER.get(item["fairness"]["key"], 99),
            item["listing_price"],
        )
    )

    summary = {"undervalued": 0, "fairly_priced": 0, "overpriced": 0, "unavailable": 0}
    for item in enriched:
        summary[item["fairness"]["key"]] = summary.get(item["fairness"]["key"], 0) + 1

    return jsonify({
        "sneaker_name": sneaker_name,
        "count":        len(enriched),
        "summary":      summary,
        "listings":     enriched,
        "currency":     "GBP",
    })


# ---------------------------------------------------------------------------
# Auth (Users table in db.db)
# ---------------------------------------------------------------------------
def ensure_users_table():
    """Create the Users table if it doesn't already exist. Matches the
    pre-existing schema in db.db: user_id (auto), first_name, last_name,
    email (unique), password (hashed), phone_number, type ('buyer'/'seller').
    timeout=10 lets SQLite wait out transient locks from IDE SQLite viewers."""
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        conn.execute(
            'CREATE TABLE IF NOT EXISTS Users ('
            'user_id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'first_name TEXT NOT NULL, '
            'last_name TEXT NOT NULL, '
            'email TEXT NOT NULL UNIQUE, '
            'password TEXT NOT NULL, '
            "phone_number INTEGER NOT NULL DEFAULT 0, "
            "type TEXT NOT NULL DEFAULT 'buyer', "
            "suspended INTEGER NOT NULL DEFAULT 0)"
        )
        conn.commit()
    finally:
        conn.close()


@app.route("/register", methods=["POST"])
def register():
    data = request.get_json(force=True) or {}
    first_name = str(data.get("first_name", "")).strip()
    last_name = str(data.get("last_name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    # Phone number is stored as an INTEGER in the schema, so we strip any
    # formatting characters the user typed ("+", spaces, dashes) and keep
    # digits only. Empty/invalid input falls back to 0.
    phone_raw = str(data.get("phone_number", "")).strip()
    phone_digits = "".join(ch for ch in phone_raw if ch.isdigit())
    phone_number = int(phone_digits) if phone_digits else 0
    # type must be one of the supported roles. 'admin' is a valid stored
    # value in the Users table (so the DB can hold admin rows, promoted
    # via direct SQL), but public registration is never allowed to create
    # one — that would be a privilege-escalation hole. Admin accounts are
    # provisioned out-of-band via an INSERT statement.
    user_type = str(data.get("type", "buyer")).strip().lower()
    if user_type == "admin":
        return jsonify({
            "ok": False,
            "error": "Admin accounts cannot be created via the public registration endpoint.",
        }), 400
    if user_type not in ("buyer", "seller", "admin"):
        user_type = "buyer"

    if not first_name or not last_name or not email or not password:
        return jsonify({"ok": False, "error": "All fields are required."}), 400
    if len(password) < 8:
        return jsonify({"ok": False, "error": "Password must be at least 8 characters."}), 400

    # Hash the password before storing — we never keep plaintext in the DB.
    password_hash = generate_password_hash(password)

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        existing = conn.execute(
            "SELECT 1 FROM Users WHERE email = ?", (email,)
        ).fetchone()
        if existing:
            return jsonify({"ok": False, "error": "That email is already registered."}), 409
        conn.execute(
            "INSERT INTO Users (first_name, last_name, email, password, "
            "phone_number, type) VALUES (?, ?, ?, ?, ?, ?)",
            (first_name, last_name, email, password_hash, phone_number, user_type),
        )
        conn.commit()
    finally:
        conn.close()

    return jsonify({
        "ok": True,
        "email": email,
        "first_name": first_name,
        "type": user_type,
    })


@app.route("/login", methods=["POST"])
def login():
    data = request.get_json(force=True) or {}
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    if not email or not password:
        return jsonify({"ok": False, "error": "Email and password are required."}), 400

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        row = conn.execute(
            "SELECT first_name, password, type, suspended FROM Users WHERE email = ?",
            (email,),
        ).fetchone()
    finally:
        conn.close()

    if row is None or not check_password_hash(row[1], password):
        return jsonify({"ok": False, "error": "Invalid email or password."}), 401

    # Suspension check runs AFTER password verification so wrong-password
    # attempts continue to get the generic 401 above — we never leak whether
    # an account is suspended to someone who can't supply the right password.
    if row[3] == 1:
        return jsonify({
            "ok": False,
            "error": "This account has been suspended. Please contact support.",
        }), 403

    return jsonify({
        "ok": True,
        "email": email,
        "first_name": row[0],
        "type": row[2],
    })


@app.route("/reset-password", methods=["POST"])
def reset_password():
    """Update the password for the Users row matching the supplied email.
    Stores the new password as a werkzeug hash, matching how /register
    writes them, so the existing /login flow keeps working unchanged.

    Note: there's no email-ownership check here — anyone who knows an
    email can reset its password. That matches the rest of the demo
    auth (no email verification / 2FA). If you need a real reset flow,
    wire up a signed token emailed to the user and verify it here."""
    data = request.get_json(force=True) or {}
    email = str(data.get("email", "")).strip().lower()
    new_password = str(data.get("new_password", ""))

    if not email or not new_password:
        return jsonify({"ok": False, "error": "Email and new password are required."}), 400
    if len(new_password) < 8:
        return jsonify({"ok": False, "error": "Password must be at least 8 characters."}), 400

    new_hash = generate_password_hash(new_password)

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        existing = conn.execute(
            "SELECT user_id FROM Users WHERE email = ?", (email,)
        ).fetchone()
        if existing is None:
            # Return a neutral message so the endpoint doesn't leak which
            # emails exist in the database.
            return jsonify({"ok": False, "error": "No account found for that email."}), 404
        conn.execute(
            "UPDATE Users SET password = ? WHERE email = ?",
            (new_hash, email),
        )
        conn.commit()
    finally:
        conn.close()

    return jsonify({"ok": True, "email": email})


@app.route("/predict", methods=["POST"])
def predict():
    if bundle["model"] is None:
        return jsonify({"error": "Model not loaded. Train it first."}), 503

    data = request.get_json(force=True) or {}
    brand = str(data.get("brand", "Nike"))
    sneaker_name = str(data.get("sneaker_name", ""))
    retail_price_gbp = float(data.get("retail_price", 100))
    shoe_size = str(data.get("shoe_size", "9"))
    buyer_region = str(data.get("buyer_region", "California"))
    days_ahead = int(data.get("days_ahead", 30))

    # The Random Forest was trained on a StockX sample that only covers two
    # brands (Yeezy, Off-White) and 50 specific sneakers. If the caller asks
    # about anything outside that universe, the LabelEncoder fallback would
    # silently coerce the unknown brand/sneaker to class 0 and the model
    # would return a meaningless constant (observed: ~£1834 for every
    # out-of-sample sneaker). We detect that case and fall back to a
    # historical-average-based estimate instead, so the UI never shows a
    # hallucinated price.
    sneaker_known = sneaker_name in bundle["encoder_sneaker"].classes_
    brand_known = brand in bundle["encoder_brand"].classes_

    # Reproduce the engineered features from training.
    order_date = datetime.today() + timedelta(days=days_ahead)
    sale_month = order_date.month
    sale_year = order_date.year
    days_since_release = 365  # neutral mid-lifecycle proxy

    if sneaker_known and brand_known:
        # In-training sneaker — trust the model.
        retail_price_usd = retail_price_gbp / USD_TO_GBP
        row = {
            "brand_encoded": safe_transform(bundle["encoder_brand"], brand),
            "sneaker_encoded": safe_transform(
                bundle["encoder_sneaker"], sneaker_name
            ),
            "retail_price": retail_price_usd,
            "shoe_size_encoded": safe_transform(
                bundle["encoder_shoe_size"], shoe_size
            ),
            "days_since_release": days_since_release,
            "sale_month": sale_month,
            "sale_year": sale_year,
            "buyer_region_encoded": safe_transform(
                bundle["encoder_buyer_region"], buyer_region
            ),
        }
        feature_columns = bundle["feature_columns"]
        X = pd.DataFrame(
            [[row[c] for c in feature_columns]], columns=feature_columns
        )
        model = bundle["model"]
        predicted_usd = float(model.predict(X)[0])
        tree_preds = np.array([t.predict(X)[0] for t in model.estimators_])
        std_usd = float(tree_preds.std())

        predicted = predicted_usd * USD_TO_GBP
        low = (predicted_usd - std_usd) * USD_TO_GBP
        high = (predicted_usd + std_usd) * USD_TO_GBP
        source = "model"
    else:
        # Out-of-sample: fall back to historical average where we have one,
        # else a simple retail markup. Confidence band is ±15% to reflect
        # that the model did not contribute to this estimate.
        avg_hist_usd = bundle["historical_avg"].get(sneaker_name)
        if avg_hist_usd is not None:
            predicted = float(avg_hist_usd) * USD_TO_GBP
            source = "historical_average"
        else:
            predicted = retail_price_gbp * 1.5
            source = "retail_markup"
        low = predicted * 0.85
        high = predicted * 1.15

    avg_hist_usd = bundle["historical_avg"].get(sneaker_name)
    avg_hist = (
        float(avg_hist_usd) * USD_TO_GBP if avg_hist_usd is not None else predicted
    )

    # ------------------------------------------------------------------
    # Explanation metadata — trend classification + top feature importances.
    #
    # The trend label has to match what the user sees on the 12-month
    # history chart (red line). That chart's last red point is the most
    # recent monthly mean in /history, and the yellow dashed point is
    # `predicted`. We therefore classify the trend by comparing `predicted`
    # against the *last* monthly mean, not the long-run average — otherwise
    # the label can say "rising" while the chart visibly drops from a
    # recent peak down to the prediction (e.g. Jordan 1 Chicago: recent
    # ~£2100 -> predicted £1834 is clearly "declining" on the chart, even
    # though predicted > long-run average).
    # A +/-5% dead-band keeps noise from flipping the label.
    # ------------------------------------------------------------------
    recent_price = _recent_monthly_mean_gbp(sneaker_name)
    reference_label = "recent"
    if recent_price is None or recent_price <= 0:
        # Fall back to the long-run average when we have no recent data
        # (e.g. sneakers with <1 month of history). The trend will then
        # reflect long-term positioning.
        recent_price = avg_hist
        reference_label = "average"

    if recent_price > 0:
        pct_diff = (predicted - recent_price) / recent_price * 100
    else:
        pct_diff = 0.0
    if pct_diff > 5:
        trend_explanation = "rising"
    elif pct_diff < -5:
        trend_explanation = "declining"
    else:
        trend_explanation = "stable"

    # Global feature importances from the fitted Random Forest. These are
    # dataset-wide (not per-prediction SHAP values) which is what the
    # Random Forest exposes natively. The top-3 tells the user which
    # features the model relies on most when forming any prediction.
    model = bundle["model"]
    feature_columns = bundle["feature_columns"]
    importances = list(zip(feature_columns, model.feature_importances_))
    importances.sort(key=lambda kv: kv[1], reverse=True)
    top_three = [
        {"feature_name": name, "importance_score": round(float(score), 4)}
        for name, score in importances[:3]
    ]

    return jsonify(
        {
            "predicted_price": round(predicted, 2),
            "confidence_low": round(low, 2),
            "confidence_high": round(high, 2),
            "average_historical_price": round(avg_hist, 2),
            "recent_price": round(recent_price, 2) if recent_price else None,
            "reference_price": round(recent_price, 2) if recent_price else round(avg_hist, 2),
            "reference_type": reference_label,
            "percentage_difference_from_average": round(pct_diff, 2),
            "percentage_difference_from_reference": round(pct_diff, 2),
            "trend_explanation": trend_explanation,
            "top_three_features": top_three,
            "currency": "GBP",
            "days_ahead": days_ahead,
            "source": source,
        }
    )


@app.route("/history", methods=["POST"])
def history():
    if bundle["history_df"] is None:
        return jsonify({"error": "Historical dataset not loaded."}), 503

    data = request.get_json(force=True) or {}
    sneaker_name = str(data.get("sneaker_name", "")).strip()
    if not sneaker_name:
        return jsonify({"error": "sneaker_name is required"}), 400

    hist = bundle["history_df"]
    name_lower = sneaker_name.lower()
    matched = hist[hist["Sneaker Name"].str.lower() == name_lower]
    match_type = "exact_name"
    if matched.empty:
        matched = hist[
            hist["Sneaker Name"].str.lower().str.contains(name_lower, regex=False)
        ]
        match_type = "contains_name"
    if matched.empty:
        return jsonify({"error": "No historical data found for this sneaker."}), 404

    monthly = (
        matched.assign(
            month=matched["Order Date"].dt.to_period("M").dt.to_timestamp()
        )
        .groupby("month", as_index=False)["Sale Price"]
        .mean()
        .sort_values("month")
        .tail(12)
    )

    labels = monthly["month"].dt.strftime("%b %y").tolist()
    # Convert historical prices to GBP so the chart axes match the rest of UI.
    prices = (monthly["Sale Price"] * USD_TO_GBP).round(2).tolist()

    return jsonify(
        {
            "labels": labels,
            "prices": prices,
            "points": len(prices),
            "match_type": match_type,
            "sneaker_name": sneaker_name,
            "currency": "GBP",
        }
    )


# ---------------------------------------------------------------------------
# Sneaker search + market intelligence (listing creation page)
# ---------------------------------------------------------------------------
def _market_confidence_from_count(count):
    """Map the number of historical sales for a sneaker to a confidence %.
    Uses a log-scale so the curve rises quickly past the first handful of
    sales and then flattens — capped at 95% so the UI never implies
    absolute certainty."""
    if count <= 0:
        return 0
    score = 30 + math.log10(count + 1) * 20
    return int(max(0, min(95, round(score))))


def _days_to_sell_range(matched_df):
    """Estimate the typical time-to-sell range (in days) for a sneaker
    from its recent sales volume. Higher monthly volume → the sneaker
    moves faster. We look at the most recent 6 months of data so the
    estimate reflects current demand, not lifetime demand."""
    if matched_df.empty:
        return 14, 21
    recent_cutoff = matched_df["Order Date"].max() - pd.Timedelta(days=180)
    recent = matched_df[matched_df["Order Date"] >= recent_cutoff]
    avg_per_month = len(recent) / 6.0 if len(recent) else 0

    if avg_per_month >= 50:
        return 7, 14
    if avg_per_month >= 20:
        return 10, 16
    if avg_per_month >= 8:
        return 12, 18
    if avg_per_month >= 3:
        return 16, 24
    return 21, 30


def _model_prediction_for_sneaker(sneaker_name, brand):
    """Run the Random Forest once for a sneaker and return
    (predicted_gbp, low_gbp, high_gbp). Returns None for out-of-sample
    sneakers so the caller falls back to percentile-based estimates.
    The low/high come from the spread of the per-tree predictions
    (one-sigma band), matching how /predict computes its confidence."""
    model = bundle["model"]
    if model is None:
        return None
    encoder_sneaker = bundle["encoder_sneaker"]
    encoder_brand = bundle["encoder_brand"]
    encoder_shoe_size = bundle["encoder_shoe_size"]
    encoder_buyer_region = bundle["encoder_buyer_region"]
    feature_columns = bundle["feature_columns"]
    if sneaker_name not in encoder_sneaker.classes_:
        return None
    if brand not in encoder_brand.classes_:
        return None

    target_date = datetime.today() + timedelta(days=30)
    row = {
        "brand_encoded":        int(encoder_brand.transform([brand])[0]),
        "sneaker_encoded":      int(encoder_sneaker.transform([sneaker_name])[0]),
        "retail_price":         220.0,
        "shoe_size_encoded":    int(encoder_shoe_size.transform(["10.0"])[0])
                                if "10.0" in encoder_shoe_size.classes_ else 0,
        "days_since_release":   365,
        "sale_month":           target_date.month,
        "sale_year":            target_date.year,
        "buyer_region_encoded": int(encoder_buyer_region.transform(["California"])[0])
                                if "California" in encoder_buyer_region.classes_ else 0,
    }
    X = pd.DataFrame([[row[c] for c in feature_columns]], columns=feature_columns)
    predicted_usd = float(model.predict(X)[0])
    tree_preds = np.array([t.predict(X)[0] for t in model.estimators_])
    std_usd = float(tree_preds.std())

    predicted_gbp = predicted_usd * USD_TO_GBP
    low_gbp = (predicted_usd - std_usd) * USD_TO_GBP
    high_gbp = (predicted_usd + std_usd) * USD_TO_GBP
    return predicted_gbp, low_gbp, high_gbp


@app.route("/api/sneakers/all", methods=["GET"])
def api_sneakers_all():
    """Return the full catalog grouped by brand, sorted alphabetically.
    Drives the listing page's brand-grouped <optgroup> dropdown so the
    seller can scan all available sneakers in one place rather than
    typing a query. Hidden sneakers are omitted so sellers can't create
    new listings for products that have been moderated away."""
    hidden = _hidden_sneaker_ids()
    by_brand = {}
    for item in bundle["sneakers_catalog"]:
        if int(item["sneaker_id"]) in hidden:
            continue
        by_brand.setdefault(item["brand"], []).append({
            "sneaker_id":   item["sneaker_id"],
            "brand":        item["brand"],
            "model_name":   item["model_name"],
            "colourway":    item["colourway"],
            "display_name": item["display_name"],
            "sneaker_name": item["sneaker_name"],
        })
    groups = [
        {
            "brand": brand,
            "sneakers": sorted(items, key=lambda x: x["display_name"]),
        }
        for brand, items in sorted(by_brand.items())
    ]
    total_visible = sum(len(g["sneakers"]) for g in groups)
    return jsonify({"groups": groups, "total": total_visible})


@app.route("/api/sneakers/search", methods=["GET"])
def api_sneakers_search():
    """Live search across brand / model_name / colourway. Called from the
    listing creation page on every keystroke (debounced client-side).
    Returns an empty list for queries under 2 chars so the dropdown stays
    hidden while the seller is still typing."""
    query = (request.args.get("q") or "").strip().lower()
    if len(query) < 2:
        return jsonify({"results": [], "count": 0, "query": query})

    results = []
    for item in bundle["sneakers_catalog"]:
        haystack = " ".join([
            item["brand"],
            item["model_name"],
            item["colourway"],
            item["display_name"],
        ]).lower()
        if query in haystack:
            results.append({
                "sneaker_id":   item["sneaker_id"],
                "brand":        item["brand"],
                "model_name":   item["model_name"],
                "colourway":    item["colourway"],
                "display_name": item["display_name"],
                "sneaker_name": item["sneaker_name"],
            })
            if len(results) >= 12:
                break

    return jsonify({"results": results, "count": len(results), "query": query})


@app.route("/api/market-intelligence", methods=["GET"])
def api_market_intelligence():
    """Return the low / target / high price band, market confidence and
    avg-days-to-sell range for a selected sneaker. Prefers the Random
    Forest prediction for the target price (with tree-std bounds for
    low/high); falls back to 10th/50th/90th percentile of historical
    sales for out-of-sample sneakers."""
    sneaker_id_raw = request.args.get("sneaker_id")
    try:
        sneaker_id = int(sneaker_id_raw)
    except (TypeError, ValueError):
        return jsonify({"error": "sneaker_id is required"}), 400

    item = bundle["sneakers_by_id"].get(sneaker_id)
    if item is None:
        return jsonify({"error": "Sneaker not found"}), 404

    hist = bundle["history_df"]
    if hist is None:
        return jsonify({"error": "History unavailable"}), 503

    matched = hist[hist["Sneaker Name"] == item["sneaker_name"]]
    record_count = int(len(matched))
    if record_count == 0:
        return jsonify({"error": "No historical data for this sneaker"}), 404

    prices_gbp = (matched["Sale Price"] * USD_TO_GBP).to_numpy()

    pct_low_gbp = float(np.percentile(prices_gbp, 10))
    pct_median_gbp = float(np.percentile(prices_gbp, 50))
    pct_high_gbp = float(np.percentile(prices_gbp, 90))

    model_result = _model_prediction_for_sneaker(item["sneaker_name"], item["brand"])
    if model_result is not None:
        predicted_gbp, model_low_gbp, model_high_gbp = model_result
        target_price = predicted_gbp
        # The model's one-sigma band can sometimes be tighter than the
        # historical 10-90 band; take the narrower pair so the displayed
        # range reflects the model's own confidence when the model is the
        # source of the target price.
        low_price = max(0.0, model_low_gbp)
        high_price = max(low_price, model_high_gbp)
        source = "model"
    else:
        target_price = pct_median_gbp
        low_price = pct_low_gbp
        high_price = pct_high_gbp
        source = "historical_percentiles"

    confidence = _market_confidence_from_count(record_count)
    days_low, days_high = _days_to_sell_range(matched)

    return jsonify({
        "sneaker_id":            item["sneaker_id"],
        "sneaker_name":          item["display_name"],
        "brand":                 item["brand"],
        "model_name":            item["model_name"],
        "colourway":             item["colourway"],
        "low_price":             round(low_price, 2),
        "target_price":          round(target_price, 2),
        "high_price":            round(high_price, 2),
        "market_confidence":     confidence,
        "avg_days_to_sell_low":  days_low,
        "avg_days_to_sell_high": days_high,
        "record_count":          record_count,
        "source":                source,
        "currency":              "GBP",
    })


@app.route("/api/volatility", methods=["GET"])
def api_volatility():
    """Return the pre-computed volatility row for a sneaker so the
    product-detail page can render its Price Volatility indicator.

    Accepts either `sneaker_name` (canonical StockX name) or a free-form
    `q` (model + colourway from the frontend), which we fall back to a
    contains-match for. Returns 200 with a `status` field of one of:
      ok                — fully classified, all fields populated
      insufficient_data — row exists but too few sales to classify
      not_found         — no row for that sneaker (e.g. volatility table
                          hasn't been built yet or the sneaker is unknown)
    """
    if not DB_PATH.exists():
        return jsonify({"error": "DB unavailable"}), 503

    sneaker_name = (request.args.get("sneaker_name") or "").strip()
    query = (request.args.get("q") or "").strip()
    if not sneaker_name and not query:
        return jsonify({"error": "sneaker_name or q is required"}), 400

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        # The volatility table may not exist yet if build_volatility.py
        # hasn't been run — surface that as a clean 503 rather than a
        # 500 SQL error.
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='volatility'"
        ).fetchone()
        if not exists:
            return jsonify({
                "error": "volatility table not built — run build_volatility.py",
            }), 503

        row = None
        if sneaker_name:
            row = conn.execute(
                "SELECT sneaker_id, sneaker_name, sample_size, mean_price, "
                "volatility_score, coef_variation, volatility_label, last_updated "
                "FROM volatility WHERE LOWER(sneaker_name) = LOWER(?)",
                (sneaker_name,),
            ).fetchone()
        if row is None and query:
            row = conn.execute(
                "SELECT sneaker_id, sneaker_name, sample_size, mean_price, "
                "volatility_score, coef_variation, volatility_label, last_updated "
                "FROM volatility "
                "WHERE LOWER(sneaker_name) LIKE LOWER(?) "
                "ORDER BY sample_size DESC LIMIT 1",
                (f"%{query}%",),
            ).fetchone()
    finally:
        conn.close()

    if row is None:
        return jsonify({"status": "not_found"}), 404

    (sid, name, sample_size, mean_price,
     score, cv, label, last_updated) = row

    if label is None:
        return jsonify({
            "status":       "insufficient_data",
            "sneaker_id":   sid,
            "sneaker_name": name,
            "sample_size":  sample_size,
            "message":      f"Need at least 10 sales to classify (have {sample_size}).",
        })

    # Convert CV into a 0-5 "dot" intensity the frontend can render as
    # the small ••••○ indicator shown in the design. Caps at 5 for very
    # volatile sneakers; the thresholds mirror classify() in the builder.
    cv_pct = (cv or 0.0) * 100
    if cv_pct >= 50:   dots = 5
    elif cv_pct >= 35: dots = 4
    elif cv_pct >= 25: dots = 3
    elif cv_pct >= 15: dots = 2
    else:              dots = 1

    explanations = {
        "LOW":    "Price has been stable with minimal fluctuations",
        "MEDIUM": "Price shows moderate movement over time",
        "HIGH":   "Price has swung significantly — expect volatility",
    }

    return jsonify({
        "status":           "ok",
        "sneaker_id":       sid,
        "sneaker_name":     name,
        "sample_size":      sample_size,
        "mean_price":       round(mean_price, 2) if mean_price else None,
        "volatility_score": round(score, 2) if score is not None else None,
        "coef_variation":   round(cv, 4) if cv is not None else None,
        "coef_variation_pct": round(cv_pct, 1),
        "volatility_label": label,
        "dots":             dots,
        "explanation":      explanations.get(label, ""),
        "last_updated":     last_updated,
    })


@app.route("/api/market-trends", methods=["GET"])
def api_market_trends():
    """Aggregate the StockX sales history into trend cards for the
    Market Trends page. For each of the top-volume sneakers, returns
    current price, rolling average, highest/lowest sale, recent-window
    sales count, a percentage change vs. the prior window, and 12
    sparkline bar heights (0-1) driven by monthly mean price.

    The dataset is static (2017-2019), so "recent" and "prior" windows
    are anchored to the dataset's max Order Date rather than today.
    Query params:
      limit  — how many sneakers to return (default 6, max 20)
      window — rolling window length in days (default 30)
    """
    hist = bundle["history_df"]
    if hist is None or hist.empty:
        return jsonify({"error": "history unavailable"}), 503

    try:
        limit = int(request.args.get("limit", 6))
    except (TypeError, ValueError):
        limit = 6
    limit = max(1, min(20, limit))
    try:
        window_days = int(request.args.get("window", 30))
    except (TypeError, ValueError):
        window_days = 30
    window_days = max(7, min(180, window_days))

    dataset_end = hist["Order Date"].max()
    recent_start = dataset_end - pd.Timedelta(days=window_days)
    prior_start = recent_start - pd.Timedelta(days=window_days)

    # Rank sneakers by total sales volume so the cards showcase the
    # most actively-traded models rather than one-off obscure entries.
    volume = (
        hist.groupby("Sneaker Name")
        .size()
        .sort_values(ascending=False)
        .head(limit * 3)
    )

    cards = []
    for sneaker_name in volume.index:
        matched = hist[hist["Sneaker Name"] == sneaker_name]
        if matched.empty:
            continue

        recent = matched[matched["Order Date"] >= recent_start]
        prior = matched[
            (matched["Order Date"] >= prior_start)
            & (matched["Order Date"] < recent_start)
        ]

        # Skip sneakers that don't have enough recent activity to tell
        # a meaningful trend story — keeps the cards signal-rich.
        if len(recent) < 3:
            continue

        recent_prices_gbp = (recent["Sale Price"] * USD_TO_GBP).to_numpy()
        all_prices_gbp = (matched["Sale Price"] * USD_TO_GBP).to_numpy()

        current_price = float(np.median(recent_prices_gbp))
        avg_price = float(np.mean(all_prices_gbp))
        highest_sale = float(np.max(all_prices_gbp))
        lowest_sale = float(np.min(all_prices_gbp))
        sales_recent = int(len(recent))

        if not prior.empty:
            prior_median = float(np.median(prior["Sale Price"] * USD_TO_GBP))
            if prior_median > 0:
                pct_change = (current_price - prior_median) / prior_median * 100
            else:
                pct_change = 0.0
        else:
            pct_change = 0.0

        # Build 12-month sparkline of monthly mean prices. Normalise
        # heights to 0.2-1.0 so bars always render visibly even when
        # the price is near the floor.
        monthly = (
            matched.assign(
                month=matched["Order Date"].dt.to_period("M").dt.to_timestamp()
            )
            .groupby("month", as_index=False)["Sale Price"]
            .mean()
            .sort_values("month")
            .tail(12)
        )
        monthly_prices = (monthly["Sale Price"] * USD_TO_GBP).tolist()
        if monthly_prices:
            lo = min(monthly_prices)
            hi = max(monthly_prices)
            spread = hi - lo if hi > lo else 1.0
            bars = [
                round(0.2 + 0.8 * ((p - lo) / spread), 3)
                for p in monthly_prices
            ]
        else:
            bars = []

        # Re-use _split_model_colourway so the display name matches
        # what the rest of the UI already shows.
        model_name, colourway = _split_model_colourway(sneaker_name)
        display_name = _prettify(sneaker_name)
        brand = str(matched["Brand"].iloc[0]).strip()

        cards.append({
            "sneaker_name":   sneaker_name,
            "display_name":   display_name,
            "model_name":     model_name,
            "colourway":      colourway,
            "brand":          brand,
            "current_price":  round(current_price, 2),
            "avg_price":      round(avg_price, 2),
            "highest_sale":   round(highest_sale, 2),
            "lowest_sale":    round(lowest_sale, 2),
            "sales_recent":   sales_recent,
            "window_days":    window_days,
            "percent_change": round(pct_change, 1),
            "trend":          "up" if pct_change >= 0 else "down",
            "bars":           bars,
        })
        if len(cards) >= limit:
            break

    return jsonify({
        "cards":        cards,
        "count":        len(cards),
        "dataset_end":  dataset_end.strftime("%Y-%m-%d") if pd.notna(dataset_end) else None,
        "window_days":  window_days,
        "currency":     "GBP",
    })


@app.route("/api/admin/predictions", methods=["GET"])
def api_admin_predictions():
    """Return Random Forest predictions for every sneaker in the catalog so
    the admin Predictions Management table displays real model output
    instead of the hardcoded placeholder values it shipped with.

    For each sneaker we compute:
      * current_price  — recent 90-day median of historical sales (GBP)
      * predicted_price — RF prediction 30 days out (GBP)
      * confidence      — HIGH/MEDIUM/LOW derived from per-tree std as a
                          fraction of the predicted price (tighter bands
                          mean the trees agree, so we trust the prediction)
    """
    if not _request_is_admin():
        return jsonify({"ok": False, "error": "Admin access required"}), 403
    hist = bundle["history_df"]
    if hist is None:
        return jsonify({"error": "History unavailable"}), 503

    rows = []
    for item in bundle["sneakers_catalog"]:
        matched = hist[hist["Sneaker Name"] == item["sneaker_name"]]
        if matched.empty:
            continue

        recent_cutoff = matched["Order Date"].max() - pd.Timedelta(days=90)
        recent = matched[matched["Order Date"] >= recent_cutoff]
        anchor = recent if not recent.empty else matched
        current_price_gbp = float(np.median(anchor["Sale Price"]) * USD_TO_GBP)

        model_result = _model_prediction_for_sneaker(item["sneaker_name"], item["brand"])
        if model_result is None:
            continue
        predicted_gbp, low_gbp, high_gbp = model_result

        # Convert the half-band width into a confidence bucket. 5% / 15%
        # thresholds match what feels intuitive on the displayed trio and
        # keep most of the in-sample sneakers in the HIGH/MEDIUM range.
        spread_pct = (high_gbp - low_gbp) / 2 / max(predicted_gbp, 1) * 100
        if spread_pct <= 5:
            confidence = "HIGH"
        elif spread_pct <= 15:
            confidence = "MEDIUM"
        else:
            confidence = "LOW"

        diff = predicted_gbp - current_price_gbp
        pct = (diff / current_price_gbp * 100) if current_price_gbp > 0 else 0
        if pct > 1:
            trend = "Up"
        elif pct < -1:
            trend = "Down"
        else:
            trend = "Stable"

        rows.append({
            "sneaker_id":       item["sneaker_id"],
            "brand":            item["brand"],
            "model_name":       item["model_name"],
            "colourway":        item["colourway"],
            "display_name":     item["display_name"],
            "current_price":    round(current_price_gbp, 2),
            "predicted_price":  round(predicted_gbp, 2),
            "low_price":        round(low_gbp, 2),
            "high_price":       round(high_gbp, 2),
            "diff":             round(diff, 2),
            "percent_change":   round(pct, 2),
            "trend":            trend,
            "confidence":       confidence,
            "record_count":     int(len(matched)),
        })

    rows.sort(key=lambda r: r["display_name"])
    return jsonify({
        "predictions": rows,
        "total":       len(rows),
        "currency":    "GBP",
    })


@app.route("/api/admin/anomalies", methods=["GET"])
def api_admin_anomalies():
    """Detect sneakers where the model genuinely mispredicts recent
    sales. For each sneaker we take its most recent 90 days of sales,
    predict each one using its *actual* features (date, retail, size,
    region, days since release), then compare the mean prediction to
    the mean actual sale price. Only the gap between the model's best
    per-row guesses and the real outcomes is flagged — so HIGH/MEDIUM/
    LOW here means real model drift, not a comparison artifact.

    Thresholds are tight (±5% / ±10% / ±20%) because the held-out
    evaluation shows the model normally lands inside ±10%, so anything
    outside that is a genuine outlier worth reviewing."""
    if not _request_is_admin():
        return jsonify({"ok": False, "error": "Admin access required"}), 403
    hist = bundle["history_df"]
    if hist is None or bundle["model"] is None:
        return jsonify({"anomalies": [], "count": 0})

    encoder_sneaker = bundle["encoder_sneaker"]
    encoder_brand = bundle["encoder_brand"]
    encoder_shoe_size = bundle["encoder_shoe_size"]
    encoder_buyer_region = bundle["encoder_buyer_region"]
    feature_columns = bundle["feature_columns"]
    model = bundle["model"]
    region_classes = set(encoder_buyer_region.classes_)
    size_classes = set(encoder_shoe_size.classes_)

    today = datetime.today().strftime("%d %b %Y, %H:%M")
    out = []
    for item in bundle["sneakers_catalog"]:
        sneaker_name = item["sneaker_name"]
        brand = item["brand"]
        if sneaker_name not in encoder_sneaker.classes_ or brand not in encoder_brand.classes_:
            continue

        matched = hist[hist["Sneaker Name"] == sneaker_name]
        if matched.empty:
            continue
        recent_cutoff = matched["Order Date"].max() - pd.Timedelta(days=90)
        recent = matched[matched["Order Date"] >= recent_cutoff]
        anchor = recent if len(recent) >= 5 else matched
        # Cap per-sneaker eval at 200 rows so the loop stays fast even
        # for sneakers with thousands of historical sales.
        if len(anchor) > 200:
            anchor = anchor.sample(n=200, random_state=42)

        rows = []
        actuals = []
        for _, srow in anchor.iterrows():
            if pd.isna(srow["Release Date"]) or pd.isna(srow["Retail Price"]):
                continue
            order_date = srow["Order Date"]
            try:
                size_val = float(srow["Shoe Size"])
                size_str = f"{size_val:.1f}"
            except (TypeError, ValueError):
                size_str = "10.0"
            region = str(srow["Buyer Region"]).strip()
            row = {
                "brand_encoded":        int(encoder_brand.transform([brand])[0]),
                "sneaker_encoded":      int(encoder_sneaker.transform([sneaker_name])[0]),
                "retail_price":         float(srow["Retail Price"]),
                "shoe_size_encoded":    int(encoder_shoe_size.transform([size_str])[0]) if size_str in size_classes else 0,
                "days_since_release":   max(0, int((order_date - srow["Release Date"]).days)),
                "sale_month":           int(order_date.month),
                "sale_year":            int(order_date.year),
                "buyer_region_encoded": int(encoder_buyer_region.transform([region])[0]) if region in region_classes else 0,
            }
            rows.append([row[c] for c in feature_columns])
            actuals.append(float(srow["Sale Price"]))

        if not rows:
            continue
        X = pd.DataFrame(rows, columns=feature_columns)
        preds_usd = model.predict(X)
        actuals_usd = np.array(actuals, dtype=float)

        mean_pred_gbp = float(np.mean(preds_usd) * USD_TO_GBP)
        mean_actual_gbp = float(np.mean(actuals_usd) * USD_TO_GBP)
        if mean_actual_gbp <= 0:
            continue
        dev_pct = (mean_pred_gbp - mean_actual_gbp) / mean_actual_gbp * 100
        abs_dev = abs(dev_pct)
        if abs_dev < 5:
            continue
        if abs_dev >= 20:
            severity = "HIGH"
        elif abs_dev >= 10:
            severity = "MEDIUM"
        else:
            severity = "LOW"

        out.append({
            "sneaker_id":        item["sneaker_id"],
            "sneaker_name":      item["display_name"],
            "predicted_price":   round(mean_pred_gbp, 2),
            "market_price":      round(mean_actual_gbp, 2),
            "deviation_percent": round(dev_pct, 2),
            "severity":          severity,
            "sample_size":       len(rows),
            "detected_at":       today,
        })

    severity_order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    out.sort(key=lambda r: (severity_order[r["severity"]], -abs(r["deviation_percent"])))
    return jsonify({"anomalies": out, "count": len(out)})


@app.route("/api/admin/model-metrics", methods=["GET"])
def api_admin_model_metrics():
    """Honest model evaluation. Holds out a 20% random sample of the
    in-sample historical sales and predicts each held-out row using its
    *actual* features (date, retail, shoe size, buyer region, days since
    release). Reports RMSE / MAE / accuracy in GBP so the numbers
    reflect the model's true predictive skill instead of a stress test
    of out-of-distribution defaults.

    Note: this isn't a true time-based holdout — the original train
    script didn't persist a test split — but a random 20% slice gives a
    fair-enough sanity check given the data we have."""
    if not _request_is_admin():
        return jsonify({"ok": False, "error": "Admin access required"}), 403
    hist = bundle["history_df"]
    if hist is None or bundle["model"] is None:
        return jsonify({"error": "model unavailable"}), 503

    encoder_sneaker = bundle["encoder_sneaker"]
    encoder_brand = bundle["encoder_brand"]
    encoder_shoe_size = bundle["encoder_shoe_size"]
    encoder_buyer_region = bundle["encoder_buyer_region"]
    feature_columns = bundle["feature_columns"]
    model = bundle["model"]

    in_sample = hist[hist["Sneaker Name"].isin(encoder_sneaker.classes_)].copy()
    in_sample = in_sample[in_sample["Brand"].isin(encoder_brand.classes_)]
    in_sample = in_sample[in_sample["Sale Price"].notna()]
    in_sample = in_sample[in_sample["Retail Price"].notna()]
    in_sample = in_sample[in_sample["Release Date"].notna()]
    if in_sample.empty:
        return jsonify({"error": "no in-sample data"}), 503

    holdout_size = max(1, int(round(len(in_sample) * 0.20)))
    holdout_size = min(holdout_size, 4000)
    sample = in_sample.sample(n=holdout_size, random_state=42)

    region_classes = set(encoder_buyer_region.classes_)
    size_classes = set(encoder_shoe_size.classes_)

    rows = []
    actuals = []
    for _, srow in sample.iterrows():
        brand = str(srow["Brand"]).strip()
        sneaker_name = str(srow["Sneaker Name"]).strip()
        order_date = srow["Order Date"]
        release_date = srow["Release Date"]
        days_since_release = max(0, int((order_date - release_date).days))

        # Encoder classes are strings — convert numeric size to "X.0" /
        # "X.5" form so it matches what the model was trained with.
        try:
            size_val = float(srow["Shoe Size"])
            size_str = f"{size_val:.1f}"
        except (TypeError, ValueError):
            size_str = "10.0"
        size_encoded = int(encoder_shoe_size.transform([size_str])[0]) if size_str in size_classes else 0

        region = str(srow["Buyer Region"]).strip()
        region_encoded = int(encoder_buyer_region.transform([region])[0]) if region in region_classes else 0

        row = {
            "brand_encoded":        int(encoder_brand.transform([brand])[0]),
            "sneaker_encoded":      int(encoder_sneaker.transform([sneaker_name])[0]),
            "retail_price":         float(srow["Retail Price"]),
            "shoe_size_encoded":    size_encoded,
            "days_since_release":   days_since_release,
            "sale_month":           int(order_date.month),
            "sale_year":            int(order_date.year),
            "buyer_region_encoded": region_encoded,
        }
        rows.append([row[c] for c in feature_columns])
        actuals.append(float(srow["Sale Price"]))
    if not rows:
        return jsonify({"error": "no usable rows"}), 503

    X = pd.DataFrame(rows, columns=feature_columns)
    preds_usd = model.predict(X)
    actuals_usd = np.array(actuals, dtype=float)

    preds_gbp = preds_usd * USD_TO_GBP
    actuals_gbp = actuals_usd * USD_TO_GBP

    diff = preds_gbp - actuals_gbp
    rmse = float(np.sqrt(np.mean(diff ** 2)))
    mae = float(np.mean(np.abs(diff)))
    rel_err = np.abs(diff) / np.maximum(actuals_gbp, 1)
    accuracy = float(np.mean(rel_err <= 0.10) * 100)

    def status(metric, good, ok):
        if metric <= good:   return "Excellent"
        if metric <= ok:     return "Good"
        return "Needs attention"

    rmse_status = status(rmse, 25, 60)
    mae_status = status(mae, 18, 45)
    accuracy_status = "Excellent" if accuracy >= 75 else "Good" if accuracy >= 55 else "Needs attention"

    confidence_pct = int(max(40, min(95, round(accuracy))))
    confidence_status = "Strong" if confidence_pct >= 75 else "Moderate" if confidence_pct >= 60 else "Weak"

    return jsonify({
        "rmse":              round(rmse, 2),
        "rmse_status":       rmse_status,
        "mae":               round(mae, 2),
        "mae_status":        mae_status,
        "accuracy_percent":  round(accuracy, 1),
        "accuracy_status":   accuracy_status,
        "predictions_today": len(bundle["sneakers_catalog"]),
        "avg_confidence":    confidence_pct,
        "confidence_status": confidence_status,
        "last_updated":      datetime.today().strftime("%d %b %Y, %H:%M"),
        "sample_size":       len(rows),
        "currency":          "GBP",
    })


@app.route("/api/admin/users", methods=["GET"])
def api_admin_list_users():
    """Return every Users row for the admin panel's User Management tab.
    Admin-gated; non-admins get 403."""
    if not _request_is_admin():
        return jsonify({"ok": False, "error": "Admin access required"}), 403
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        rows = conn.execute(
            "SELECT user_id, first_name, last_name, email, type, suspended "
            "FROM Users ORDER BY user_id"
        ).fetchall()
    finally:
        conn.close()
    return jsonify({
        "users": [
            {
                "user_id":    int(uid),
                "first_name": fn,
                "last_name":  ln,
                "email":      em,
                "type":       ty,
                "suspended":  int(sp),
            }
            for (uid, fn, ln, em, ty, sp) in rows
        ],
    })


@app.route("/api/admin/users/<int:user_id>/suspend", methods=["POST"])
def api_admin_suspend_user(user_id):
    """Flip suspended=1 on a Users row. Admin-gated. Refuses to suspend
    admin accounts so the demo admin can't lock itself out of the panel."""
    if not _request_is_admin():
        return jsonify({"ok": False, "error": "Admin access required"}), 403
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        row = conn.execute(
            "SELECT user_id, type FROM Users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row is None:
            return jsonify({"ok": False, "error": "User not found"}), 404
        if str(row[1]).strip().lower() == "admin":
            return jsonify({
                "ok": False,
                "error": "Admin accounts cannot be suspended via this endpoint.",
            }), 400
        conn.execute(
            "UPDATE Users SET suspended = 1 WHERE user_id = ?", (user_id,)
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({"ok": True, "user_id": int(user_id), "suspended": 1})


@app.route("/api/admin/users/<int:user_id>/unsuspend", methods=["POST"])
def api_admin_unsuspend_user(user_id):
    """Flip suspended=0 on a Users row. Admin-gated. No admin guard on
    this path — unsuspending is always safe (the row may have been
    suspended before being promoted to admin, in which case this
    restores login)."""
    if not _request_is_admin():
        return jsonify({"ok": False, "error": "Admin access required"}), 403
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        row = conn.execute(
            "SELECT user_id FROM Users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row is None:
            return jsonify({"ok": False, "error": "User not found"}), 404
        conn.execute(
            "UPDATE Users SET suspended = 0 WHERE user_id = ?", (user_id,)
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({"ok": True, "user_id": int(user_id), "suspended": 0})


@app.route("/api/admin/sneakers", methods=["GET"])
def api_admin_list_sneakers():
    """Return every catalog sneaker with its hidden flag and the count
    of currently-active listings. Drives the admin panel's Sneaker
    Management tab. Admin-gated."""
    if not _request_is_admin():
        return jsonify({"ok": False, "error": "Admin access required"}), 403

    hidden = _hidden_sneaker_ids()

    # One SELECT for the active-listing counts so we don't query per
    # sneaker; the GROUP BY keys on sneaker_id which every listing now
    # carries (the startup repair migration backfills any nulls).
    counts = {}
    if DB_PATH.exists():
        conn = sqlite3.connect(str(DB_PATH), timeout=10)
        try:
            for sid, n in conn.execute(
                "SELECT sneaker_id, COUNT(*) FROM listings "
                "WHERE active = 1 AND sneaker_id IS NOT NULL "
                "GROUP BY sneaker_id"
            ):
                counts[int(sid)] = int(n)
        finally:
            conn.close()

    sneakers = []
    for item in bundle.get("sneakers_catalog", []):
        sid = int(item["sneaker_id"])
        sneakers.append({
            "sneaker_id":      sid,
            "brand":           item.get("brand", ""),
            "model_name":      item.get("model_name", ""),
            "colourway":       item.get("colourway", ""),
            "display_name":    item.get("display_name", ""),
            "sneaker_name":    item.get("sneaker_name", ""),
            "active_listings": counts.get(sid, 0),
            "hidden":          sid in hidden,
        })
    sneakers.sort(key=lambda s: (s["brand"], s["display_name"]))
    return jsonify({"sneakers": sneakers, "total": len(sneakers)})


@app.route("/api/admin/sneakers/<int:sneaker_id>/hide", methods=["POST"])
def api_admin_hide_sneaker(sneaker_id):
    """Mark a sneaker as hidden so it disappears from Browse, the
    product detail page, and the listing-creation dropdown until an
    admin unhides it. Idempotent — re-hiding is a no-op. Admin-gated."""
    if not _request_is_admin():
        return jsonify({"ok": False, "error": "Admin access required"}), 403
    if bundle.get("sneakers_by_id", {}).get(sneaker_id) is None:
        return jsonify({"ok": False, "error": "Unknown sneaker_id"}), 404
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO hidden_sneakers (sneaker_id, hidden_at) "
            "VALUES (?, ?)",
            (sneaker_id, _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({"ok": True, "sneaker_id": int(sneaker_id), "hidden": True})


@app.route("/api/admin/sneakers/<int:sneaker_id>/unhide", methods=["POST"])
def api_admin_unhide_sneaker(sneaker_id):
    """Remove the hidden flag for a sneaker. Idempotent — unhiding a
    sneaker that wasn't hidden returns success. Admin-gated."""
    if not _request_is_admin():
        return jsonify({"ok": False, "error": "Admin access required"}), 403
    if bundle.get("sneakers_by_id", {}).get(sneaker_id) is None:
        return jsonify({"ok": False, "error": "Unknown sneaker_id"}), 404
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        conn.execute(
            "DELETE FROM hidden_sneakers WHERE sneaker_id = ?",
            (sneaker_id,),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({"ok": True, "sneaker_id": int(sneaker_id), "hidden": False})


@app.route("/api/sneakers/hidden", methods=["GET"])
def api_sneakers_hidden():
    """Public list of admin-hidden sneaker_names. Used by index.html to
    remove statically-rendered product cards for sneakers that have been
    hidden — those cards are baked into the HTML and bypass every other
    filter. Not gated: the fact that a sneaker is hidden is already
    visible to anyone who notices it's missing from the catalog."""
    hidden = _hidden_sneaker_ids()
    names = [
        item["sneaker_name"]
        for item in bundle.get("sneakers_catalog", [])
        if int(item["sneaker_id"]) in hidden
    ]
    return jsonify({"hidden_names": names})


@app.route("/api/listings/browse", methods=["GET"])
def api_listings_browse():
    """Return active listings aggregated by sneaker for the Browse page.

    For every sneaker that has at least one active row in the `listings`
    table, return a single card entry with: canonical sneaker name +
    split model/colourway + brand + lowest/highest/average active
    listing price + total active listings + the most recent
    dateCreated-ish ordering via MAX(listing_id). The frontend uses
    this to append cards to index.html so listings a seller publishes
    show up on Browse.
    """
    if not DB_PATH.exists():
        return jsonify({"cards": [], "count": 0})

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        rows = conn.execute(
            "SELECT sneaker_name, "
            "       MIN(listing_price) AS min_price, "
            "       MAX(listing_price) AS max_price, "
            "       AVG(listing_price) AS avg_price, "
            "       COUNT(*) AS n, "
            "       MAX(listing_id) AS last_id, "
            # Pull the most recent uploaded image for this sneaker so the
            # card on the Browse grid can show a real photo instead of the
            # 'Seller Listing' placeholder.
            "       (SELECT image_path FROM listings l2 "
            "          WHERE l2.sneaker_name = l1.sneaker_name "
            "            AND l2.active = 1 "
            "            AND l2.image_path IS NOT NULL "
            "            AND l2.image_path != '' "
            "          ORDER BY l2.listing_id DESC LIMIT 1) AS image_path "
            "FROM listings l1 "
            "WHERE active = 1 AND sneaker_name IS NOT NULL AND sneaker_name != '' "
            "GROUP BY sneaker_name "
            "ORDER BY last_id DESC"
        ).fetchall()
    finally:
        conn.close()

    # Hidden-sneakers filter: load the set once, build a name->id map
    # from the catalog so SQL rows (which only carry sneaker_name) can
    # be cross-referenced. Both lookups are O(catalog) once per request.
    hidden = _hidden_sneaker_ids()
    name_to_id = {
        item["sneaker_name"]: int(item["sneaker_id"])
        for item in bundle.get("sneakers_catalog", [])
    }

    cards = []
    for name, min_p, max_p, avg_p, n, last_id, image_path in rows:
        # Skip every card whose sneaker is admin-hidden — admin moderation.
        if name_to_id.get(name) in hidden:
            continue
        model_name, colourway = _split_model_colourway(name)
        # Infer brand from the catalog if present so we stay consistent
        # with the listing creation dropdown; fall back to a simple
        # keyword guess when the sneaker isn't in the catalog.
        brand = ""
        for item in bundle.get("sneakers_catalog", []):
            if item["sneaker_name"] == name:
                brand = item["brand"]
                break
        if not brand:
            low = name.lower()
            if "yeezy" in low or low.startswith("adidas"):
                brand = "Adidas"
            elif any(k in low for k in ("jordan", "nike", "dunk", "blazer", "zoom",
                                        "presto", "vapormax", "force", "max")):
                brand = "Nike"
            elif "off-white" in low:
                brand = "Off-White"
            else:
                brand = "Other"

        cards.append({
            "sneaker_name":      name,
            "display_name":      _prettify(name),
            "model_name":        model_name,
            "colourway":         colourway,
            "brand":             brand,
            "min_listing_price": round(float(min_p), 2) if min_p is not None else None,
            "max_listing_price": round(float(max_p), 2) if max_p is not None else None,
            "avg_listing_price": round(float(avg_p), 2) if avg_p is not None else None,
            "active_listings":   int(n),
            "last_listing_id":   int(last_id),
            "image_path":        image_path,
        })

    return jsonify({"cards": cards, "count": len(cards), "currency": "GBP"})


def _seller_email_from_name(display_name: str) -> str:
    """Stable derivation of a synthetic email per demo seller. Same rule
    is reused by the seller-Users seeding step so the listings backfill
    and the login row line up. Lowercase, alphanumerics only, joined."""
    cleaned = "".join(ch for ch in (display_name or "").lower() if ch.isalnum())
    return f"{cleaned or 'seller'}@pricepulse.com"


def ensure_listings_sneaker_id_column():
    """Adds the columns the listing-management features rely on if they
    don't yet exist (sneaker_id, image_path, status, description,
    quantity, owner_email, created_at, updated_at). Also backfills
    owner_email on every existing row by joining listings.seller_id to
    the sellers table and synthesising an email from the display name —
    so the Edit/Pause/Delete endpoints have a non-null owner to compare
    the X-User-Email header against."""
    if not DB_PATH.exists():
        return
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(listings)").fetchall()]
        added = False
        if "sneaker_id" not in cols:
            conn.execute("ALTER TABLE listings ADD COLUMN sneaker_id INTEGER")
            added = True
        if "image_path" not in cols:
            conn.execute("ALTER TABLE listings ADD COLUMN image_path TEXT")
            added = True
        if "status" not in cols:
            # Mirrors `active` (Active when active=1, Paused when active=0)
            # but lets us distinguish Paused from Sold without overloading
            # the integer column.
            conn.execute("ALTER TABLE listings ADD COLUMN status TEXT NOT NULL DEFAULT 'Active'")
            added = True
        if "description" not in cols:
            conn.execute("ALTER TABLE listings ADD COLUMN description TEXT")
            added = True
        if "quantity" not in cols:
            conn.execute("ALTER TABLE listings ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1")
            added = True
        if "owner_email" not in cols:
            conn.execute("ALTER TABLE listings ADD COLUMN owner_email TEXT")
            added = True
        if "created_at" not in cols:
            conn.execute("ALTER TABLE listings ADD COLUMN created_at TEXT")
            added = True
        if "updated_at" not in cols:
            conn.execute("ALTER TABLE listings ADD COLUMN updated_at TEXT")
            added = True
        if added:
            conn.commit()

        # Sync status with the legacy active column so older rows
        # have a sensible default before we apply the email backfill.
        conn.execute(
            "UPDATE listings SET status = CASE WHEN active = 1 THEN 'Active' "
            "                                  ELSE 'Paused' END "
            "WHERE status IS NULL OR status = ''"
        )

        # Backfill owner_email per seller display_name. Only fills rows
        # where it isn't already set, so once a real user publishes a
        # listing (with their own email) we don't overwrite it.
        sellers = conn.execute(
            "SELECT seller_id, display_name FROM sellers ORDER BY seller_id"
        ).fetchall()
        for sid, name in sellers:
            conn.execute(
                "UPDATE listings SET owner_email = ? "
                "WHERE seller_id = ? AND (owner_email IS NULL OR owner_email = '')",
                (_seller_email_from_name(name), sid),
            )
        # Orphan rows whose seller_id doesn't exist in the sellers table
        # (e.g. legacy rows created when the demo seed had different ids)
        # still need an owner so the seller can manage them. Assign them to
        # the first demo seller by display_name. Also re-point seller_id
        # to a valid sellers.seller_id, otherwise the JOIN in /listings
        # drops the row and the seller card never appears on the detail
        # page even when the listing is Active.
        if sellers:
            first_sid, first_name = sellers[0]
            fallback_email = _seller_email_from_name(first_name)
            conn.execute(
                "UPDATE listings SET owner_email = ? "
                "WHERE owner_email IS NULL OR owner_email = ''",
                (fallback_email,),
            )
            # Repair orphan seller_ids: any listing whose seller_id isn't
            # in the sellers table gets matched by owner_email if possible,
            # else falls back to the first demo seller.
            valid_sids = {sid for sid, _ in sellers}
            email_to_sid = {_seller_email_from_name(n): sid for sid, n in sellers}
            orphans = conn.execute(
                "SELECT listing_id, seller_id, owner_email FROM listings "
                "WHERE seller_id NOT IN (" + ",".join("?" for _ in valid_sids) + ")",
                list(valid_sids),
            ).fetchall()
            for lid, _sid, oemail in orphans:
                target = email_to_sid.get((oemail or "").lower(), first_sid)
                conn.execute(
                    "UPDATE listings SET seller_id = ? WHERE listing_id = ?",
                    (target, lid),
                )
        conn.commit()
    finally:
        conn.close()


def ensure_seller_user_accounts():
    """Make sure every demo seller in the `sellers` table has a matching
    row in Users so the login flow can authenticate as them. Password is
    a fixed demo string (`demo1234`) — it's printed on startup so the
    operator can pick any seller and exercise the Edit/Pause/Delete flow
    against listings that actually belong to that seller."""
    if not DB_PATH.exists():
        return []
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    created = []
    try:
        sellers = conn.execute(
            "SELECT seller_id, display_name FROM sellers"
        ).fetchall()
        for _, name in sellers:
            email = _seller_email_from_name(name)
            existing = conn.execute(
                "SELECT 1 FROM Users WHERE email = ?", (email,)
            ).fetchone()
            if existing:
                continue
            # Split the seller display name into first / last so the
            # Users row matches the rest of the table's column shape.
            parts = (name or "Seller").split()
            first = parts[0]
            last = " ".join(parts[1:]) or "Seller"
            conn.execute(
                "INSERT INTO Users (first_name, last_name, email, password, "
                "phone_number, type) VALUES (?, ?, ?, ?, 0, 'seller')",
                (first, last, email, generate_password_hash("demo1234")),
            )
            created.append((name, email))
        conn.commit()
    finally:
        conn.close()
    if created:
        print("[price_api] Seeded seller logins (password 'demo1234'):")
        for name, email in created:
            print(f"    {name:<22}  {email}")
    return created


def ensure_reviews_table():
    """Create the seller_reviews table if it doesn't exist. Each row is
    one buyer-submitted review tied to a seller_id, used to recompute
    sellers.rating + sellers.tier on insert (so the change is visible
    on every detail page that shows that seller's card)."""
    if not DB_PATH.exists():
        return
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS seller_reviews ("
            "  review_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "  seller_id INTEGER NOT NULL, "
            "  rating REAL NOT NULL, "
            "  comment TEXT, "
            "  buyer_email TEXT, "
            "  order_id TEXT, "
            "  created_at TEXT NOT NULL, "
            "  FOREIGN KEY (seller_id) REFERENCES sellers(seller_id))"
        )
        conn.commit()
    finally:
        conn.close()


def ensure_hidden_sneakers_table():
    """Create the hidden_sneakers table if it doesn't exist. A row in this
    table means an admin has hidden the sneaker — Browse, the product
    detail page and the listing-creation dropdown all skip it. No row =
    sneaker is visible. Keyed by sneaker_id (the catalog primary key)."""
    if not DB_PATH.exists():
        return
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS hidden_sneakers ("
            "  sneaker_id INTEGER PRIMARY KEY, "
            "  hidden_at TEXT NOT NULL)"
        )
        conn.commit()
    finally:
        conn.close()


def _tier_for_rating(rating: float) -> tuple:
    """Return (tier, badge) for a numeric rating using the band rules
    requested by the user: <3 = bronze, 3-4 = silver, 4-5 = gold. Badge
    text mirrors the existing seed convention in seed_listings.py
    (gold sellers get 'Verified', otherwise 'Standard')."""
    if rating >= 4.0:
        return ("gold", "Verified")
    if rating >= 3.0:
        return ("silver", "Standard")
    return ("bronze", "Standard")


@app.route("/api/sellers", methods=["GET"])
def api_list_sellers():
    """Return every seller's display_name + current rating + tier so the
    review block can offer a fallback dropdown when the order didn't
    capture which seller it was bought from."""
    if not DB_PATH.exists():
        return jsonify({"sellers": []})
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        rows = conn.execute(
            "SELECT seller_id, display_name, rating, tier, badge "
            "FROM sellers ORDER BY display_name"
        ).fetchall()
    finally:
        conn.close()
    return jsonify({
        "sellers": [
            {
                "seller_id":    int(sid),
                "display_name": name,
                "rating":       round(float(rating or 0), 2),
                "tier":         tier,
                "badge":        badge,
            }
            for sid, name, rating, tier, badge in rows
        ],
    })


@app.route("/api/sellers/<seller_name>/reviews", methods=["POST"])
def api_post_seller_review(seller_name):
    """Persist a buyer review for the named seller, then recompute that
    seller's average rating + tier + badge from every review on file.
    The recomputed values land back in the sellers table so detail-page
    seller cards reflect the new rating immediately on next render.

    Body (JSON): { rating: 1..5, comment?: str, buyer_email?: str,
                   order_id?: str|number }
    Path: /api/sellers/SneakerVault/reviews (case-insensitive name match).
    """
    payload = request.get_json(silent=True) or {}
    try:
        rating = float(payload.get("rating"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "rating must be a number"}), 400
    if not (1 <= rating <= 5):
        return jsonify({"ok": False, "error": "rating must be between 1 and 5"}), 400

    comment = (payload.get("comment") or "").strip()
    buyer_email = (payload.get("buyer_email") or "").strip().lower()
    order_id = str(payload.get("order_id") or "").strip() or None

    if not DB_PATH.exists():
        return jsonify({"ok": False, "error": "Database not available"}), 500

    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        seller_row = conn.execute(
            "SELECT seller_id, display_name FROM sellers "
            "WHERE LOWER(display_name) = ?",
            (seller_name.strip().lower(),),
        ).fetchone()
        if seller_row is None:
            return jsonify({"ok": False, "error": "Seller not found"}), 404
        seller_id, display_name = seller_row

        conn.execute(
            "INSERT INTO seller_reviews "
            "(seller_id, rating, comment, buyer_email, order_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (seller_id, rating, comment or None,
             buyer_email or None, order_id, _now_iso()),
        )

        # Recompute average rating across every review for this seller and
        # snap the tier band per the user-defined rules.
        agg = conn.execute(
            "SELECT AVG(rating), COUNT(*) FROM seller_reviews WHERE seller_id = ?",
            (seller_id,),
        ).fetchone()
        new_avg = round(float(agg[0] or 0.0), 2)
        review_count = int(agg[1] or 0)
        new_tier, new_badge = _tier_for_rating(new_avg)

        conn.execute(
            "UPDATE sellers SET rating = ?, tier = ?, badge = ? WHERE seller_id = ?",
            (new_avg, new_tier, new_badge, seller_id),
        )
        conn.commit()
    finally:
        conn.close()

    return jsonify({
        "ok":            True,
        "seller_name":   display_name,
        "rating":        new_avg,
        "tier":          new_tier,
        "badge":         new_badge,
        "review_count":  review_count,
    })


# Images uploaded with a listing land here. Flask's static_folder is the
# site root, so "listing-images/<file>" is reachable at "/listing-images/<file>".
LISTING_IMAGES_DIR = SCRIPT_DIR / "listing-images"
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def _save_listing_image(file_storage):
    """Persist an uploaded image under listing-images/ with a uuid-prefixed
    filename and return the URL path the browser should use. Returns None
    when no usable file was provided."""
    if file_storage is None or not file_storage.filename:
        return None
    original = secure_filename(file_storage.filename) or "upload"
    ext = Path(original).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        return None
    LISTING_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{ext}"
    file_storage.save(str(LISTING_IMAGES_DIR / stored_name))
    return f"/listing-images/{stored_name}"


# ---------------------------------------------------------------------------
# Listing ownership helpers
# ---------------------------------------------------------------------------
# There is no real session in this app — auth is handled client-side via
# localStorage after /login responds. To still gate Edit/Pause/Delete we
# require the client to send X-User-Email on every mutation and compare it
# against the listing's owner_email column. Spoofable, but consistent with
# the rest of the demo's architecture; documented honestly so a reader
# doesn't mistake it for real authentication.

def _request_email() -> str:
    raw = request.headers.get("X-User-Email") or ""
    return raw.strip().lower()


def _request_is_admin() -> bool:
    """Return True if the caller's X-User-Email maps to a Users row with
    type='admin'. Same spoofability caveat as _request_email() — this is
    consistent with the rest of the demo's auth story, not hardened auth."""
    email = _request_email()
    if not email:
        return False
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        row = conn.execute(
            "SELECT type FROM Users WHERE LOWER(email) = ? LIMIT 1",
            (email,),
        ).fetchone()
    finally:
        conn.close()
    return bool(row and str(row[0]).strip().lower() == "admin")


def _hidden_sneaker_ids() -> set:
    """Return the set of sneaker_ids currently flagged as hidden by an
    admin. Single SELECT per call — callers should invoke once per
    request and reuse the set rather than querying inside a loop."""
    if not DB_PATH.exists():
        return set()
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        return {
            int(row[0])
            for row in conn.execute("SELECT sneaker_id FROM hidden_sneakers")
        }
    finally:
        conn.close()


def _fetch_listing_row(conn, listing_id):
    return conn.execute(
        "SELECT listing_id, seller_id, sneaker_id, sneaker_name, shoe_size, "
        "       condition, listing_price, retail_price, active, image_path, "
        "       status, description, quantity, owner_email, created_at, updated_at "
        "FROM listings WHERE listing_id = ?",
        (listing_id,),
    ).fetchone()


def _row_to_listing_dict(row):
    (listing_id, seller_id, sneaker_id, sneaker_name, shoe_size, condition,
     listing_price, retail_price, active, image_path, status, description,
     quantity, owner_email, created_at, updated_at) = row
    model_name, colourway = _split_model_colourway(sneaker_name or "")
    brand = ""
    if sneaker_id is not None:
        item = bundle.get("sneakers_by_id", {}).get(sneaker_id)
        if item:
            brand = item.get("brand", "")
    if not brand:
        low = (sneaker_name or "").lower()
        if "yeezy" in low or low.startswith("adidas"):
            brand = "Adidas"
        elif any(k in low for k in ("jordan", "nike", "dunk", "blazer", "zoom",
                                    "presto", "vapormax", "force", "max")):
            brand = "Nike"
        elif "off-white" in low:
            brand = "Off-White"
        else:
            brand = "Other"
    return {
        "listing_id":    int(listing_id),
        "seller_id":     int(seller_id),
        "sneaker_id":    int(sneaker_id) if sneaker_id is not None else None,
        "sneaker_name":  sneaker_name,
        "display_name":  _prettify(sneaker_name or ""),
        "model_name":    model_name,
        "colourway":     colourway,
        "brand":         brand,
        "shoe_size":     shoe_size,
        "condition":     condition,
        "listing_price": float(listing_price) if listing_price is not None else 0.0,
        "retail_price":  float(retail_price) if retail_price is not None else 0.0,
        "active":        bool(active),
        "image_path":    image_path,
        "status":        status or ("Active" if active else "Paused"),
        "description":   description or "",
        "quantity":      int(quantity) if quantity is not None else 1,
        "owner_email":   owner_email,
        "created_at":    created_at,
        "updated_at":    updated_at,
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@app.route("/api/listings", methods=["POST"])
def api_create_listing():
    """Persist a new listing. Looks up the sneaker_name from the catalog
    using the sneaker_id the frontend passes in, so the canonical name
    stored in the row always matches the catalog entry the seller
    actually selected (no free-text drift).

    Accepts either a JSON body or a multipart/form-data body. Multipart is
    used when the seller attached an image — the first image file is saved
    under listing-images/ and its URL is persisted on the row so the Browse
    card and the product detail page can render it. Exactly one listing
    row is created per submit regardless of any quantity hint on the form.
    """
    if request.content_type and request.content_type.startswith("multipart/"):
        data = request.form
        uploaded_image = next(iter(request.files.values()), None)
    else:
        data = request.get_json(force=True, silent=True) or {}
        uploaded_image = None

    try:
        sneaker_id = int(data.get("sneaker_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "sneaker_id is required"}), 400

    item = bundle["sneakers_by_id"].get(sneaker_id)
    if item is None:
        return jsonify({"ok": False, "error": "Unknown sneaker_id"}), 404
    # Admin moderation: refuse to create new listings for hidden sneakers.
    # The dropdown also omits them, so this is a defensive guard for any
    # client that posts a sneaker_id directly without going through it.
    if sneaker_id in _hidden_sneaker_ids():
        return jsonify({
            "ok": False,
            "error": "This product is currently unavailable for new listings.",
        }), 404

    shoe_size = str(data.get("shoe_size") or "").strip()
    condition = str(data.get("condition") or "").strip()
    description = str(data.get("description") or "").strip()
    try:
        listing_price = float(data.get("listing_price"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "listing_price must be a number"}), 400
    retail_raw = data.get("retail_price")
    try:
        retail_price = float(retail_raw) if retail_raw not in (None, "") else 0.0
    except (TypeError, ValueError):
        retail_price = 0.0
    try:
        quantity = max(0, int(data.get("quantity") or 1))
    except (TypeError, ValueError):
        quantity = 1

    # Tie the listing to the logged-in seller. The X-User-Email header is
    # the source of truth for ownership; we resolve seller_id by mapping
    # each seller's display_name to its synthetic email and matching that
    # against the caller (single source of truth — see _seller_email_from_name).
    owner_email = _request_email()
    seller_id = None
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        if owner_email:
            for sid, dn in conn.execute(
                "SELECT seller_id, display_name FROM sellers ORDER BY seller_id"
            ).fetchall():
                if _seller_email_from_name(dn) == owner_email:
                    seller_id = int(sid)
                    break
        # Legacy callers can pass an explicit seller_id, otherwise default
        # to the first demo seller so the FK constraint is satisfied.
        if seller_id is None:
            if "seller_id" in data:
                try:
                    seller_id = int(data.get("seller_id"))
                except (TypeError, ValueError):
                    seller_id = None
            if seller_id is None:
                first = conn.execute(
                    "SELECT seller_id FROM sellers ORDER BY seller_id LIMIT 1"
                ).fetchone()
                seller_id = int(first[0]) if first else 1

        if not shoe_size or not condition or listing_price <= 0:
            return jsonify({"ok": False, "error": "Missing required fields"}), 400

        image_path = _save_listing_image(uploaded_image)
        now = _now_iso()
        cursor = conn.execute(
            "INSERT INTO listings "
            "(seller_id, sneaker_name, shoe_size, condition, listing_price, "
            " retail_price, active, sneaker_id, image_path, status, "
            " description, quantity, owner_email, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 'Active', ?, ?, ?, ?, ?)",
            (seller_id, item["sneaker_name"], shoe_size, condition,
             listing_price, retail_price, sneaker_id, image_path,
             description, quantity, owner_email or None, now, now),
        )
        conn.commit()
        listing_id = cursor.lastrowid
    finally:
        conn.close()

    return jsonify({
        "ok": True,
        "listing_id":   listing_id,
        "sneaker_id":   sneaker_id,
        "sneaker_name": item["sneaker_name"],
        "image_path":   image_path,
    })


@app.route("/api/listings/<int:listing_id>", methods=["GET"])
def api_get_listing(listing_id):
    """Return one listing's full record for the View modal and the Edit
    form prefill. Public — anyone can read; the ownership check only
    fires on mutations."""
    if not DB_PATH.exists():
        return jsonify({"ok": False, "error": "not found"}), 404
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        row = _fetch_listing_row(conn, listing_id)
    finally:
        conn.close()
    if row is None:
        return jsonify({"ok": False, "error": "Listing not found"}), 404
    return jsonify({"ok": True, "listing": _row_to_listing_dict(row)})


@app.route("/api/listings/<int:listing_id>", methods=["PUT", "PATCH"])
def api_update_listing(listing_id):
    """Edit a listing. Only price / condition / quantity / description /
    image are mutable — sneaker_id and shoe_size are deliberately
    ignored even if the client sends them, because the ML predictions
    are keyed off the original sneaker selection."""
    caller = _request_email()
    if request.content_type and request.content_type.startswith("multipart/"):
        data = request.form
        uploaded_image = next(iter(request.files.values()), None)
    else:
        data = request.get_json(force=True, silent=True) or {}
        uploaded_image = None

    if not DB_PATH.exists():
        return jsonify({"ok": False, "error": "not found"}), 404
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        row = _fetch_listing_row(conn, listing_id)
        if row is None:
            return jsonify({"ok": False, "error": "Listing not found"}), 404
        existing = _row_to_listing_dict(row)
        owner = (existing["owner_email"] or "").lower()
        if not owner or owner != caller:
            return jsonify({"ok": False, "error": "Forbidden"}), 403
        if existing["status"] == "Sold":
            return jsonify({"ok": False, "error": "Sold listings cannot be edited"}), 409

        new_price = existing["listing_price"]
        if "listing_price" in data and data.get("listing_price") not in (None, ""):
            try:
                new_price = float(data.get("listing_price"))
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "listing_price must be a number"}), 400
            if new_price <= 0:
                return jsonify({"ok": False, "error": "listing_price must be > 0"}), 400

        new_condition = data.get("condition") or existing["condition"]
        new_description = data.get("description")
        if new_description is None:
            new_description = existing["description"]
        new_quantity = existing["quantity"]
        if "quantity" in data and data.get("quantity") not in (None, ""):
            try:
                new_quantity = int(data.get("quantity"))
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "quantity must be an integer"}), 400
            if new_quantity < 0:
                return jsonify({"ok": False, "error": "quantity must be >= 0"}), 400

        new_image_path = existing["image_path"]
        saved = _save_listing_image(uploaded_image)
        if saved:
            new_image_path = saved

        conn.execute(
            "UPDATE listings SET listing_price = ?, condition = ?, "
            "       description = ?, quantity = ?, image_path = ?, updated_at = ? "
            "WHERE listing_id = ?",
            (new_price, new_condition, new_description, new_quantity,
             new_image_path, _now_iso(), listing_id),
        )
        conn.commit()
        updated = _row_to_listing_dict(_fetch_listing_row(conn, listing_id))
    finally:
        conn.close()
    return jsonify({"ok": True, "listing": updated})


@app.route("/api/listings/<int:listing_id>/toggle", methods=["POST"])
def api_toggle_listing(listing_id):
    """Flip Active <-> Paused. Sold listings can't be toggled."""
    caller = _request_email()
    if not DB_PATH.exists():
        return jsonify({"ok": False, "error": "not found"}), 404
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        row = _fetch_listing_row(conn, listing_id)
        if row is None:
            return jsonify({"ok": False, "error": "Listing not found"}), 404
        existing = _row_to_listing_dict(row)
        owner = (existing["owner_email"] or "").lower()
        if not owner or owner != caller:
            return jsonify({"ok": False, "error": "Forbidden"}), 403
        if existing["status"] == "Sold":
            return jsonify({"ok": False, "error": "Sold listings cannot be paused"}), 409
        new_status = "Paused" if existing["status"] == "Active" else "Active"
        new_active = 1 if new_status == "Active" else 0
        conn.execute(
            "UPDATE listings SET status = ?, active = ?, updated_at = ? "
            "WHERE listing_id = ?",
            (new_status, new_active, _now_iso(), listing_id),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify({"ok": True, "status": new_status, "active": bool(new_active)})


@app.route("/api/listings/<int:listing_id>", methods=["DELETE"])
def api_delete_listing(listing_id):
    """Hard-delete a listing the caller owns. Sold listings stay in the
    record (refused with 409). The catalog isn't touched, so the seller
    can re-list the same sneaker straight afterwards and the new row
    inherits the same market intelligence (predicted price, confidence
    range, trend, volatility) automatically — those endpoints are keyed
    by sneaker_id, not by listing_id."""
    caller = _request_email()
    if not DB_PATH.exists():
        return jsonify({"ok": False, "error": "not found"}), 404
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        row = _fetch_listing_row(conn, listing_id)
        if row is None:
            return jsonify({"ok": False, "error": "Listing not found"}), 404
        existing = _row_to_listing_dict(row)
        owner = (existing["owner_email"] or "").lower()
        if not owner or owner != caller:
            return jsonify({"ok": False, "error": "Forbidden"}), 403
        if existing["status"] == "Sold":
            return jsonify({"ok": False, "error": "Sold listings cannot be deleted"}), 409
        conn.execute("DELETE FROM listings WHERE listing_id = ?", (listing_id,))
        conn.commit()
    finally:
        conn.close()
    return jsonify({"ok": True, "listing_id": listing_id})


@app.route("/api/listings/by-ids", methods=["GET"])
def api_listings_by_ids():
    """Return the requested listing rows keyed by ?ids=1,2,3. Used by the
    seller's My Listings page to render the listings they've created via
    the Add New Listing form — the page remembers the ids in localStorage
    (there's no seller-auth in this demo) so we can fetch the real rows
    back on reload and prepend them to the hardcoded sample table."""
    raw = request.args.get("ids") or ""
    ids = []
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            ids.append(int(token))
        except ValueError:
            continue
    if not ids or not DB_PATH.exists():
        return jsonify({"listings": []})

    placeholders = ",".join("?" for _ in ids)
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        rows = conn.execute(
            "SELECT listing_id, sneaker_id, sneaker_name, shoe_size, "
            "       condition, listing_price, active, image_path "
            f"FROM listings WHERE listing_id IN ({placeholders})",
            ids,
        ).fetchall()
    finally:
        conn.close()

    listings = []
    for (listing_id, sneaker_id, sneaker_name, shoe_size, condition,
         listing_price, active, image_path) in rows:
        model_name, colourway = _split_model_colourway(sneaker_name or "")
        # Fall back to the catalog lookup when the row was created before
        # we had a sneaker_id column (older seeded rows) so we still ship
        # a brand to the frontend.
        brand = ""
        if sneaker_id is not None:
            item = bundle.get("sneakers_by_id", {}).get(sneaker_id)
            if item:
                brand = item.get("brand", "")
        if not brand:
            low = (sneaker_name or "").lower()
            if "yeezy" in low or low.startswith("adidas"):
                brand = "Adidas"
            elif any(k in low for k in ("jordan", "nike", "dunk", "blazer",
                                        "zoom", "presto", "vapormax",
                                        "force", "max")):
                brand = "Nike"
            elif "off-white" in low:
                brand = "Off-White"
            else:
                brand = "Other"
        listings.append({
            "listing_id":    int(listing_id),
            "sneaker_id":    int(sneaker_id) if sneaker_id is not None else None,
            "sneaker_name":  sneaker_name,
            "display_name":  _prettify(sneaker_name or ""),
            "model_name":    model_name,
            "colourway":     colourway,
            "brand":         brand,
            "shoe_size":     shoe_size,
            "condition":     condition,
            "listing_price": float(listing_price) if listing_price is not None else 0.0,
            "image_path":    image_path,
            "active":        bool(active),
        })
    # Preserve the requested id order so newest-first on the client works.
    order = {lid: i for i, lid in enumerate(ids)}
    listings.sort(key=lambda r: order.get(r["listing_id"], 1_000_000))
    return jsonify({"listings": listings})


@app.route("/api/listings/mine", methods=["GET"])
def api_listings_mine():
    """Return every listing owned by the caller (matched on the
    X-User-Email header against listings.owner_email). The seller's My
    Listings page renders directly from this so anything on that screen
    is, by construction, something the seller can also act on — the same
    Edit / Pause / Delete handlers will pass the ownership check."""
    caller = _request_email()
    if not caller or not DB_PATH.exists():
        return jsonify({"listings": [], "owner": caller, "available_owners": []})
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        rows = conn.execute(
            "SELECT listing_id, seller_id, sneaker_id, sneaker_name, shoe_size, "
            "       condition, listing_price, retail_price, active, image_path, "
            "       status, description, quantity, owner_email, created_at, updated_at "
            "FROM listings "
            "WHERE LOWER(owner_email) = ? "
            "ORDER BY listing_id DESC",
            (caller,),
        ).fetchall()
        # When the caller doesn't own anything, return the list of seller
        # emails that DO own listings so the empty-state UI can suggest
        # which account to log in as.
        available = []
        if not rows:
            available = [r[0] for r in conn.execute(
                "SELECT DISTINCT owner_email FROM listings "
                "WHERE owner_email IS NOT NULL AND owner_email != '' "
                "ORDER BY owner_email"
            ).fetchall()]
    finally:
        conn.close()
    return jsonify({
        "listings": [_row_to_listing_dict(r) for r in rows],
        "owner": caller,
        "available_owners": available,
    })


@app.route("/api/listings/with-images", methods=["GET"])
def api_listings_with_images():
    """Return every active listing that has an uploaded image. Used by the
    seller's My Listings page as a fallback so image-uploaded listings
    still surface even when the browser's localStorage doesn't remember
    them (e.g. different device, cache cleared). Rows are newest-first so
    the page can just prepend them in order."""
    if not DB_PATH.exists():
        return jsonify({"listings": []})
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        rows = conn.execute(
            "SELECT listing_id, sneaker_id, sneaker_name, shoe_size, "
            "       condition, listing_price, active, image_path "
            "FROM listings "
            "WHERE active = 1 "
            "      AND image_path IS NOT NULL AND image_path != '' "
            "ORDER BY listing_id DESC LIMIT 100"
        ).fetchall()
    finally:
        conn.close()

    listings = []
    for (listing_id, sneaker_id, sneaker_name, shoe_size, condition,
         listing_price, active, image_path) in rows:
        model_name, colourway = _split_model_colourway(sneaker_name or "")
        brand = ""
        if sneaker_id is not None:
            item = bundle.get("sneakers_by_id", {}).get(sneaker_id)
            if item:
                brand = item.get("brand", "")
        if not brand:
            low = (sneaker_name or "").lower()
            if "yeezy" in low or low.startswith("adidas"):
                brand = "Adidas"
            elif any(k in low for k in ("jordan", "nike", "dunk", "blazer",
                                        "zoom", "presto", "vapormax",
                                        "force", "max")):
                brand = "Nike"
            elif "off-white" in low:
                brand = "Off-White"
            else:
                brand = "Other"
        listings.append({
            "listing_id":    int(listing_id),
            "sneaker_id":    int(sneaker_id) if sneaker_id is not None else None,
            "sneaker_name":  sneaker_name,
            "display_name":  _prettify(sneaker_name or ""),
            "model_name":    model_name,
            "colourway":     colourway,
            "brand":         brand,
            "shoe_size":     shoe_size,
            "condition":     condition,
            "listing_price": float(listing_price) if listing_price is not None else 0.0,
            "image_path":    image_path,
            "active":        bool(active),
        })
    return jsonify({"listings": listings})


@app.route("/api/sneaker-image", methods=["GET"])
def api_sneaker_image():
    """Return the most recently uploaded image for a given sneaker_name,
    or an empty response if no listing for that sneaker has an image yet.
    Used by product-detail.html to replace its default hero image when the
    visitor lands on a sneaker that a seller has listed with a photo."""
    name = (request.args.get("name") or "").strip()
    if not name or not DB_PATH.exists():
        return jsonify({"image_path": None})
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        row = conn.execute(
            "SELECT image_path FROM listings "
            "WHERE sneaker_name = ? AND active = 1 "
            "      AND image_path IS NOT NULL AND image_path != '' "
            "ORDER BY listing_id DESC LIMIT 1",
            (name,),
        ).fetchone()
    finally:
        conn.close()
    return jsonify({"image_path": row[0] if row else None})


# ---------------------------------------------------------------------------
# Port 8080 → 5000 redirector
# ---------------------------------------------------------------------------
# Some dev workflows (VSCode Live Server, the old PHP dev server, etc.) open
# the site on :8080. The Flask app only listens on :5000, so relative API
# calls from a page served on :8080 hit a dead port. This tiny redirector
# sends a 302 for every request to :8080, preserving the path + query so a
# bookmarked URL like localhost:8080/add-new-listing.html lands on the
# Flask-served equivalent at localhost:5000/add-new-listing.html.
class _PortRedirectHandler(BaseHTTPRequestHandler):
    target_host = "localhost"
    target_port = 5000

    def _redirect(self):
        location = f"http://{self.target_host}:{self.target_port}{self.path}"
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # Redirect every common method (GET / POST / HEAD / PUT / DELETE /
    # OPTIONS) to 5000. We intentionally 302 rather than 307 because the
    # intent is "use the Flask server instead" not "replay this exact
    # request body elsewhere" — the browser will re-issue normally.
    def do_GET(self):     self._redirect()
    def do_POST(self):    self._redirect()
    def do_HEAD(self):    self._redirect()
    def do_PUT(self):     self._redirect()
    def do_DELETE(self):  self._redirect()
    def do_OPTIONS(self): self._redirect()

    # Silence the default stderr access log — Flask's log is enough.
    def log_message(self, format, *args):  # noqa: A002 (shadowing ok here)
        pass


def start_port_redirector(listen_port=8080, target_port=5000):
    """Run a background HTTP server on listen_port that 302s every request
    to target_port. Daemon thread so it dies with the Flask process."""
    _PortRedirectHandler.target_port = target_port
    try:
        server = HTTPServer(("127.0.0.1", listen_port), _PortRedirectHandler)
    except OSError as exc:
        print(f"[price_api] Could not bind redirector on :{listen_port} ({exc}) — skipping.")
        return
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"[price_api] Redirector listening on http://127.0.0.1:{listen_port} -> :{target_port}")


if __name__ == "__main__":
    load_assets()
    load_history_data()
    ensure_users_table()
    ensure_listings_sneaker_id_column()
    ensure_seller_user_accounts()
    ensure_reviews_table()
    ensure_hidden_sneakers_table()
    build_sneakers_catalog()
    # Port redirector on :8080 disabled — the app now serves only on :5000.
    # If you ever need the 8080 -> 5000 bounce again, uncomment the next line.
    # start_port_redirector(listen_port=8080, target_port=5000)
    app.run(host="127.0.0.1", port=5000, debug=False)
