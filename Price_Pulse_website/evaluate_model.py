"""Price Pulse - standalone model evaluation under three split strategies.

Loads the persisted Random Forest to get its tuned hyperparameters, then
for each split strategy (random / temporal / group-wise) it:
  * rebuilds the training fold,
  * fits a FRESH RandomForestRegressor with the same hyperparameters,
  * evaluates on that fold's held-out rows.

Retraining per split is essential - re-using the persisted model on a
temporal or group split would leak training rows into the "test" set
(the persisted model saw 80% of the data via a random split), which
would artificially inflate the numbers we're trying to sanity-check.

Run:
    .venv/Scripts/python.exe evaluate_model.py
"""

from __future__ import annotations

import sqlite3
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GroupShuffleSplit, train_test_split

warnings.filterwarnings("ignore")

# ---------------------------------------------------------------------------
# Config (matches train_stockx_price_predictor.py so encoder classes line up)
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
DB_PATH = SCRIPT_DIR / "db.db"
CSV_PATH = SCRIPT_DIR / "StockX-Data-Contest-2019-3.csv"
ASSETS_DIR = SCRIPT_DIR / "model_assets"

USD_TO_GBP = 0.79
TEST_SIZE = 0.20
RANDOM_STATE = 42

FEATURE_COLUMNS = [
    "brand_encoded",
    "sneaker_encoded",
    "retail_price",
    "shoe_size_encoded",
    "days_since_release",
    "sale_month",
    "sale_year",
    "buyer_region_encoded",
]


# ---------------------------------------------------------------------------
# Data loading + feature engineering
# ---------------------------------------------------------------------------
def load_dataset() -> pd.DataFrame:
    if DB_PATH.exists():
        conn = sqlite3.connect(str(DB_PATH), timeout=10)
        try:
            df = pd.read_sql_query('SELECT * FROM "Order"', conn)
        finally:
            conn.close()
        source = f"SQLite ({DB_PATH.name})"
    elif CSV_PATH.exists():
        df = pd.read_csv(CSV_PATH, encoding="utf-8-sig")
        source = f"CSV ({CSV_PATH.name})"
    else:
        raise SystemExit(f"[evaluate_model] Neither {DB_PATH} nor {CSV_PATH} found.")

    df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
    df = df.rename(columns={"order_date": "date"})

    for col in ["brand", "sneaker_name", "buyer_region"]:
        df[col] = df[col].astype(str).str.strip()

    for col in ["sale_price", "retail_price"]:
        df[col] = (
            df[col].astype(str)
            .str.replace("$", "", regex=False)
            .str.replace(",", "", regex=False)
            .astype(float)
        )

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["release_date"] = pd.to_datetime(df["release_date"], errors="coerce")
    print(f"       loaded {len(df):,} rows from {source}.")
    return df


def engineer_features(df: pd.DataFrame, encoders: dict) -> pd.DataFrame:
    df = df.copy()
    df["sale_month"] = df["date"].dt.month
    df["sale_year"] = df["date"].dt.year
    df["days_since_release"] = (df["date"] - df["release_date"]).dt.days

    def safe_encode(encoder, series, label):
        known = set(encoder.classes_)
        values = series.astype(str)
        unknown = sorted(set(values.unique()) - known)
        if unknown:
            raise SystemExit(
                f"[evaluate_model] {len(unknown)} unseen {label} values "
                f"(e.g. {unknown[:3]!r}). Re-train to refresh encoders."
            )
        return encoder.transform(values)

    df["brand_encoded"] = safe_encode(encoders["brand"], df["brand"], "brand")
    df["sneaker_encoded"] = safe_encode(encoders["sneaker"], df["sneaker_name"], "sneaker")
    df["shoe_size_encoded"] = safe_encode(encoders["shoe_size"], df["shoe_size"], "shoe_size")
    df["buyer_region_encoded"] = safe_encode(
        encoders["buyer_region"], df["buyer_region"], "buyer_region"
    )

    before = len(df)
    df = df.dropna(
        subset=["sale_price", "retail_price", "sale_month", "sale_year", "days_since_release"]
    )
    if before - len(df):
        print(f"       dropped {before - len(df):,} rows with nulls post-feature-engineering.")
    return df


# ---------------------------------------------------------------------------
# Split strategies -- each returns (train_idx, test_idx) for the given df.
# Using numpy indices (not boolean masks) keeps downstream code uniform.
# ---------------------------------------------------------------------------
def random_split(df: pd.DataFrame):
    """Standard stratification-free 80/20 split. This is what the training
    script used. Reproduces the persisted model's holdout exactly."""
    idx = np.arange(len(df))
    train_i, test_i = train_test_split(idx, test_size=TEST_SIZE, random_state=RANDOM_STATE)
    return train_i, test_i, "Random 80/20 split (matches training)"


def temporal_split(df: pd.DataFrame):
    """Train on the earliest 80% of sales, test on the most recent 20%.
    This is the honest validation for time-indexed / panel data - the
    model only sees the past when predicting the future."""
    cutoff = df["date"].quantile(1 - TEST_SIZE)
    order = np.argsort(df["date"].values)  # stable temporal ordering
    sorted_dates = df["date"].values[order]
    test_mask = sorted_dates > cutoff
    train_i = order[~test_mask]
    test_i = order[test_mask]
    cutoff_str = pd.Timestamp(cutoff).strftime("%Y-%m-%d")
    return train_i, test_i, f"Temporal split (train <= {cutoff_str}, test after)"


def groupwise_split(df: pd.DataFrame):
    """Train on ~80% of sneakers, test on the held-out ~20%. Measures
    generalisation to unseen sneakers rather than unseen rows of known
    sneakers. Uses GroupShuffleSplit so every row of a given sneaker
    lives entirely on one side of the split."""
    gss = GroupShuffleSplit(n_splits=1, test_size=TEST_SIZE, random_state=RANDOM_STATE)
    groups = df["sneaker_name"].values
    train_i, test_i = next(gss.split(df, groups=groups))
    n_train_sneakers = df.iloc[train_i]["sneaker_name"].nunique()
    n_test_sneakers = df.iloc[test_i]["sneaker_name"].nunique()
    return train_i, test_i, f"Group-wise split ({n_train_sneakers} train sneakers / {n_test_sneakers} held-out)"


# ---------------------------------------------------------------------------
# Metric helpers
# ---------------------------------------------------------------------------
def mape(actual: np.ndarray, predicted: np.ndarray) -> float:
    denom = np.maximum(np.abs(actual), 1.0)
    return float(np.mean(np.abs(actual - predicted) / denom) * 100)


def metrics_block(actual_gbp: np.ndarray, predicted_gbp: np.ndarray) -> dict:
    return {
        "n":    int(len(actual_gbp)),
        "rmse": float(np.sqrt(mean_squared_error(actual_gbp, predicted_gbp))),
        "mae":  float(mean_absolute_error(actual_gbp, predicted_gbp)),
        "r2":   float(r2_score(actual_gbp, predicted_gbp)),
        "mape": mape(actual_gbp, predicted_gbp),
    }


# ---------------------------------------------------------------------------
# Evaluation per split - fit fresh RF with the persisted hyperparameters
# ---------------------------------------------------------------------------
def evaluate_split(df: pd.DataFrame, split_fn, rf_params: dict) -> dict:
    train_i, test_i, label = split_fn(df)

    X = df[FEATURE_COLUMNS].to_numpy()
    y_usd = df["sale_price"].to_numpy()

    X_train, X_test = X[train_i], X[test_i]
    y_train, y_test = y_usd[train_i], y_usd[test_i]

    print(f"  fitting RF on {len(X_train):,} rows for: {label}")
    rf = RandomForestRegressor(**rf_params)
    rf.fit(X_train, y_train)

    preds_usd = rf.predict(X_test)
    actual_gbp = y_test * USD_TO_GBP
    preds_gbp = preds_usd * USD_TO_GBP

    baseline_gbp = np.full_like(actual_gbp, float(np.mean(y_train) * USD_TO_GBP))

    return {
        "label":    label,
        "model":    metrics_block(actual_gbp, preds_gbp),
        "baseline": metrics_block(actual_gbp, baseline_gbp),
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    print("[0/3] loading model + encoders from model_assets/ ...")
    saved_model = joblib.load(ASSETS_DIR / "random_forest_model.pkl")
    encoders = {
        "brand":        joblib.load(ASSETS_DIR / "encoder_brand.pkl"),
        "sneaker":      joblib.load(ASSETS_DIR / "encoder_sneaker.pkl"),
        "shoe_size":    joblib.load(ASSETS_DIR / "encoder_shoe_size.pkl"),
        "buyer_region": joblib.load(ASSETS_DIR / "encoder_buyer_region.pkl"),
    }

    # Re-use the saved model's tuned hyperparameters so every split is
    # evaluated with the SAME model family - only the data changes.
    keys = ["n_estimators", "max_depth", "min_samples_split", "min_samples_leaf"]
    tuned = {k: saved_model.get_params()[k] for k in keys}
    rf_params = {**tuned, "random_state": RANDOM_STATE, "n_jobs": -1}
    print(f"       tuned hyperparameters: {tuned}")

    print("[1/3] loading + engineering data ...")
    df = load_dataset()
    df = engineer_features(df, encoders).reset_index(drop=True)

    print(f"[2/3] evaluating under 3 split strategies ({len(df):,} rows, {df['sneaker_name'].nunique()} sneakers)")
    results = []
    for split_fn in (random_split, temporal_split, groupwise_split):
        results.append(evaluate_split(df, split_fn, rf_params))

    print("[3/3] done.\n")

    # ---------- report ----------
    width = 96
    print("=" * width)
    print(" Price Pulse - Random Forest: three-way split comparison ".center(width, "="))
    print("=" * width)
    print(f" Currency : GBP (USD -> GBP at {USD_TO_GBP})")
    print(f" Dataset  : {len(df):,} rows, {df['sneaker_name'].nunique()} sneakers, "
          f"{df['date'].min().date()} -> {df['date'].max().date()}")
    print(f" RF params: {tuned}")
    print()

    # Main comparison table
    header = f" {'Split strategy':<38} {'n':>6}  {'RMSE':>8}  {'MAE':>8}  {'R^2':>6}  {'MAPE':>6}"
    print(header)
    print(" " + "-" * (width - 2))
    for r in results:
        m = r["model"]
        print(
            f" {r['label']:<38} {m['n']:>6,}  "
            f"£{m['rmse']:>7.2f}  £{m['mae']:>7.2f}  "
            f"{m['r2']:>6.3f}  {m['mape']:>5.1f}%"
        )
    print(" " + "-" * (width - 2))
    print()

    # Side-by-side vs baseline for context
    print(" Model vs naive mean-price baseline (same split):")
    print(" " + "-" * (width - 2))
    print(f" {'Split':<38} {'RMSE (RF)':>11} {'RMSE (base)':>13}  {'R^2 (RF)':>9}  {'R^2 (base)':>11}")
    for r in results:
        m, b = r["model"], r["baseline"]
        label = r["label"].split(" (")[0]
        print(
            f" {label:<38} £{m['rmse']:>9.2f}  £{b['rmse']:>11.2f}   "
            f"{m['r2']:>8.3f}  {b['r2']:>10.3f}"
        )
    print(" " + "-" * (width - 2))
    print()

    # Headline deltas so the "honesty drop" is obvious
    rand_r2 = results[0]["model"]["r2"]
    temp_r2 = results[1]["model"]["r2"]
    grp_r2 = results[2]["model"]["r2"]
    rand_mape = results[0]["model"]["mape"]
    temp_mape = results[1]["model"]["mape"]
    grp_mape = results[2]["model"]["mape"]

    print(" Interpretation")
    print(" " + "-" * (width - 2))
    print(f"   random -> temporal    R^2 drop:  {rand_r2:.3f} -> {temp_r2:.3f}  "
          f"(change {temp_r2 - rand_r2:+.3f})")
    print(f"   random -> temporal    MAPE lift: {rand_mape:.1f}% -> {temp_mape:.1f}%  "
          f"(change {temp_mape - rand_mape:+.1f} pp)")
    print(f"   random -> group-wise  R^2 drop:  {rand_r2:.3f} -> {grp_r2:.3f}  "
          f"(change {grp_r2 - rand_r2:+.3f})")
    print(f"   random -> group-wise  MAPE lift: {rand_mape:.1f}% -> {grp_mape:.1f}%  "
          f"(change {grp_mape - rand_mape:+.1f} pp)")
    print(" " + "-" * (width - 2))
    print()


if __name__ == "__main__":
    main()
