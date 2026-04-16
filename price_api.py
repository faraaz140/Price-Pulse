"""
Price Pulse — Flask prediction API.

Serves /predict and /history to the frontend. Loads the Random Forest model
and encoders that were produced by train_stockx_price_predictor.py and
persisted under model_assets/. All monetary values returned by this API are
expressed in GBP (£) so they match the listing prices shown on the cards.
"""

import sqlite3
import warnings
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from flask import Flask, jsonify, request
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash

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
}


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
                'SELECT "Order Date", "Brand", "Sneaker Name", "Sale Price" '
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
    df["Sale Price"] = parse_money(df["Sale Price"])
    df["Brand"] = df["Brand"].astype(str).str.strip()
    df["Sneaker Name"] = df["Sneaker Name"].astype(str).str.strip()
    valid = (
        df["Order Date"].notna()
        & df["Sale Price"].notna()
        & df["Sneaker Name"].ne("")
    )
    bundle["history_df"] = df.loc[
        valid, ["Order Date", "Brand", "Sneaker Name", "Sale Price"]
    ].copy()
    print(
        f"[price_api] History loaded from {source} "
        f"({len(bundle['history_df']):,} rows)"
    )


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
            "type TEXT NOT NULL DEFAULT 'buyer')"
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
    # type must be one of the two supported roles — anything else defaults
    # to 'buyer' so we never persist an unexpected value.
    user_type = str(data.get("type", "buyer")).strip().lower()
    if user_type not in ("buyer", "seller"):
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
            "SELECT first_name, password, type FROM Users WHERE email = ?",
            (email,),
        ).fetchone()
    finally:
        conn.close()

    if row is None or not check_password_hash(row[1], password):
        return jsonify({"ok": False, "error": "Invalid email or password."}), 401

    return jsonify({
        "ok": True,
        "email": email,
        "first_name": row[0],
        "type": row[2],
    })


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
    # Trend uses a +/-5% dead-band around the historical average so tiny
    # noise doesn't flip the label.
    # ------------------------------------------------------------------
    if avg_hist > 0:
        pct_diff = (predicted - avg_hist) / avg_hist * 100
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
            "percentage_difference_from_average": round(pct_diff, 2),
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


if __name__ == "__main__":
    load_assets()
    load_history_data()
    ensure_users_table()
    app.run(host="127.0.0.1", port=5000, debug=False)
