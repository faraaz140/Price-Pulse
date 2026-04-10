from datetime import datetime, timedelta
from pathlib import Path

import joblib
import pandas as pd
from flask import Flask, jsonify, request
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

MODEL_PATH = Path("stockx_price_predictor_rf.joblib")
DATA_PATH = Path("StockX-Data-Contest-2019-3.csv")
model_obj = None
history_df = None


def load_model():
    # Load the trained model once when the Flask app starts.
    global model_obj
    if MODEL_PATH.exists():
        model_obj = joblib.load(MODEL_PATH)
        print(f"Model loaded from {MODEL_PATH.resolve()}")
    else:
        print(f"WARNING: No model file found at {MODEL_PATH.resolve()}")
        print("Run train_stockx_price_predictor.py first, then restart this server.")


def parse_money(series: pd.Series) -> pd.Series:
    # StockX prices come in as strings like "$220" so clean them into floats first.
    return (
        series.astype(str)
        .str.replace("$", "", regex=False)
        .str.replace(",", "", regex=False)
        .str.strip()
        .replace({"": pd.NA, "nan": pd.NA})
        .astype(float)
    )


def load_history_data():
    # Read the CSV once and keep only the columns needed for the chart endpoint.
    global history_df
    if not DATA_PATH.exists():
        print(f"WARNING: No dataset found at {DATA_PATH.resolve()} - /history will be unavailable.")
        history_df = None
        return

    df = pd.read_csv(DATA_PATH, skipinitialspace=True)
    df["Order Date"] = pd.to_datetime(df["Order Date"], errors="coerce")
    df["Sale Price"] = parse_money(df["Sale Price"])
    df["Brand"] = df["Brand"].astype(str).str.strip()
    df["Sneaker Name"] = df["Sneaker Name"].astype(str).str.strip()

    valid = df["Order Date"].notna() & df["Sale Price"].notna() & df["Sneaker Name"].ne("")
    history_df = df.loc[valid, ["Order Date", "Brand", "Sneaker Name", "Sale Price"]].copy()
    print(f"History dataset loaded from {DATA_PATH.resolve()} ({len(history_df):,} rows)")


def get_release_parts(brand: str, sneaker_name: str) -> tuple[int, int, int]:
    # The trained model stores release dates in a lookup so we can rebuild the feature row later.
    if isinstance(model_obj, dict):
        lookup = model_obj.get("release_lookup", {})
        key = f"{brand.strip().lower()}|{sneaker_name.strip().lower()}"
        if key in lookup:
            rel = lookup[key]
            return int(rel["year"]), int(rel["month"]), int(rel["day"])

        default_release = model_obj.get("default_release", {"year": 2020, "month": 1, "day": 1})
        return (
            int(default_release.get("year", 2020)),
            int(default_release.get("month", 1)),
            int(default_release.get("day", 1)),
        )

    return 2020, 1, 1


def predict_with_models(row: pd.DataFrame) -> tuple[float, float, float, dict]:
    # Support both the full interval model bundle and a simpler single-model fallback.
    if isinstance(model_obj, dict) and "point_model" in model_obj:
        point_model = model_obj["point_model"]
        lower_model = model_obj["lower_model"]
        upper_model = model_obj["upper_model"]

        predicted = float(point_model.predict(row)[0])
        conf_low = float(lower_model.predict(row)[0])
        conf_high = float(upper_model.predict(row)[0])
        metrics = model_obj.get("metrics", {})

        low = min(conf_low, conf_high)
        high = max(conf_low, conf_high)
        return predicted, low, high, metrics

    predicted = float(model_obj.predict(row)[0])
    return predicted, predicted * 0.98, predicted * 1.02, {}


@app.route("/predict", methods=["POST"])
def predict():
    # Main endpoint used by the detail pages for short-term resale prediction.
    if model_obj is None:
        return jsonify({"error": "Model not loaded. Train it first."}), 503

    data = request.get_json(force=True)

    brand = str(data.get("brand", "Nike"))
    sneaker_name = str(data.get("sneaker_name", ""))
    retail_price = float(data.get("retail_price", 100))
    shoe_size = float(data.get("shoe_size", 9))
    buyer_region = str(data.get("buyer_region", "California"))
    days_ahead = int(data.get("days_ahead", 30))

    order_date = datetime.today() + timedelta(days=days_ahead)
    release_year, release_month, release_day = get_release_parts(brand, sneaker_name)
    release_date = datetime(release_year, release_month, release_day)
    days_since_release = max((order_date - release_date).days, 0)

    # Build one-row dataframe because the sklearn pipeline expects tabular input.
    row = pd.DataFrame([
        {
            "Brand": brand,
            "Sneaker Name": sneaker_name,
            "Retail Price": retail_price,
            "Shoe Size": shoe_size,
            "Buyer Region": buyer_region,
            "order_year": order_date.year,
            "order_month": order_date.month,
            "order_day": order_date.day,
            "release_year": release_year,
            "release_month": release_month,
            "release_day": release_day,
            "days_since_release": days_since_release,
        }
    ])

    predicted, conf_low, conf_high, metrics = predict_with_models(row)

    return jsonify(
        {
            "predicted_price": round(predicted, 2),
            "confidence_low": round(conf_low, 2),
            "confidence_high": round(conf_high, 2),
            "currency": "USD",
            "days_ahead": days_ahead,
            "metrics": {
                "mae": metrics.get("mae"),
                "mape_percent": metrics.get("mape_percent"),
                "interval_coverage_percent": metrics.get("interval_coverage_percent"),
                "split_strategy": metrics.get("split_strategy"),
            },
        }
    )


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "model_loaded": model_obj is not None})


@app.route("/history", methods=["POST"])
def history():
    # Returns monthly average prices for the selected sneaker so the chart can be drawn.
    if history_df is None:
        return jsonify({"error": "Historical dataset not loaded."}), 503

    data = request.get_json(force=True)
    brand = str(data.get("brand", "")).strip()
    sneaker_name = str(data.get("sneaker_name", "")).strip()

    if not sneaker_name:
        return jsonify({"error": "sneaker_name is required"}), 400

    name_lower = sneaker_name.lower()
    matched = history_df[history_df["Sneaker Name"].str.lower() == name_lower]
    match_type = "exact_name"

    # Small fallback in case the page name is close but not letter-for-letter identical.
    if matched.empty:
        matched = history_df[history_df["Sneaker Name"].str.lower().str.contains(name_lower, regex=False)]
        match_type = "contains_name"

    if matched.empty:
        return jsonify({"error": "No historical data found for this sneaker."}), 404

    # Group sales by month so the frontend gets a cleaner chart series.
    monthly = (
        matched.assign(month=matched["Order Date"].dt.to_period("M").dt.to_timestamp())
        .groupby("month", as_index=False)["Sale Price"]
        .mean()
        .sort_values("month")
    )

    monthly = monthly.tail(12)
    labels = monthly["month"].dt.strftime("%b %y").tolist()
    prices = monthly["Sale Price"].round(2).tolist()

    return jsonify(
        {
            "labels": labels,
            "prices": prices,
            "points": len(prices),
            "match_type": match_type,
            "sneaker_name": sneaker_name,
        }
    )


if __name__ == "__main__":
    load_model()
    load_history_data()
    app.run(host="127.0.0.1", port=5000, debug=False)
