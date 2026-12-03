"""
Real-Time Microclimate Surrogate Inference & "What-If" Simulation Engine.

Uses the trained LightGBM SUHI surrogate model and auxiliary optical spectral mixers
to simulate Land Surface Temperature (LST) changes in sub-second latency when an
urban planner modifies land cover (tree canopy, water retention, permeable paving)
inside any Astana bounding box or parcel.

Author: Ivan Kuznetsov (Machine Learning & Spatial Data Science Engineer)
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List

import joblib
import numpy as np
import pandas as pd

from src.ml.train_and_evaluate import FEATURE_COLS


class MicroclimateForecastEngine:
    """In-memory LightGBM surrogate engine for fast What-If UHI simulations."""

    def __init__(
        self,
        parcels_path: Path | str = "data/astana/astana_parcels.csv.gz",
        bundle_path: Path | str = "models/lst_lightgbm_bundle.joblib",
    ) -> None:
        self.parcels_df = pd.read_csv(parcels_path)
        self.bundle = joblib.load(bundle_path)
        self.suhi_model = self.bundle["suhi_model"]
        self.spectral_mixers = self.bundle["spectral_mixers"]
        self.lc_morph_cols: List[str] = self.bundle["lc_morph_cols"]
        self.ref_green_lst_c: float = float(self.bundle["ref_green_lst_2026_c"])
        self.city_hotspot_threshold_c: float = float(self.parcels_df["lst_2026"].quantile(0.75))

        X_base = self._extract_feature_matrix(self.parcels_df)
        self.parcels_df["pred_lst_baseline"] = self.ref_green_lst_c + self.suhi_model.predict(X_base)

    @staticmethod
    def _extract_feature_matrix(df: pd.DataFrame) -> np.ndarray:
        renamed = df.rename(
            columns={
                "ndvi_2026": "ndvi",
                "ndwi_2026": "ndwi",
                "ndbi_2026": "ndbi",
                "albedo_2026": "albedo",
            }
        )
        return renamed[FEATURE_COLS].values

    def select_parcels_in_bounds(self, bounds: List[float]) -> pd.DataFrame:
        """Select parcels inside [min_lon, min_lat, max_lon, max_lat], falling back to nearest parcel."""
        min_lon, min_lat, max_lon, max_lat = bounds
        mask = (
            (self.parcels_df["lon"] >= min_lon)
            & (self.parcels_df["lon"] <= max_lon)
            & (self.parcels_df["lat"] >= min_lat)
            & (self.parcels_df["lat"] <= max_lat)
        )
        sub = self.parcels_df[mask].copy()
        if len(sub) > 0:
            return sub

        c_lon = (min_lon + max_lon) / 2.0
        c_lat = (min_lat + max_lat) / 2.0
        dist2 = (self.parcels_df["lon"] - c_lon) ** 2 + (self.parcels_df["lat"] - c_lat) ** 2
        return self.parcels_df.loc[dist2.nsmallest(4).index].copy()

    def predict_batch_intervention(
        self,
        sub: pd.DataFrame,
        tree_canopy_pct: float,
        water_retention_pct: float,
        permeable_paving_pct: float,
    ) -> Dict[str, Any]:
        """Vectorized batch LST simulation over any subset of Astana parcels."""
        total_int_pct = float(tree_canopy_pct + water_retention_pct + permeable_paving_pct)
        baseline_lst = sub["pred_lst_baseline"].values
        if total_int_pct <= 0.0:
            return {
                "projected_lst": baseline_lst,
                "delta_lst": np.zeros_like(baseline_lst),
                "added_gbi_ha": 0.0,
                "delta_tree_mean": 0.0,
                "delta_water_mean": 0.0,
            }

        scale = 1.0 if total_int_pct <= 100.0 else 100.0 / total_int_pct
        add_tree = (tree_canopy_pct * scale) / 100.0
        add_water = (water_retention_pct * scale) / 100.0
        add_perm = (permeable_paving_pct * scale) / 100.0

        sim = sub.copy()
        convertible = np.clip(sim["built_frac"].values + sim["bare_frac"].values, 0.0, 1.0)
        frac_total = add_tree + add_water + add_perm

        delta_tree = convertible * add_tree
        delta_water = convertible * add_water
        delta_grass = convertible * (0.55 * add_perm)

        used = np.minimum(convertible, convertible * frac_total)
        built_share = np.divide(
            sim["built_frac"].values,
            convertible,
            out=np.zeros_like(convertible),
            where=convertible > 1e-6,
        )
        bare_share = 1.0 - built_share

        sim["built_frac"] = np.clip(sim["built_frac"].values - used * built_share, 0.0, 1.0)
        sim["bare_frac"] = np.clip(sim["bare_frac"].values - used * bare_share, 0.0, 1.0)
        sim["tree_frac"] = np.clip(sim["tree_frac"].values + delta_tree, 0.0, 1.0)
        sim["water_frac"] = np.clip(sim["water_frac"].values + delta_water, 0.0, 1.0)
        sim["grass_frac"] = np.clip(sim["grass_frac"].values + delta_grass, 0.0, 1.0)

        sim["nbr_tree_3"] = np.clip(sim["nbr_tree_3"].values + delta_tree * 0.45, 0.0, 1.0)
        sim["nbr_water_3"] = np.clip(sim["nbr_water_3"].values + delta_water * 0.45, 0.0, 1.0)
        sim["nbr_built_3"] = np.clip(sim["nbr_built_3"].values - used * built_share * 0.45, 0.0, 1.0)
        sim["nbr_tree_5"] = np.clip(sim["nbr_tree_5"].values + delta_tree * 0.22, 0.0, 1.0)
        sim["nbr_built_5"] = np.clip(sim["nbr_built_5"].values - used * built_share * 0.22, 0.0, 1.0)

        if add_tree >= 0.15:
            sim["dist_park_m"] = sim["dist_park_m"].values * max(0.15, 1.0 - add_tree)
        if add_water >= 0.05:
            sim["dist_water_m"] = sim["dist_water_m"].values * max(0.10, 1.0 - 1.5 * add_water)

        X_lc_orig = sub[self.lc_morph_cols].values
        X_lc_sim = sim[self.lc_morph_cols].values
        for short_name, col_2026 in [
            ("ndvi", "ndvi_2026"),
            ("ndwi", "ndwi_2026"),
            ("ndbi", "ndbi_2026"),
            ("albedo", "albedo_2026"),
        ]:
            mixer = self.spectral_mixers[short_name]
            delta_spec = mixer.predict(X_lc_sim) - mixer.predict(X_lc_orig)
            updated = sim[col_2026].values + delta_spec
            updated = np.clip(updated, -1.0, 1.0) if short_name != "albedo" else np.clip(updated, 0.02, 0.80)
            sim[col_2026] = updated

        X_sim = self._extract_feature_matrix(sim)
        projected_lst = self.ref_green_lst_c + self.suhi_model.predict(X_sim)
        return {
            "projected_lst": projected_lst,
            "delta_lst": projected_lst - baseline_lst,
            "added_gbi_ha": float(np.sum(delta_tree + delta_water + 0.5 * delta_grass) * 4.41),
            "delta_tree_mean": float(np.mean(delta_tree)),
            "delta_water_mean": float(np.mean(delta_water)),
        }

    def simulate_what_if(
        self,
        bounds: List[float],
        tree_canopy_pct: float = 0.0,
        water_retention_pct: float = 0.0,
        permeable_paving_pct: float = 0.0,
    ) -> Dict[str, Any]:
        """Simulate projected LST and cooling delta for a target bounding box."""
        t0 = time.perf_counter()
        sub = self.select_parcels_in_bounds(bounds)
        baseline_mean = float(np.mean(sub["pred_lst_baseline"].values))

        batch = self.predict_batch_intervention(
            sub, tree_canopy_pct, water_retention_pct, permeable_paving_pct
        )
        projected_lst = batch["projected_lst"]
        projected_mean = float(np.mean(projected_lst))
        delta_lst = projected_mean - baseline_mean

        added_ha = batch["added_gbi_ha"]
        cooling_radius_m = (
            int(round(min(380.0, 130.0 + 18.0 * np.sqrt(max(0.0, added_ha * 10.0)))))
            if added_ha > 0
            else 0
        )
        conn_gain = round(
            float(min(45.0, batch["delta_tree_mean"] * 28.0 + batch["delta_water_mean"] * 35.0)), 1
        )
        hotspots = int(np.sum(projected_lst >= self.city_hotspot_threshold_c))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        return {
            "status": "simulated",
            "bounds": bounds,
            "parcels_evaluated": int(len(sub)),
            "converted_gbi_hectares": round(added_ha, 2),
            "baseline_lst_celsius": round(baseline_mean, 2),
            "mean_projected_lst_celsius": round(projected_mean, 2),
            "delta_lst_celsius": round(delta_lst, 2),
            "cooling_radius_m": cooling_radius_m,
            "connectivity_gain_pct": conn_gain,
            "uhi_intensity_hotspots_detected": hotspots,
            "inference_time_ms": round(elapsed_ms, 2),
            "message": "What-If spatial forecast calculated successfully using trained LightGBM surrogate model",
        }
