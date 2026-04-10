"""
predict_price.py

CLI helper for point estimate + confidence band predictions.

Example:
python predict_price.py --brand Nike --name "Dunk Low" --retail 110 --size 9 --region California --days-ahead 30
"""

import argparse
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import pandas as pd

MODEL_PATH = Path("stockx_price_predictor_rf.joblib")


def load_bundle_or_pipeline():
    if not MODEL_PATH.exists():
        raise FileNotFoundError(
            f"No trained model found at {MODEL_PATH.resolve()}.\n"
            "Run train_stockx_price_predictor.py first."
        )
    return joblib.load(MODEL_PATH)


def get_release_parts(bundle, brand: str, sneaker_name: str) -> tuple[int, int, int]:
    if isinstance(bundle, dict):
        lookup = bundle.get("release_lookup", {})
        key = f"{brand.strip().lower()}|{sneaker_name.strip().lower()}"
        if key in lookup:
            rel = lookup[key]
            return int(rel["year"]), int(rel["month"]), int(rel["day"])

        default_release = bundle.get("default_release", {"year": 2020, "month": 1, "day": 1})
        return (
            int(default_release.get("year", 2020)),
            int(default_release.get("month", 1)),
            int(default_release.get("day", 1)),
        )

    return 2020, 1, 1


def predict(
    brand: str,
    sneaker_name: str,
    retail_price: float,
    shoe_size: float,
    buyer_region: str,
    days_ahead: int = 30,
) -> dict:
    model_obj = load_bundle_or_pipeline()

    order_date = datetime.today() + timedelta(days=days_ahead)
    release_year, release_month, release_day = get_release_parts(model_obj, brand, sneaker_name)
    release_date = datetime(release_year, release_month, release_day)
    days_since_release = max((order_date - release_date).days, 0)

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

    if isinstance(model_obj, dict) and "point_model" in model_obj:
        point_model = model_obj["point_model"]
        lower_model = model_obj["lower_model"]
        upper_model = model_obj["upper_model"]

        predicted = float(point_model.predict(row)[0])
        conf_low = float(lower_model.predict(row)[0])
        conf_high = float(upper_model.predict(row)[0])

        low = min(conf_low, conf_high)
        high = max(conf_low, conf_high)
        metrics = model_obj.get("metrics", {})
    else:
        predicted = float(model_obj.predict(row)[0])
        low = predicted * 0.98
        high = predicted * 1.02
        metrics = {}

    return {
        "predicted_price": round(predicted, 2),
        "confidence_low": round(low, 2),
        "confidence_high": round(high, 2),
        "mae": metrics.get("mae"),
        "mape_percent": metrics.get("mape_percent"),
        "days_ahead": days_ahead,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Predict sneaker resale price with confidence band")
    parser.add_argument("--brand", required=True, help="e.g. Nike")
    parser.add_argument("--name", required=True, help="e.g. Dunk Low")
    parser.add_argument("--retail", type=float, required=True, help="Original retail price")
    parser.add_argument("--size", type=float, default=9.0, help="Shoe size (default 9)")
    parser.add_argument("--region", default="California", help="Buyer region")
    parser.add_argument("--days-ahead", type=int, default=30, help="Prediction horizon in days")
    args = parser.parse_args()

    result = predict(
        brand=args.brand,
        sneaker_name=args.name,
        retail_price=args.retail,
        shoe_size=args.size,
        buyer_region=args.region,
        days_ahead=args.days_ahead,
    )

    print(f"\nPredicted resale price ({result['days_ahead']}-day): ${result['predicted_price']:.2f}")
    print(f"Confidence band: ${result['confidence_low']:.2f} - ${result['confidence_high']:.2f}")

    if result["mae"] is not None and result["mape_percent"] is not None:
        print(f"Model MAE: {float(result['mae']):.2f}")
        print(f"Model MAPE: {float(result['mape_percent']):.2f}%")


if __name__ == "__main__":
    main()
