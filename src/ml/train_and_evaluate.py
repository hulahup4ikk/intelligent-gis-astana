"""
ML Training & Scientific Verification Pipeline for Urban Heat Island (LST / SUHI) Forecasting.

Implements:
  - 5-Fold Spatial Block Cross-Validation (5 km x 5 km blocks, preventing spatial autocorrelation leakage)
  - Baseline Benchmarking: Historical Mean Persistence & OLS Spatial Regression (NDVI + Water Distance)
  - Multi-Model Comparison: OLS (All), Random Forest, LightGBM
  - Temporal Hold-Out Evaluation (Trained on 2023-2025 composite, tested on unseen 2026 composite)
  - Auxiliary Optical Spectral Mixer (maps land cover edits -> expected NDVI/NDWI/NDBI/Albedo for What-If simulation)

Author: Ivan Kuznetsov (Machine Learning & Spatial Data Science Engineer)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold

LAND_COVER_COLS = [
    "tree_frac",
    "grass_frac",
    "crop_frac",
    "built_frac",
    "bare_frac",
    "water_frac",
]

MORPH_COLS = [
    "dist_water_m",
    "dist_park_m",
    "nbr_tree_3",
    "nbr_built_3",
    "nbr_water_3",
    "nbr_tree_5",
    "nbr_built_5",
]

SPECTRAL_TRAIN_COLS = ["ndvi_train", "ndwi_train", "ndbi_train", "albedo_train"]
SPECTRAL_2026_COLS = ["ndvi_2026", "ndwi_2026", "ndbi_2026", "albedo_2026"]
MODEL_SPECTRAL_COLS = ["ndvi", "ndwi", "ndbi", "albedo"]
FEATURE_COLS = LAND_COVER_COLS + MORPH_COLS + MODEL_SPECTRAL_COLS


def _prepare_feature_matrix(df: pd.DataFrame, suffix: str) -> np.ndarray:
    renamed = df.rename(
        columns={
            f"ndvi_{suffix}": "ndvi",
            f"ndwi_{suffix}": "ndwi",
            f"ndbi_{suffix}": "ndbi",
            f"albedo_{suffix}": "albedo",
        }
    )
    return renamed[FEATURE_COLS].values


def _eval_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    return {
        "r2": round(float(r2_score(y_true, y_pred)), 4),
        "rmse_c": round(float(root_mean_squared_error(y_true, y_pred)), 3),
        "mae_c": round(float(mean_absolute_error(y_true, y_pred)), 3),
    }


def train_and_evaluate(
    data_dir: Path | str = "data/astana",
    models_dir: Path | str = "models",
) -> Dict[str, Any]:
    """Run Spatial K-Fold CV, Temporal Holdout 2026, and persist trained model bundle + metrics."""
    data_path = Path(data_dir)
    out_models = Path(models_dir)
    out_models.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(data_path / "astana_parcels.csv.gz")
    with open(data_path / "astana_meteo_summary.json", encoding="utf-8") as f:
        meteo_summary = json.load(f)

    ref_train_c = float(meteo_summary["ref_green_lst_train_c"])
    ref_2026_c = float(meteo_summary["ref_green_lst_2026_c"])

    X_train = _prepare_feature_matrix(df, "train")
    y_lst_train = df["lst_train"].values
    y_suhi_train = df["suhi_train"].values
    groups = df["spatial_block"].values

    X_2026 = _prepare_feature_matrix(df, "2026")
    y_lst_2026 = df["lst_2026"].values

    # 1. 5-Fold Spatial Block Cross-Validation (5 km x 5 km blocks)
    gkf = GroupKFold(n_splits=5)
    preds: Dict[str, np.ndarray] = {
        "baseline_hist_mean": np.zeros(len(df)),
        "baseline_ols_ndvi_water": np.zeros(len(df)),
        "ols_all_features": np.zeros(len(df)),
        "random_forest": np.zeros(len(df)),
        "lightgbm": np.zeros(len(df)),
    }
    fold_metrics: List[Dict[str, Any]] = []

    X_ols2 = df[["ndvi_train", "dist_water_m"]].values
    for fold_idx, (tr_i, va_i) in enumerate(gkf.split(X_train, y_lst_train, groups), start=1):
        preds["baseline_hist_mean"][va_i] = y_lst_train[tr_i].mean()

        ols2 = LinearRegression().fit(X_ols2[tr_i], y_lst_train[tr_i])
        preds["baseline_ols_ndvi_water"][va_i] = ols2.predict(X_ols2[va_i])

        ols_all = LinearRegression().fit(X_train[tr_i], y_lst_train[tr_i])
        preds["ols_all_features"][va_i] = ols_all.predict(X_train[va_i])

        rf = RandomForestRegressor(
            n_estimators=150, max_depth=14, min_samples_leaf=5, n_jobs=-1, random_state=42
        ).fit(X_train[tr_i], y_lst_train[tr_i])
        preds["random_forest"][va_i] = rf.predict(X_train[va_i])

        lgbm = lgb.LGBMRegressor(
            n_estimators=500,
            learning_rate=0.04,
            num_leaves=31,
            min_child_samples=20,
            subsample=0.8,
            colsample_bytree=0.8,
            random_state=42,
            verbose=-1,
        ).fit(X_train[tr_i], y_lst_train[tr_i])
        preds["lightgbm"][va_i] = lgbm.predict(X_train[va_i])

        fold_metrics.append(
            {
                "fold": fold_idx,
                "n_val_parcels": int(len(va_i)),
                "n_val_blocks": int(len(np.unique(groups[va_i]))),
                "lightgbm": _eval_metrics(y_lst_train[va_i], preds["lightgbm"][va_i]),
            }
        )

    cv_summary = {name: _eval_metrics(y_lst_train, p) for name, p in preds.items()}

    # 2. Temporal Holdout (Trained on 2023-2025 SUHI anomaly, evaluated on unseen 2026)
    suhi_holdout_model = lgb.LGBMRegressor(
        n_estimators=500,
        learning_rate=0.04,
        num_leaves=31,
        min_child_samples=20,
        subsample=0.8,
        colsample_bytree=0.8,
        random_state=42,
        verbose=-1,
    ).fit(X_train, y_suhi_train)

    pred_lst_2026 = ref_2026_c + suhi_holdout_model.predict(X_2026)
    temporal_holdout = _eval_metrics(y_lst_2026, pred_lst_2026)

    # 3. Final Production SUHI Model (trained across multi-year 2023-2026 records for inference)
    X_combined = np.vstack([X_train, X_2026])
    y_suhi_combined = np.concatenate([y_suhi_train, df["suhi_2026"].values])
    prod_suhi_model = lgb.LGBMRegressor(
        n_estimators=550,
        learning_rate=0.04,
        num_leaves=31,
        min_child_samples=20,
        subsample=0.8,
        colsample_bytree=0.8,
        random_state=42,
        verbose=-1,
    ).fit(X_combined, y_suhi_combined)

    # 4. Auxiliary Optical Spectral Mixers (predict expected NDVI/NDWI/NDBI/Albedo from land cover)
    lc_morph_cols = LAND_COVER_COLS + ["nbr_tree_3", "nbr_built_3", "nbr_water_3"]
    X_lc = df[lc_morph_cols].values
    spectral_mixers: Dict[str, lgb.LGBMRegressor] = {}
    for target_col, short_name in zip(SPECTRAL_2026_COLS, MODEL_SPECTRAL_COLS):
        mixer = lgb.LGBMRegressor(
            n_estimators=200,
            learning_rate=0.05,
            num_leaves=23,
            min_child_samples=20,
            random_state=42,
            verbose=-1,
        ).fit(X_lc, df[target_col].values)
        spectral_mixers[short_name] = mixer

    # Feature importance ranking
    raw_imp = prod_suhi_model.feature_importances_.astype(float)
    norm_imp = raw_imp / raw_imp.sum()
    feature_importances = sorted(
        [
            {"feature": feat, "importance_pct": round(float(val * 100), 2)}
            for feat, val in zip(FEATURE_COLS, norm_imp)
        ],
        key=lambda x: x["importance_pct"],
        reverse=True,
    )

    rmse_base1 = cv_summary["baseline_hist_mean"]["rmse_c"]
    rmse_base2 = cv_summary["baseline_ols_ndvi_water"]["rmse_c"]
    rmse_lgb = cv_summary["lightgbm"]["rmse_c"]
    r2_base2 = cv_summary["baseline_ols_ndvi_water"]["r2"]
    r2_lgb = cv_summary["lightgbm"]["r2"]

    metrics_report = {
        "dataset": {
            "total_parcels": int(len(df)),
            "spatial_blocks_5km": int(df["spatial_block"].nunique()),
            "ref_green_lst_train_c": ref_train_c,
            "ref_green_lst_2026_c": ref_2026_c,
        },
        "spatial_cv_5fold": cv_summary,
        "spatial_cv_folds": fold_metrics,
        "temporal_holdout_2026": temporal_holdout,
        "acceptance_checks": {
            "r2_ge_0_75": bool(r2_lgb >= 0.75),
            "rmse_le_1_8": bool(rmse_lgb <= 1.8),
            "mae_le_1_4": bool(cv_summary["lightgbm"]["mae_c"] <= 1.4),
            "rmse_reduction_vs_hist_mean_pct": round((rmse_base1 - rmse_lgb) / rmse_base1 * 100, 1),
            "rmse_reduction_vs_ols_pct": round((rmse_base2 - rmse_lgb) / rmse_base2 * 100, 1),
            "r2_gain_vs_ols": round(r2_lgb - r2_base2, 4),
        },
        "feature_importances": feature_importances,
    }

    bundle = {
        "suhi_model": prod_suhi_model,
        "spectral_mixers": spectral_mixers,
        "feature_cols": FEATURE_COLS,
        "lc_morph_cols": lc_morph_cols,
        "ref_green_lst_2026_c": ref_2026_c,
    }

    joblib.dump(bundle, out_models / "lst_lightgbm_bundle.joblib", compress=3)
    with open(out_models / "evaluation_metrics.json", "w", encoding="utf-8") as f:
        json.dump(metrics_report, f, indent=2)

    print("=== 5-Fold Spatial Block CV Results ===")
    for k, v in cv_summary.items():
        print(f"  {k:26s} | R2={v['r2']:.4f} | RMSE={v['rmse_c']:.3f}C | MAE={v['mae_c']:.3f}C")
    print(f"=== Temporal Holdout 2026 ===\n  R2={temporal_holdout['r2']:.4f} | RMSE={temporal_holdout['rmse_c']:.3f}C | MAE={temporal_holdout['mae_c']:.3f}C")
    print(f"Bundle saved to {out_models / 'lst_lightgbm_bundle.joblib'}")
    return metrics_report


if __name__ == "__main__":
    train_and_evaluate()
