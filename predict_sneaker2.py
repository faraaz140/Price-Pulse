#!/usr/bin/env python3
"""
predict_sneaker.py

Python script to make sneaker price predictions for PHP backend.
Called via shell_exec from PHP with sneaker name as argument.
Returns JSON with prediction data.
"""

import sys
import json
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import pandas as pd

MODEL_PATH = Path("stockx_price_predictor_rf.joblib")
DATA_PATH = Path("StockX-Data-Contest-2019-3.csv")

def load_model():
    """Load the trained model bundle."""
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"No trained model found at {MODEL_PATH.resolve()}")

    return joblib.load(MODEL_PATH)

def get_sneaker_details(sneaker_name):
    """Get sneaker details from the dataset."""
    if not DATA_PATH.exists():
        raise FileNotFoundError(f"No dataset found at {DATA_PATH.resolve()}")

    df = pd.read_csv(DATA_PATH)

    # Clean column names
    df.columns = df.columns.str.strip()

    # Find the sneaker (case-insensitive search)
    sneaker_matches = df[df['Sneaker Name'].str.lower().str.contains(sneaker_name.lower(), na=False)]

    if sneaker_matches.empty:
        raise ValueError(f"No sneaker found matching: {sneaker_name}")

    # Use the most recent entry
    sneaker = sneaker_matches.iloc[-1]

    return {
        'brand': str(sneaker.get('Brand', 'Unknown')).strip(),
        'retail_price': float(sneaker.get('Retail Price', '$100').replace('$', '').replace(',', '')),
        'shoe_size': float(sneaker.get('Shoe Size', 9.0)),
        'buyer_region': str(sneaker.get('Buyer Region', 'California')).strip()
    }

def get_release_parts(model_obj, brand: str, sneaker_name: str) -> tuple[int, int, int]:
    """Get release date parts from model lookup."""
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

def predict_price(sneaker_name: str) -> dict:
    """Make price prediction for a sneaker."""
    try:
        model_obj = load_model()
        sneaker_details = get_sneaker_details(sneaker_name)

        # Set prediction date (30 days from now)
        order_date = datetime.today() + timedelta(days=30)
        release_year, release_month, release_day = get_release_parts(
            model_obj, sneaker_details['brand'], sneaker_name
        )
        release_date = datetime(release_year, release_month, release_day)
        days_since_release = max((order_date - release_date).days, 0)

        # Build feature row
        row = pd.DataFrame([{
            "Brand": sneaker_details['brand'],
            "Sneaker Name": sneaker_name,
            "Retail Price": sneaker_details['retail_price'],
            "Shoe Size": sneaker_details['shoe_size'],
            "Buyer Region": sneaker_details['buyer_region'],
            "order_year": order_date.year,
            "order_month": order_date.month,
            "order_day": order_date.day,
            "release_year": release_year,
            "release_month": release_month,
            "release_day": release_day,
            "days_since_release": days_since_release,
        }])

        # Make prediction
        if isinstance(model_obj, dict) and "point_model" in model_obj:
            point_model = model_obj["point_model"]
            lower_model = model_obj["lower_model"]
            upper_model = model_obj["upper_model"]

            predicted = float(point_model.predict(row)[0])
            conf_low = float(lower_model.predict(row)[0])
            conf_high = float(upper_model.predict(row)[0])

            low = min(conf_low, conf_high)
            high = max(conf_low, conf_high)
        else:
            predicted = float(model_obj.predict(row)[0])
            low = predicted * 0.98
            high = predicted * 1.02

        # Determine trend (simple logic based on confidence range)
        confidence_range = (high - low) / predicted
        if confidence_range < 0.1:
            trend = "stable"
        elif predicted > sneaker_details['retail_price']:
            trend = "up"
        else:
            trend = "down"

        return {
            "predicted_price": round(predicted, 2),
            "confidence_lower": round(low, 2),
            "confidence_upper": round(high, 2),
            "trend": trend,
            "sneaker_name": sneaker_name,
            "brand": sneaker_details['brand'],
            "retail_price": sneaker_details['retail_price']
        }

    except Exception as e:
        return {
            "error": str(e),
            "sneaker_name": sneaker_name
        }

def main():
    if len(sys.argv) != 2:
        print(json.dumps({"error": "Usage: python predict_sneaker.py 'Sneaker Name'"}))
        sys.exit(1)

    sneaker_name = sys.argv[1]
    result = predict_price(sneaker_name)
    print(json.dumps(result))

if __name__ == "__main__":
    main()