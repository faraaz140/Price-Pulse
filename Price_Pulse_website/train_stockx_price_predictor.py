"""
Price Pulse — Random Forest training pipeline.

What this script does, in plain English:
  1. Loads ~100,000 past sneaker sales from the database (db.db).
  2. Cleans them up and creates a few helper columns (sale_month, year,
     days_since_release) and turns text categories like "Yeezy" or
     "Off-White" into numbers so the model can understand them.
  3. Splits the data 80% / 20%. The 80% is for training, the 20% is
     held back to test how accurate the trained model is.
  4. Trains a Random Forest — basically 100s of decision trees that
     each take a vote on the sale price; the average vote is the
     prediction.
  5. Automatically tries 10 different combinations of model settings
     (number of trees, depth, etc.) to find the best one.
  6. Measures how accurate the final model is using RMSE, MAE, MAPE
     and R² on the held-out test set, and flags any sneaker whose
     average error is above 20%.
  7. Saves the trained model and all the lookup tables to disk so the
     Flask web app can load them and serve live predictions.

Every step below is labelled [1/7] ... [7/7] in its print statements so
you can follow along in the terminal.

Technical summary:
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
# Paths — where the data lives and where the trained model is saved
# ---------------------------------------------------------------------------
# In plain English: this section just sets up the folder locations the
# script needs. It points to:
#   1. db.db           — the SQLite database with all the historical
#                        sneaker sales (the "training data").
#   2. the CSV backup  — used only if the database is missing.
#   3. model_assets/   — the folder where the trained model will be
#                        saved so the Flask web app can load it later.
# Resolve paths relative to this script so it runs the same from any CWD
# (important because PHP may invoke Python from a different working directory).
SCRIPT_DIR = Path(__file__).resolve().parent
DB_PATH = SCRIPT_DIR / "db.db"
CSV_PATH = SCRIPT_DIR / "StockX-Data-Contest-2019-3.csv"  # fallback only
ASSETS_DIR = SCRIPT_DIR / "model_assets"
ASSETS_DIR.mkdir(exist_ok=True)


# ---------------------------------------------------------------------------
# 1. Load data — read every historical sneaker sale into a table
# ---------------------------------------------------------------------------
# In plain English: here the script reads the ~100,000 past sneaker sales
# from the database (or the CSV backup) and loads them into a pandas
# DataFrame — basically a spreadsheet in memory. Every row is ONE sale
# and every column is a piece of information about that sale (brand,
# sneaker name, retail price, sale price, shoe size, buyer region, dates).
# We then tidy up the column names and convert prices like "$1,097" into
# plain numbers so the maths works later on.
#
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

# Make column names easier to work with: lowercase, replace spaces with
# underscores (so "Sneaker Name" becomes "sneaker_name"), and rename the
# order_date column to the shorter "date".
df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
df = df.rename(columns={"order_date": "date"})

# Strip surrounding whitespace from string columns (the Brand column in the
# source CSV has a leading space e.g. " Yeezy").
for col in ["brand", "sneaker_name", "buyer_region"]:
    df[col] = df[col].astype(str).str.strip()

# Convert price strings like "$1,097" into the number 1097.0 so we can
# do arithmetic on them. We strip the dollar sign and commas, then cast
# to float.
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
# 2. Feature engineering — build the 8 input columns the model will learn from
# ---------------------------------------------------------------------------
# In plain English: the model only understands numbers, but our raw data
# has dates ("15/04/2022") and text categories ("Yeezy", "Off-White").
# So we do two things here:
#   (a) Create extra number columns derived from the dates, e.g.
#       "days_since_release" = how old the sneaker was when it sold.
#       This helps the model spot lifecycle patterns (release spike,
#       later scarcity appreciation, etc).
#   (b) Turn text categories into numbers using LabelEncoder:
#       "Yeezy" -> 0, "Off-White" -> 1. Every brand / sneaker name /
#       shoe size / region gets its own unique integer ID. Same thing
#       with the buyer region. The encoders themselves are saved to
#       disk later so the live web app converts new inputs the exact
#       same way.
#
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

# Pull out the month and year as separate numbers — this lets the model
# pick up on seasonal patterns (e.g. hype around back-to-school).
df["sale_month"] = df["date"].dt.month
df["sale_year"] = df["date"].dt.year
# How old was the sneaker (in days) when it sold? Release-day hype vs.
# scarcity years later behave very differently, so this single number
# captures a lot of signal.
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

# One encoder per text column. Each encoder builds a little lookup
# table: "Yeezy" -> 0, "Off-White" -> 1, etc. We do this once now on the
# full dataset so every possible category gets its own integer ID.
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
# 3. Build feature matrix / target — decide what the model sees and splits
# ---------------------------------------------------------------------------
# In plain English:
#   X = the 8 INPUT columns the model will look at to make a prediction.
#   y = the ONE column it's trying to predict (the actual sale price).
#
# Then we split the rows into two piles:
#   80% for training  (the model learns patterns from these)
#   20% for testing   (held back so we can measure how accurate it is
#                      on sales it has NEVER seen before).
# The random_state=42 is just a fixed seed so the split is the same
# every time we run the script — crucial for reproducible results.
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
# 4. Baseline model — train a first Random Forest with sensible defaults
# ---------------------------------------------------------------------------
# In plain English: this is our "first draft" model. A Random Forest is
# basically a big group of decision trees (here: 200 of them) where each
# tree looks at a random slice of the data, makes its own prediction,
# and the final answer is the average of all their predictions.
# Thinking of it like a committee: no single tree sees everything, but
# their collective vote is usually more reliable than any individual one.
#
# The settings below (n_estimators, max_depth, etc.) are reasonable
# starting points. Section 5 below tries lots of different combinations
# to find ones that do even better.
#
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
# 5. Hyperparameter tuning — find the best combination of model settings
# ---------------------------------------------------------------------------
# In plain English: a Random Forest has knobs you can tune (how many
# trees, how deep each tree grows, etc.). There are hundreds of possible
# combinations. Trying all of them would take hours.
#
# Instead we use RandomizedSearchCV:
#   * It picks 10 RANDOM combinations from the possibilities below.
#   * For each combination, it trains the model 5 times on 5 different
#     slices of the training data (this is called "5-fold cross-
#     validation") to check the setting is genuinely good and not just
#     lucky on one slice.
#   * It keeps the combination that scored best on average.
#
# The winning settings are then used to train the final model on the
# full training set. That final model is what gets saved to disk.
#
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

# best_estimator_ is the fully-trained model that used the winning
# combination of settings. This is the model we'll save to disk and
# the Flask web app will load to make live predictions.
# Retrain final model using best hyperparameters on the full training set.
model = search.best_estimator_


# ---------------------------------------------------------------------------
# 6. Evaluation — measure how accurate the trained model actually is
# ---------------------------------------------------------------------------
# In plain English: we ask the trained model to predict the sale price
# for every row in the test set (the 20% it has NEVER seen). Then we
# compare those predictions against the real sale prices to score how
# wrong they are, using four different measures:
#
#   RMSE (Root Mean Squared Error) — average error in dollars, but
#         penalises big misses more than small ones.
#   MAE  (Mean Absolute Error)      — average error in dollars, treating
#         all misses equally. Easier to intuit than RMSE.
#   MAPE (Mean Absolute % Error)    — average error as a PERCENTAGE of
#         the real price. 5% MAPE = "on average we're within 5% of
#         the true value". Scale-independent.
#   R^2  (R-squared)                 — 0 to 1, where 1 means perfect
#         predictions and 0 means no better than guessing the average.
#
# After scoring the whole test set, we also break the error down PER
# SNEAKER. Any sneaker whose average error is bigger than 20% gets
# flagged as "low confidence" and written to confidence_flags.csv so
# the web app can show a warning badge on it.
print("[6/7] Evaluating on held-out test set...")
# Ask the model to predict the sale price for every held-out row.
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
# 7. Persist assets — save the model + encoders so the web app can use them
# ---------------------------------------------------------------------------
# training takes minutes and uses ~100,000 rows of
# data. The Flask web app only needs to make predictions, not train.
# So we freeze the trained model and all four encoders to disk here
# as .pkl files (using joblib, which is sklearn's recommended way to
# save scikit-learn objects). Next time the web app starts up, it
# loads these files in a fraction of a second and is ready to predict.
#
# We also save the feature_columns list — that's the order we expect
# the 8 input columns in. The web app uses this same order so the
# model sees inputs in the EXACT same layout it was trained on.
#
# All artefacts go into model_assets/ so the inference script has a single
# predictable load location. feature_columns is saved so inference always
# constructs its input matrix in the exact training-time column order.
print("[7/7] Saving model assets...")
# The trained model itself — what actually makes the predictions.
joblib.dump(model, ASSETS_DIR / "random_forest_model.pkl")
joblib.dump(encoder_brand, ASSETS_DIR / "encoder_brand.pkl")
joblib.dump(encoder_sneaker, ASSETS_DIR / "encoder_sneaker.pkl")
joblib.dump(encoder_shoe_size, ASSETS_DIR / "encoder_shoe_size.pkl")
joblib.dump(encoder_buyer_region, ASSETS_DIR / "encoder_buyer_region.pkl")
# The list of 8 column names in the correct order. The web app uses
# this so it always feeds inputs to the model in the same layout.
joblib.dump(feature_columns, ASSETS_DIR / "feature_columns.pkl")

# For each distinct sneaker, remember its average historical sale price.
# The web app uses this to show whether the live prediction is above or
# below the long-run average (i.e. "rising", "stable", or "declining").
# Computing it once here and saving it to disk means the web app doesn't
# have to re-crunch the whole dataset every time someone loads a page.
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
