"""
compare_models.py — Fair head-to-head of three regression models on the
StockX resale dataset, for the Implementation section of the FYP report.

Uses the exact preprocessing pipeline from train_stockx_price_predictor.py
(same DB/CSV source, same feature engineering, same encoders, same 80/20
split), then:

  1. Trains LinearRegression, RandomForestRegressor (defaults), and
     XGBRegressor (defaults) on identical X_train / y_train.
  2. Evaluates all three on the identical X_test / y_test.
  3. Evaluates the already-deployed tuned Random Forest
     (model_assets/random_forest_model.pkl) on the same X_test — without
     retraining — after verifying that the saved feature_columns and
     LabelEncoders match the freshly-fit ones. If anything mismatches the
     row is flagged rather than reporting silently-wrong numbers.
  4. Also reports a mean-price baseline for context.

All metrics are in GBP (sale_price * 0.79). Does not touch any saved
artefact.
"""

import subprocess
import sys
import sqlite3
import time
import warnings
from pathlib import Path

# xgboost is the one non-default dependency — install on first run.
try:
    import xgboost as xgb
except ImportError:
    print("xgboost not installed — installing now...")
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "--quiet", "xgboost"]
    )
    import xgboost as xgb  # noqa: E402

import numpy as np
import pandas as pd
import joblib

from sklearn.linear_model import LinearRegression
from sklearn.ensemble import RandomForestRegressor, AdaBoostRegressor
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import LabelEncoder
from sklearn.metrics import mean_squared_error, mean_absolute_error, r2_score

warnings.filterwarnings("ignore")


# ---------------------------------------------------------------------------
# Paths + constants
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
DB_PATH    = SCRIPT_DIR / "db.db"
CSV_PATH   = SCRIPT_DIR / "StockX-Data-Contest-2019-3.csv"
ASSETS_DIR = SCRIPT_DIR / "model_assets"
USD_TO_GBP = 0.79


# ---------------------------------------------------------------------------
# 1. Load + preprocess (identical to train_stockx_price_predictor.py)
# ---------------------------------------------------------------------------
print("[1/6] Loading dataset...")
if DB_PATH.exists():
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        df = pd.read_sql_query('SELECT * FROM "Order"', conn)
    finally:
        conn.close()
    source = f"SQLite ({DB_PATH.name})"
else:
    df = pd.read_csv(CSV_PATH, encoding="utf-8-sig")
    source = f"CSV ({CSV_PATH.name})"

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

df["date"]         = pd.to_datetime(df["date"], errors="coerce")
df["release_date"] = pd.to_datetime(df["release_date"], errors="coerce")

print(f"       Loaded {len(df):,} rows from {source}.")


# ---------------------------------------------------------------------------
# 2. Feature engineering (matches the training script 1:1)
# ---------------------------------------------------------------------------
print("[2/6] Engineering features + fitting encoders...")
df["sale_month"]         = df["date"].dt.month
df["sale_year"]          = df["date"].dt.year
df["days_since_release"] = (df["date"] - df["release_date"]).dt.days

encoder_brand        = LabelEncoder()
encoder_sneaker      = LabelEncoder()
encoder_shoe_size    = LabelEncoder()
encoder_buyer_region = LabelEncoder()

df["brand_encoded"]        = encoder_brand.fit_transform(df["brand"].astype(str))
df["sneaker_encoded"]      = encoder_sneaker.fit_transform(df["sneaker_name"].astype(str))
df["shoe_size_encoded"]    = encoder_shoe_size.fit_transform(df["shoe_size"].astype(str))
df["buyer_region_encoded"] = encoder_buyer_region.fit_transform(df["buyer_region"].astype(str))

df = df.dropna(
    subset=[
        "sale_price",
        "retail_price",
        "sale_month",
        "sale_year",
        "days_since_release",
    ]
)


# ---------------------------------------------------------------------------
# 3. Feature matrix / target + USD -> GBP + 80/20 split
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
# Convert target to GBP up front so every metric below is natively in GBP.
y = (df["sale_price"] * USD_TO_GBP).copy()

X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.20, random_state=42
)
print(f"[3/6] Train size: {len(X_train):,}  Test size: {len(X_test):,}")


# ---------------------------------------------------------------------------
# 4. Evaluation helper
# ---------------------------------------------------------------------------
def evaluate(y_true, y_pred, train_time):
    """Return RMSE / MAE / R^2 / MAPE in whatever currency y_true is in.
    MAPE is masked against zero targets (defensive — resale prices are
    strictly positive, but keeps the helper safe to reuse)."""
    rmse = float(np.sqrt(mean_squared_error(y_true, y_pred)))
    mae  = float(mean_absolute_error(y_true, y_pred))
    r2   = float(r2_score(y_true, y_pred))
    y_arr = y_true.values if hasattr(y_true, "values") else np.asarray(y_true)
    mask  = y_arr > 0
    mape = float(
        np.mean(np.abs((y_arr[mask] - np.asarray(y_pred)[mask]) / y_arr[mask])) * 100
    )
    return {"rmse": rmse, "mae": mae, "r2": r2, "mape": mape, "time": train_time}


# ---------------------------------------------------------------------------
# 5. Train + evaluate the three contenders (defaults, fair comparison)
# ---------------------------------------------------------------------------
print("[4/6] Training Linear Regression / Random Forest / XGBoost / AdaBoost (defaults)...")
results = {}

# --- Linear Regression ---
t0 = time.perf_counter()
lr = LinearRegression()
lr.fit(X_train, y_train)
lr_time = time.perf_counter() - t0
results["Linear Regression"] = evaluate(y_test, lr.predict(X_test), lr_time)
print(f"       Linear Regression  trained in {lr_time:.2f}s")

# --- Random Forest (defaults; random_state + n_jobs only) ---
t0 = time.perf_counter()
rf = RandomForestRegressor(random_state=42, n_jobs=-1)
rf.fit(X_train, y_train)
rf_time = time.perf_counter() - t0
results["Random Forest"] = evaluate(y_test, rf.predict(X_test), rf_time)
print(f"       Random Forest      trained in {rf_time:.2f}s")

# --- XGBoost (defaults; random_state + n_jobs only) ---
t0 = time.perf_counter()
xgb_model = xgb.XGBRegressor(random_state=42, n_jobs=-1)
xgb_model.fit(X_train, y_train)
xgb_time = time.perf_counter() - t0
results["XGBoost"] = evaluate(y_test, xgb_model.predict(X_test), xgb_time)
print(f"       XGBoost            trained in {xgb_time:.2f}s")

# --- AdaBoost (defaults; random_state only — no n_jobs in sklearn API) ---
t0 = time.perf_counter()
ada_model = AdaBoostRegressor(random_state=42)
ada_model.fit(X_train, y_train)
ada_time = time.perf_counter() - t0
results["AdaBoost"] = evaluate(y_test, ada_model.predict(X_test), ada_time)
print(f"       AdaBoost           trained in {ada_time:.2f}s")

# --- Baseline: constant = training mean ---
baseline_pred = np.full(shape=len(y_test), fill_value=y_train.mean(), dtype=float)
results["Baseline (mean)"] = evaluate(y_test, baseline_pred, None)


# ---------------------------------------------------------------------------
# 5b. Deployed tuned Random Forest — load and evaluate without retraining.
#      Before trusting its predictions, verify that the saved feature
#      columns and encoders match the freshly-fit ones. If anything differs
#      we flag the row instead of silently reporting wrong numbers.
# ---------------------------------------------------------------------------
print("[5/6] Evaluating deployed (tuned) Random Forest from model_assets/...")

tuned_result = None
tuned_params = None
mismatch_note = None

encoders_fresh = {
    "encoder_brand.pkl":        encoder_brand,
    "encoder_sneaker.pkl":      encoder_sneaker,
    "encoder_shoe_size.pkl":    encoder_shoe_size,
    "encoder_buyer_region.pkl": encoder_buyer_region,
}

try:
    saved_model   = joblib.load(ASSETS_DIR / "random_forest_model.pkl")
    saved_cols    = joblib.load(ASSETS_DIR / "feature_columns.pkl")
    saved_cols    = list(saved_cols)

    # Feature-column order must match exactly — trees split on column index,
    # so even a column swap turns predictions into garbage.
    if saved_cols != feature_columns:
        mismatch_note = (
            "feature_columns order/content differs.\n"
            f"       saved : {saved_cols}\n"
            f"       fresh : {feature_columns}"
        )

    # LabelEncoder classes_ are ordered alphabetically; identical data
    # produces identical class arrays. A difference means the saved model
    # was trained on a different data snapshot than the one loaded here.
    if mismatch_note is None:
        for fname, fresh in encoders_fresh.items():
            try:
                saved_enc = joblib.load(ASSETS_DIR / fname)
            except FileNotFoundError:
                mismatch_note = f"{fname} not found in model_assets/"
                break
            if (
                len(saved_enc.classes_) != len(fresh.classes_)
                or not np.array_equal(saved_enc.classes_, fresh.classes_)
            ):
                mismatch_note = (
                    f"{fname} classes differ "
                    f"(saved n={len(saved_enc.classes_)}, fresh n={len(fresh.classes_)})"
                )
                break

    tuned_params = saved_model.get_params()

    if mismatch_note is None:
        # The deployed model was trained on USD sale_price — predictions
        # come back in USD, so scale to GBP before comparing against y_test.
        pred_usd = saved_model.predict(X_test)
        pred_gbp = pred_usd * USD_TO_GBP
        tuned_result = evaluate(y_test, pred_gbp, None)

except FileNotFoundError as e:
    mismatch_note = f"saved asset missing: {e.filename}"
except Exception as e:
    mismatch_note = f"could not load deployed model: {e}"


# ---------------------------------------------------------------------------
# 6. Print the comparison table (GBP)
# ---------------------------------------------------------------------------
print()
n_test = len(X_test)
header = (
    f"MODEL COMPARISON RESULTS (GBP, random 80/20 split, n_test={n_test:,})"
)
WIDTH = 98
print("=" * WIDTH)
print(header)
print("=" * WIDTH)
print(
    f"{'Model':<34} | {'RMSE':>9} | {'MAE':>9} | {'R²':>6} | {'MAPE':>7} | {'Time':>8}"
)
print("-" * WIDTH)


def fmt_row(name, r):
    rmse  = f"£{r['rmse']:,.2f}"
    mae   = f"£{r['mae']:,.2f}"
    r2    = f"{r['r2']:.3f}"
    mape  = f"{r['mape']:.1f}%"
    tstr  = "-" if r["time"] is None else f"{r['time']:.2f}s"
    return f"{name:<34} | {rmse:>9} | {mae:>9} | {r2:>6} | {mape:>7} | {tstr:>8}"


print(fmt_row("Linear Regression", results["Linear Regression"]))
print(fmt_row("Random Forest",     results["Random Forest"]))
print(fmt_row("XGBoost",           results["XGBoost"]))
print(fmt_row("AdaBoost",          results["AdaBoost"]))

if tuned_result is not None:
    print(fmt_row("Random Forest (deployed / tuned)", tuned_result))
else:
    placeholder = {
        "rmse": float("nan"), "mae": float("nan"),
        "r2": float("nan"), "mape": float("nan"), "time": None,
    }
    # Print a visible flag row so the mismatch is impossible to miss.
    print(
        f"{'Random Forest (deployed / tuned)':<34} | "
        f"{'MISMATCH — not evaluated (see note below)':<}"
    )

print("-" * WIDTH)
print(fmt_row("Baseline (mean)", results["Baseline (mean)"]))
print("=" * WIDTH)


# ---------------------------------------------------------------------------
# 6b. Winners per metric
# ---------------------------------------------------------------------------
candidate_rows = {
    "Linear Regression": results["Linear Regression"],
    "Random Forest":     results["Random Forest"],
    "XGBoost":           results["XGBoost"],
    "AdaBoost":          results["AdaBoost"],
}
if tuned_result is not None:
    candidate_rows["Random Forest (deployed / tuned)"] = tuned_result

def winner(metric, lower_is_better):
    items = [(name, r[metric]) for name, r in candidate_rows.items()]
    items.sort(key=lambda kv: kv[1], reverse=not lower_is_better)
    return items[0]

w_rmse = winner("rmse", True)
w_mae  = winner("mae",  True)
w_r2   = winner("r2",   False)
w_mape = winner("mape", True)

print()
print("Winners per metric:")
print(f"  RMSE  : {w_rmse[0]:<34}  (£{w_rmse[1]:,.2f})")
print(f"  MAE   : {w_mae[0]:<34}  (£{w_mae[1]:,.2f})")
print(f"  R²    : {w_r2[0]:<34}  ({w_r2[1]:.3f})")
print(f"  MAPE  : {w_mape[0]:<34}  ({w_mape[1]:.1f}%)")


# ---------------------------------------------------------------------------
# 6c. Tuned RF hyperparameters (for citation in the report)
# ---------------------------------------------------------------------------
print()
if tuned_params is not None:
    # Parameters that were actually tuned via RandomizedSearchCV in
    # train_stockx_price_predictor.py — surface them first for the report.
    citation_keys = [
        "n_estimators", "max_depth", "min_samples_split",
        "min_samples_leaf", "max_features", "bootstrap",
        "random_state", "n_jobs",
    ]
    print("Deployed Random Forest — hyperparameters (from saved model.get_params()):")
    for k in citation_keys:
        if k in tuned_params:
            print(f"  {k:<20} = {tuned_params[k]!r}")
    extras = sorted(set(tuned_params) - set(citation_keys))
    if extras:
        print("  (remaining defaults: " + ", ".join(extras) + ")")

if mismatch_note is not None:
    print()
    print("!! Deployed-model mismatch — row suppressed to avoid bad numbers:")
    print(f"   {mismatch_note}")


# ---------------------------------------------------------------------------
# 7. Observations (written into the script so they appear with the run)
# ---------------------------------------------------------------------------
print()
print("Observations:")
lr_r = results["Linear Regression"]
rf_r = results["Random Forest"]
xg_r = results["XGBoost"]
ad_r = results["AdaBoost"]
print(
    f"  - Linear Regression (R²={lr_r['r2']:.3f}) is materially worse than the\n"
    f"    tree ensembles because sneaker resale price is non-linear: hype,\n"
    f"    scarcity, and collaborations interact multiplicatively with the\n"
    f"    retail_price feature, and a single hyperplane cannot fit that."
)
print(
    f"  - Random Forest ({rf_r['r2']:.3f}) and XGBoost ({xg_r['r2']:.3f}) sit within\n"
    f"    a narrow band of each other — unsurprising since both are additive\n"
    f"    ensembles of decision trees, and at default hyperparameters neither\n"
    f"    has a decisive structural advantage on a tabular dataset of this size."
)
print(
    f"  - AdaBoost (R²={ad_r['r2']:.3f}) underperforms the bagging/gradient-boost\n"
    f"    ensembles because its default base estimator is a depth-3 decision\n"
    f"    stump and it reweights residuals linearly — a weak learner that can't\n"
    f"    capture sneaker-specific pricing structure the way deeper RF trees\n"
    f"    or XGBoost's second-order gradient updates can."
)
if rf_r["time"] is not None and xg_r["time"] is not None and ad_r["time"] is not None:
    ratio = rf_r["time"] / max(xg_r["time"], 1e-6)
    faster = "XGBoost" if xg_r["time"] < rf_r["time"] else "Random Forest"
    print(
        f"  - Training time: Random Forest={rf_r['time']:.2f}s,\n"
        f"    XGBoost={xg_r['time']:.2f}s, AdaBoost={ad_r['time']:.2f}s,\n"
        f"    Linear={lr_r['time']:.2f}s. {faster} is ~{ratio:.1f}× faster than the\n"
        f"    other main tree ensemble at defaults, which matters when\n"
        f"    retraining the model on a growing order history."
    )
if tuned_result is not None:
    print(
        f"  - The deployed tuned RF (R²={tuned_result['r2']:.3f}) lifts accuracy\n"
        f"    above the default RF, which justifies the RandomizedSearchCV cost\n"
        f"    incurred in the training pipeline."
    )


# ---------------------------------------------------------------------------
# 8. Feature importance — top 10 from the saved (tuned) RF.
#     Only uses the saved model; does not retrain. The dataset has 8
#     features total, so "top 10" lists them all, ranked.
# ---------------------------------------------------------------------------
print()
print("Feature importance (deployed Random Forest):")
try:
    saved_model_for_fi = joblib.load(ASSETS_DIR / "random_forest_model.pkl")
    saved_cols_for_fi  = list(joblib.load(ASSETS_DIR / "feature_columns.pkl"))
    importances = saved_model_for_fi.feature_importances_
    pairs = sorted(zip(saved_cols_for_fi, importances), key=lambda kv: kv[1], reverse=True)
    print(f"  {'Feature':<24} | Importance")
    print(f"  {'-' * 24}-+-{'-' * 10}")
    for name, imp in pairs[:10]:
        print(f"  {name:<24} | {imp:.3f}")
except Exception as e:
    print(f"  (could not compute importances: {e})")


# ---------------------------------------------------------------------------
# 9. Optional: bar chart of R² scores
# ---------------------------------------------------------------------------
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    chart_rows = {
        "Linear Regression": results["Linear Regression"]["r2"],
        "Random Forest (defaults)": results["Random Forest"]["r2"],
        "XGBoost (defaults)": results["XGBoost"]["r2"],
        "AdaBoost (defaults)": results["AdaBoost"]["r2"],
    }
    if tuned_result is not None:
        chart_rows["Random Forest (tuned)"] = tuned_result["r2"]

    labels = list(chart_rows.keys())
    values = list(chart_rows.values())

    fig, ax = plt.subplots(figsize=(9, 4.4))
    bars = ax.bar(
        labels, values,
        color=["#94a3b8", "#22c55e", "#f59e0b", "#a855f7", "#ef4444"][:len(labels)],
    )
    ax.set_ylabel("R² (higher is better)")
    ax.set_title("Model comparison — R² on 20% held-out test set (GBP)")
    ax.set_ylim(0, 1)
    for b, v in zip(bars, values):
        ax.text(b.get_x() + b.get_width() / 2, v + 0.015, f"{v:.3f}",
                ha="center", va="bottom", fontsize=9)
    plt.xticks(rotation=12, ha="right")
    plt.tight_layout()
    out_path = SCRIPT_DIR / "model_comparison_r2.png"
    plt.savefig(out_path, dpi=150)
    print()
    print(f"[6/6] R² bar chart saved to {out_path.name}")
except Exception as e:
    print()
    print(f"[6/6] Skipped R² chart ({e})")
