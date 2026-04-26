"""
Price Pulse — inference script.

Called from PHP via shell_exec. It MUST emit a single JSON object on stdout
and nothing else: any stray print or warning would corrupt json_decode().

Usage:
    python predict_price.py <sneaker_name> <brand> <retail_price> \
                            <shoe_size> <sale_date YYYY-MM-DD> <buyer_region>
"""

import sys
import os
import json
import warnings
from pathlib import Path
from datetime import datetime

# Silence ALL warnings before importing numeric libs — sklearn can emit
# UserWarnings (e.g. unseen-category feature names) that would pollute stdout
# and break PHP's json_decode on the receiving end.
warnings.filterwarnings("ignore")
os.environ["PYTHONWARNINGS"] = "ignore"

import numpy as np
import pandas as pd
import joblib


# Resolve asset directory relative to this script so PHP can shell_exec from
# anywhere and the paths still resolve.
SCRIPT_DIR = Path(__file__).resolve().parent
ASSETS_DIR = SCRIPT_DIR / "model_assets"


def safe_transform(encoder, value):
    """
    LabelEncoder.transform raises ValueError for unseen labels, which would
    crash the whole inference call. For a resale marketplace we will routinely
    see new sneaker names or regions, so we fall back to the encoding of the
    first known class as a neutral prior instead of throwing a KeyError.
    """
    value = str(value).strip()
    if value in encoder.classes_:
        return int(encoder.transform([value])[0])
    return int(encoder.transform([encoder.classes_[0]])[0])


def main():
    # ------------------------------------------------------------------
    # Parse CLI arguments (positional, in a fixed order agreed with PHP).
    # ------------------------------------------------------------------
    if len(sys.argv) != 7:
        sys.stdout.write(json.dumps({"error": "expected 6 arguments"}))
        sys.exit(1)

    sneaker_name = sys.argv[1].strip()
    brand = sys.argv[2].strip()
    retail_price = float(sys.argv[3])
    shoe_size = sys.argv[4].strip()
    sale_date = sys.argv[5].strip()
    buyer_region = sys.argv[6].strip()

    # ------------------------------------------------------------------
    # Load model + encoders + training-time feature order + history.
    # ------------------------------------------------------------------
    model = joblib.load(ASSETS_DIR / "random_forest_model.pkl")
    encoder_brand = joblib.load(ASSETS_DIR / "encoder_brand.pkl")
    encoder_sneaker = joblib.load(ASSETS_DIR / "encoder_sneaker.pkl")
    encoder_shoe_size = joblib.load(ASSETS_DIR / "encoder_shoe_size.pkl")
    encoder_buyer_region = joblib.load(ASSETS_DIR / "encoder_buyer_region.pkl")
    feature_columns = joblib.load(ASSETS_DIR / "feature_columns.pkl")
    historical_avg = joblib.load(ASSETS_DIR / "historical_avg_price.pkl")

    # ------------------------------------------------------------------
    # Reconstruct engineered features exactly as the training script did.
    # release_date is unknown at inference time for an arbitrary listing,
    # so we fall back to a neutral ~1 year lifecycle position as a proxy
    # (not training-time data — just a reasonable default).
    # ------------------------------------------------------------------
    sale_dt = datetime.strptime(sale_date, "%Y-%m-%d")
    sale_month = sale_dt.month
    sale_year = sale_dt.year
    days_since_release = 365

    row = {
        "brand_encoded": safe_transform(encoder_brand, brand),
        "sneaker_encoded": safe_transform(encoder_sneaker, sneaker_name),
        "retail_price": retail_price,
        "shoe_size_encoded": safe_transform(encoder_shoe_size, shoe_size),
        "days_since_release": days_since_release,
        "sale_month": sale_month,
        "sale_year": sale_year,
        "buyer_region_encoded": safe_transform(encoder_buyer_region, buyer_region),
    }
    # Enforce the exact training-time column order.
    X = pd.DataFrame([[row[c] for c in feature_columns]], columns=feature_columns)

    # ------------------------------------------------------------------
    # Base prediction — the mean over all trees (sklearn's default).
    # ------------------------------------------------------------------
    base_price = float(model.predict(X)[0])

    # ------------------------------------------------------------------
    # Confidence interval from per-tree prediction spread.
    # Each DecisionTree in the forest produces its own prediction; the
    # standard deviation of those predictions is a principled measure of
    # epistemic uncertainty for a Random Forest — wider spread means less
    # agreement between trees, i.e. a less confident estimate.
    # ------------------------------------------------------------------
    tree_preds = np.array([tree.predict(X)[0] for tree in model.estimators_])
    std = float(tree_preds.std())
    confidence_lower = base_price - std
    confidence_upper = base_price + std

    # ------------------------------------------------------------------
    # Trend classification vs historical average for this sneaker.
    # +/- 5% dead-band prevents tiny fluctuations from flipping the label.
    # ------------------------------------------------------------------
    avg_hist = float(historical_avg.get(sneaker_name, base_price))
    if avg_hist > 0:
        delta = (base_price - avg_hist) / avg_hist
    else:
        delta = 0.0
    pct_diff = round(delta * 100, 2)
    if delta > 0.05:
        trend = "rising"
    elif delta < -0.05:
        trend = "declining"
    else:
        trend = "stable"

    # ------------------------------------------------------------------
    # Global feature importances from the fitted Random Forest. Not
    # per-prediction SHAP values (RF doesn't expose those natively), but
    # they tell the user which features the model leans on most overall.
    # ------------------------------------------------------------------
    importances = sorted(
        zip(feature_columns, model.feature_importances_),
        key=lambda kv: kv[1],
        reverse=True,
    )
    top_three_features = [
        {"feature_name": name, "importance_score": round(float(score), 4)}
        for name, score in importances[:3]
    ]

    # ------------------------------------------------------------------
    # Condition-adjusted prices. Multipliers reflect typical resale
    # discounts seen on StockX / GOAT for each condition tier.
    # ------------------------------------------------------------------
    condition_prices = {
        "perfect": round(base_price, 2),
        "like_new": round(base_price * 0.90, 2),
        "lightly_used": round(base_price * 0.85, 2),
        "used": round(base_price * 0.75, 2),
    }

    output = {
        "base_predicted_price": round(base_price, 2),
        "condition_adjusted_prices": condition_prices,
        "confidence_lower": round(confidence_lower, 2),
        "confidence_upper": round(confidence_upper, 2),
        "trend": trend,
        "trend_explanation": trend,
        "average_historical_price": round(avg_hist, 2),
        "percentage_difference_from_average": pct_diff,
        "top_three_features": top_three_features,
    }

    # Single, clean JSON line — PHP json_decode consumes this as-is.
    sys.stdout.write(json.dumps(output))


if __name__ == "__main__":
    main()
