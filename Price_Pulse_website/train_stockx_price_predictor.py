import argparse
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.metrics import mean_absolute_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder


def parse_money(series: pd.Series) -> pd.Series:
    return (
        series.astype(str)
        .str.replace("$", "", regex=False)
        .str.replace(",", "", regex=False)
        .str.strip()
        .replace({"": np.nan, "nan": np.nan})
        .astype(float)
    )


def safe_mape(y_true: pd.Series, y_pred: np.ndarray) -> float:
    mask = y_true.abs() > 1e-8
    if not mask.any():
        return float("nan")
    return float(np.mean(np.abs((y_true[mask] - y_pred[mask]) / y_true[mask])) * 100.0)


def build_release_lookup(df: pd.DataFrame) -> dict:
    lookup = {}
    grouped = (
        df.dropna(subset=["Brand", "Sneaker Name", "Release Date"])
        .groupby(["Brand", "Sneaker Name"], as_index=False)["Release Date"]
        .min()
    )
    for _, row in grouped.iterrows():
        rel = row["Release Date"]
        key = f"{str(row['Brand']).strip().lower()}|{str(row['Sneaker Name']).strip().lower()}"
        lookup[key] = {
            "year": int(rel.year),
            "month": int(rel.month),
            "day": int(rel.day),
        }
    return lookup


def build_feature_frame(raw_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series, dict]:
    df = raw_df.copy()

    df["Sale Price"] = parse_money(df["Sale Price"])
    df["Retail Price"] = parse_money(df["Retail Price"])

    df["Order Date"] = pd.to_datetime(df["Order Date"], errors="coerce")
    df["Release Date"] = pd.to_datetime(df["Release Date"], errors="coerce")

    valid = (
        df["Sale Price"].notna()
        & df["Retail Price"].notna()
        & df["Order Date"].notna()
    )
    df = df.loc[valid].copy()

    default_release = pd.Timestamp("2020-01-01")
    df["Release Date Filled"] = df["Release Date"].fillna(default_release)

    df["order_year"] = df["Order Date"].dt.year
    df["order_month"] = df["Order Date"].dt.month
    df["order_day"] = df["Order Date"].dt.day

    df["release_year"] = df["Release Date Filled"].dt.year
    df["release_month"] = df["Release Date Filled"].dt.month
    df["release_day"] = df["Release Date Filled"].dt.day

    df["days_since_release"] = (
        (df["Order Date"] - df["Release Date Filled"]).dt.days.clip(lower=0).fillna(0)
    )

    feature_cols = [
        "Brand",
        "Sneaker Name",
        "Retail Price",
        "Shoe Size",
        "Buyer Region",
        "order_year",
        "order_month",
        "order_day",
        "release_year",
        "release_month",
        "release_day",
        "days_since_release",
    ]

    X = df[feature_cols].copy()
    y = df["Sale Price"].copy()
    release_lookup = build_release_lookup(df)

    X["_order_date"] = df["Order Date"].values
    return X, y, release_lookup


def build_preprocessor() -> ColumnTransformer:
    numeric_features = [
        "Retail Price",
        "Shoe Size",
        "order_year",
        "order_month",
        "order_day",
        "release_year",
        "release_month",
        "release_day",
        "days_since_release",
    ]
    categorical_features = ["Brand", "Sneaker Name", "Buyer Region"]

    return ColumnTransformer(
        transformers=[
            (
                "num",
                Pipeline(steps=[("imputer", SimpleImputer(strategy="median"))]),
                numeric_features,
            ),
            (
                "cat",
                Pipeline(
                    steps=[
                        ("imputer", SimpleImputer(strategy="most_frequent")),
                        ("onehot", OneHotEncoder(handle_unknown="ignore")),
                    ]
                ),
                categorical_features,
            ),
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Train sneaker pricing model bundle")
    parser.add_argument(
        "--data",
        default="StockX-Data-Contest-2019-3.csv",
        help="Path to the StockX CSV file",
    )
    parser.add_argument(
        "--model-out",
        default="stockx_price_predictor_rf.joblib",
        help="Where to save the trained model bundle",
    )
    args = parser.parse_args()

    data_path = Path(args.data)
    if not data_path.exists():
        raise FileNotFoundError(f"Could not find dataset at: {data_path.resolve()}")

    raw_df = pd.read_csv(data_path)
    X_full, y_full, release_lookup = build_feature_frame(raw_df)

    X_full = X_full.sort_values("_order_date").reset_index(drop=True)
    y_full = y_full.loc[X_full.index].reset_index(drop=True)

    split_idx = int(len(X_full) * 0.8)
    if split_idx < 1 or split_idx >= len(X_full):
        raise ValueError("Not enough rows for time-based train/test split.")

    X_train = X_full.iloc[:split_idx].drop(columns=["_order_date"])
    y_train = y_full.iloc[:split_idx]
    X_test = X_full.iloc[split_idx:].drop(columns=["_order_date"])
    y_test = y_full.iloc[split_idx:]

    preprocessor = build_preprocessor()

    point_model = Pipeline(
        steps=[
            ("preprocessor", preprocessor),
            (
                "model",
                RandomForestRegressor(
                    n_estimators=400,
                    random_state=42,
                    n_jobs=-1,
                    min_samples_leaf=2,
                ),
            ),
        ]
    )

    lower_model = Pipeline(
        steps=[
            ("preprocessor", build_preprocessor()),
            (
                "model",
                GradientBoostingRegressor(
                    loss="quantile",
                    alpha=0.1,
                    random_state=42,
                    n_estimators=250,
                    max_depth=3,
                ),
            ),
        ]
    )

    upper_model = Pipeline(
        steps=[
            ("preprocessor", build_preprocessor()),
            (
                "model",
                GradientBoostingRegressor(
                    loss="quantile",
                    alpha=0.9,
                    random_state=42,
                    n_estimators=250,
                    max_depth=3,
                ),
            ),
        ]
    )

    point_model.fit(X_train, y_train)
    lower_model.fit(X_train, y_train)
    upper_model.fit(X_train, y_train)

    point_preds = point_model.predict(X_test)
    lower_preds = lower_model.predict(X_test)
    upper_preds = upper_model.predict(X_test)

    mae = float(mean_absolute_error(y_test, point_preds))
    mape = safe_mape(y_test, point_preds)

    interval_low = np.minimum(lower_preds, upper_preds)
    interval_high = np.maximum(lower_preds, upper_preds)
    coverage = float(np.mean((y_test.values >= interval_low) & (y_test.values <= interval_high)) * 100.0)

    print(f"Rows used: {len(X_full):,}")
    print(f"Train rows: {len(X_train):,}")
    print(f"Test rows: {len(X_test):,}")
    print(f"MAE:  {mae:.2f}")
    print(f"MAPE: {mape:.2f}%")
    print(f"P10-P90 interval coverage: {coverage:.2f}%")

    bundle = {
        "bundle_version": 2,
        "point_model": point_model,
        "lower_model": lower_model,
        "upper_model": upper_model,
        "release_lookup": release_lookup,
        "metrics": {
            "mae": round(mae, 4),
            "mape_percent": round(mape, 4),
            "interval_coverage_percent": round(coverage, 4),
            "split_strategy": "time_based_80_20",
        },
        "default_release": {"year": 2020, "month": 1, "day": 1},
    }

    joblib.dump(bundle, args.model_out)
    print(f"Saved model bundle to: {Path(args.model_out).resolve()}")


if __name__ == "__main__":
    main()
