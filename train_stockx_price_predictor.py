"""
Price Pulse — Random Forest training pipeline.

Trains a Random Forest Regressor on the StockX resale dataset to predict
sale_price, tunes hyperparameters via RandomizedSearchCV, evaluates the
model, flags per-sneaker low-confidence predictions, and saves all model
assets (model + encoders + feature order) for use by the inference script.
"""

import os
import sqlite3
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import joblib

from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import train_test_split, RandomizedSearchCV
from sklearn.preprocessing import LabelEncoder
from sklearn.metrics import mean_squared_error, mean_absolute_error, r2_score

# Silence sklearn convergence / deprecation noise so training logs stay readable.
warnings.filterwarnings("ignore")


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
# Resolve paths relative to this script so it runs the same from any CWD
# (important because PHP may invoke Python from a different working directory).
SCRIPT_DIR = Path(__file__).resolve().parent
DB_PATH = SCRIPT_DIR / "db.db"
CSV_PATH = SCRIPT_DIR / "StockX-Data-Contest-2019-3.csv"  # fallback only
ASSETS_DIR = SCRIPT_DIR / "model_assets"
ASSETS_DIR.mkdir(exist_ok=True)


# ---------------------------------------------------------------------------
# 1. Load data
# ---------------------------------------------------------------------------
# Orders are stored in the "Order" table in db.db. We read them straight into
# a DataFrame; the table preserves the human-readable column names with spaces
# and currency-formatted prices ("$1,097"), so the same renaming and cleanup
# that worked for the CSV still applies. CSV is retained as a fallback only
# for environments where the DB hasn't been set up yet.
print("[1/7] Loading dataset from db.db (table: Order)...")
if DB_PATH.exists():
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        df = pd.read_sql_query('SELECT * FROM "Order"', conn)
    finally:
        conn.close()
    source = f"SQLite ({DB_PATH.name})"
else:
    print(f"       db.db missing — falling back to {CSV_PATH.name}")
    df = pd.read_csv(CSV_PATH, encoding="utf-8-sig")
    source = f"CSV ({CSV_PATH.name})"

df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
df = df.rename(columns={"order_date": "date"})

# Strip surrounding whitespace from string columns (the Brand column in the
# source CSV has a leading space e.g. " Yeezy").
for col in ["brand", "sneaker_name", "buyer_region"]:
    df[col] = df[col].astype(str).str.strip()

# Currency -> float. Remove "$" and thousands separators before casting.
for col in ["sale_price", "retail_price"]:
    df[col] = (
        df[col].astype(str)
        .str.replace("$", "", regex=False)
        .str.replace(",", "", regex=False)
        .astype(float)
    )

df["date"] = pd.to_datetime(df["date"], errors="coerce")
df["release_date"] = pd.to_datetime(df["release_date"], errors="coerce")

initial_rows = len(df)
print(f"       Loaded {initial_rows:,} rows from {source}.")


# ---------------------------------------------------------------------------
# 2. Feature engineering
# ---------------------------------------------------------------------------
# Each engineered feature is chosen for a specific reason:
#
#   sale_month / sale_year -> seasonality (hype cycles, holiday demand) and
#       year-on-year market growth affect resale prices; exposing them as
#       separate integers lets the tree split on each independently.
#
#   days_since_release -> captures lifecycle position. Sneakers typically
#       spike near release, dip, then appreciate as they become scarce.
#
#   resale_premium = sale_price / retail_price -> computed only for data
#       inspection (distribution, outliers). It is dropped before training
#       because it is derived from the target and would cause leakage.
#
# LabelEncoder is used for the categorical columns because Random Forests can
# split on integer-encoded categories without needing one-hot expansion — this
# keeps the feature matrix compact for a 95k-row dataset.
print("[2/7] Engineering features...")

df["sale_month"] = df["date"].dt.month
df["sale_year"] = df["date"].dt.year
df["days_since_release"] = (df["date"] - df["release_date"]).dt.days

# Inspection-only feature — logged then dropped to avoid leakage.
df["resale_premium"] = df["sale_price"] / df["retail_price"]
print(
    f"       resale_premium distribution: "
    f"mean={df['resale_premium'].mean():.2f}, "
    f"median={df['resale_premium'].median():.2f}, "
    f"max={df['resale_premium'].max():.2f}"
)
df = df.drop(columns=["resale_premium"])

# Fit encoders on the full column so every observed category gets an ID.
# Encoders are persisted so the inference script uses the exact same mapping.
encoder_brand = LabelEncoder()
encoder_sneaker = LabelEncoder()
encoder_shoe_size = LabelEncoder()
encoder_buyer_region = LabelEncoder()

df["brand_encoded"] = encoder_brand.fit_transform(df["brand"].astype(str))
df["sneaker_encoded"] = encoder_sneaker.fit_transform(df["sneaker_name"].astype(str))
# shoe_size may mix ints and half-sizes stored as strings, so cast to str first.
df["shoe_size_encoded"] = encoder_shoe_size.fit_transform(df["shoe_size"].astype(str))
df["buyer_region_encoded"] = encoder_buyer_region.fit_transform(
    df["buyer_region"].astype(str)
)

# Drop rows with any null after engineering (bad dates, missing sizes, etc.).
before_drop = len(df)
df = df.dropna(
    subset=[
        "sale_price",
        "retail_price",
        "sale_month",
        "sale_year",
        "days_since_release",
    ]
)
dropped = before_drop - len(df)
print(f"       Dropped {dropped:,} rows with nulls after feature engineering.")


# ---------------------------------------------------------------------------
# 3. Build feature matrix / target
# ---------------------------------------------------------------------------
feature_columns = [
    "brand_encoded",
    "sneaker_encoded",
    "retail_price",
    "shoe_size_encoded",
    "days_since_release",
    "sale_month",
    "sale_year",
    "buyer_region_encoded",
]

X = df[feature_columns].copy()
y = df["sale_price"].copy()

# 80/20 split with a fixed seed so results are reproducible for the report.
X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.20, random_state=42
)
print(f"[3/7] Train size: {len(X_train):,}  Test size: {len(X_test):,}")


# ---------------------------------------------------------------------------
# 4. Baseline model
# ---------------------------------------------------------------------------
# Hyperparameter rationale for a ~95k row, 8-feature regression problem:
#
#   n_estimators=200 -> enough trees for variance reduction without making
#       training or inference too slow; RF error plateaus well before 500.
#   max_depth=20     -> deep enough to capture sneaker-specific pricing
#       patterns but bounded to prevent individual trees memorising noise.
#   min_samples_split=5 -> requires 5 samples before a node can split,
#       which discourages splits driven by a handful of outlier sales.
#   min_samples_leaf=2  -> every leaf must cover at least 2 samples so leaf
#       predictions are averages rather than single-sample memorisation.
#   random_state=42  -> reproducibility across runs for the report.
#   n_jobs=-1        -> use all CPU cores; baseline fit is the main cost.
print("[4/7] Training baseline Random Forest...")
baseline = RandomForestRegressor(
    n_estimators=200,
    max_depth=20,
    min_samples_split=5,
    min_samples_leaf=2,
    random_state=42,
    n_jobs=-1,
)
baseline.fit(X_train, y_train)


# ---------------------------------------------------------------------------
# 5. Hyperparameter tuning (RandomizedSearchCV)
# ---------------------------------------------------------------------------
# RandomizedSearchCV is preferable to GridSearchCV here because the search
# space is large (n_estimators x max_depth x split x leaf = hundreds of
# combos) and a random sample of 10 candidates with 5-fold CV gives a good
# trade-off between tuning quality and runtime on a 95k-row dataset.
print("[5/7] Running RandomizedSearchCV (this can take several minutes)...")
param_dist = {
    "n_estimators": [100, 200, 300, 400, 500],
    "max_depth": [10, 20, 30, 40, 50],
    "min_samples_split": [2, 4, 6, 8, 10],
    "min_samples_leaf": [1, 2, 3, 4, 5],
}

search = RandomizedSearchCV(
    estimator=RandomForestRegressor(random_state=42, n_jobs=-1),
    param_distributions=param_dist,
    n_iter=10,
    cv=5,
    scoring="neg_mean_squared_error",
    random_state=42,
    n_jobs=-1,
    verbose=1,
)
search.fit(X_train, y_train)

best_params = search.best_params_
print(f"       Best params: {best_params}")

# Retrain final model using best hyperparameters on the full training set.
model = search.best_estimator_


# ---------------------------------------------------------------------------
# 6. Evaluation
# ---------------------------------------------------------------------------
print("[6/7] Evaluating on held-out test set...")
y_pred = model.predict(X_test)

rmse = float(np.sqrt(mean_squared_error(y_test, y_pred)))
mae = float(mean_absolute_error(y_test, y_pred))
# Guard against zero retail / zero actual price; the dataset is resale so
# y_test should be strictly positive, but we mask defensively.
mask = y_test > 0
mape = float(
    np.mean(np.abs((y_test[mask].values - y_pred[mask]) / y_test[mask].values)) * 100
)
r2 = float(r2_score(y_test, y_pred))

print(f"       RMSE : ${rmse:,.2f}")
print(f"       MAE  : ${mae:,.2f}")
print(f"       MAPE : {mape:.2f}%")
print(f"       R^2  : {r2:.4f}")

# Per-sneaker MAPE for the admin confidence panel. We recover the original
# sneaker_name by indexing back into df using the test-set index.
test_df = df.loc[X_test.index, ["sneaker_name"]].copy()
test_df["y_true"] = y_test.values
test_df["y_pred"] = y_pred

per_sneaker = (
    test_df.groupby("sneaker_name")
    .apply(
        lambda g: np.mean(
            np.abs((g["y_true"] - g["y_pred"]) / g["y_true"].replace(0, np.nan))
        )
        * 100
    )
    .reset_index(name="mape_score")
)
per_sneaker["flagged"] = (per_sneaker["mape_score"] > 20).astype(int)
per_sneaker.to_csv(SCRIPT_DIR / "confidence_flags.csv", index=False)
n_flagged = int(per_sneaker["flagged"].sum())
print(
    f"       Flagged {n_flagged} / {len(per_sneaker)} sneakers as low confidence "
    f"(MAPE > 20%)."
)


# ---------------------------------------------------------------------------
# 7. Persist assets
# ---------------------------------------------------------------------------
# All artefacts go into model_assets/ so the inference script has a single
# predictable load location. feature_columns is saved so inference always
# constructs its input matrix in the exact training-time column order.
print("[7/7] Saving model assets...")
joblib.dump(model, ASSETS_DIR / "random_forest_model.pkl")
joblib.dump(encoder_brand, ASSETS_DIR / "encoder_brand.pkl")
joblib.dump(encoder_sneaker, ASSETS_DIR / "encoder_sneaker.pkl")
joblib.dump(encoder_shoe_size, ASSETS_DIR / "encoder_shoe_size.pkl")
joblib.dump(encoder_buyer_region, ASSETS_DIR / "encoder_buyer_region.pkl")
joblib.dump(feature_columns, ASSETS_DIR / "feature_columns.pkl")

# Historical per-sneaker average price is needed by the inference script for
# rising/declining/stable trend classification. Saving it here avoids the
# inference path having to re-load the full CSV on every PHP call.
historical_avg = (
    df.groupby("sneaker_name")["sale_price"].mean().to_dict()
)
joblib.dump(historical_avg, ASSETS_DIR / "historical_avg_price.pkl")


# ---------------------------------------------------------------------------
# Final summary
# ---------------------------------------------------------------------------
print("\n================ TRAINING SUMMARY ================")
print(f"Dataset rows used      : {len(df):,}")
print(f"Features used          : {len(feature_columns)}  -> {feature_columns}")
print(f"Best hyperparameters   : {best_params}")
print(f"RMSE                   : ${rmse:,.2f}")
print(f"MAE                    : ${mae:,.2f}")
print(f"MAPE                   : {mape:.2f}%")
print(f"R^2                    : {r2:.4f}")
print(f"Low-confidence sneakers: {n_flagged}")
print(f"Assets saved to        : {ASSETS_DIR}")
print("==================================================")
