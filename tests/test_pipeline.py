import json
from pathlib import Path

from src.ml.forecast_engine import MicroclimateForecastEngine
from src.ml.optimize_nsga2 import GBIOptimizationEngine


def test_spatial_cv_acceptance_thresholds():
    metrics_path = Path("models/evaluation_metrics.json")
    assert metrics_path.exists()
    with open(metrics_path, encoding="utf-8") as f:
        metrics = json.load(f)

    lgb_cv = metrics["spatial_cv_5fold"]["lightgbm"]
    ols_cv = metrics["spatial_cv_5fold"]["baseline_ols_ndvi_water"]
    mean_cv = metrics["spatial_cv_5fold"]["baseline_hist_mean"]

    assert lgb_cv["r2"] >= 0.75
    assert lgb_cv["rmse_c"] <= 1.8
    assert lgb_cv["mae_c"] <= 1.4
    assert lgb_cv["rmse_c"] < ols_cv["rmse_c"]
    assert lgb_cv["rmse_c"] < mean_cv["rmse_c"]


def test_nsga2_respects_budget_across_modes():
    fe = MicroclimateForecastEngine()
    oe = GBIOptimizationEngine(fe)

    for mode in ("green", "blue", "mixed_green_blue"):
        res = oe.optimize(target_area_id="Nura", budget_sq_meters=40000.0, infrastructure_type=mode)
        assert res["allocated_sq_meters"] <= 40000.0
        assert len(res["suggested_parcels"]) >= 1
        assert res["execution_time_ms"] < 3000.0
        for p in res["suggested_parcels"]:
            assert p["delta_lst_c"] < 0.0
            if mode == "green":
                assert p["type"] == "park_zone"
            elif mode == "blue":
                assert p["type"] == "cooling_pond"
