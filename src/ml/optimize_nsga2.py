"""
Multi-Objective Genetic Optimization Engine (NSGA-II) for Green-Blue Infrastructure Allocation.

Implements fast non-dominated sorting and crowding distance selection (Deb et al., 2002)
to discover Pareto-optimal urban parcels under spatial area/budget constraints, balancing:
  1. Maximizing thermal cooling impact (predicted via trained LightGBM surrogate)
  2. Maximizing ecological network connectivity gain (bridging NetworkX GBI hubs)
  3. Minimizing implementation cost / land conversion burden

Author: Ivan Kuznetsov (Machine Learning & Spatial Data Science Engineer)
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd

from src.ml.forecast_engine import MicroclimateForecastEngine
from src.ml.graph_network import load_gbi_graph


def _fast_non_dominated_sort(objectives: np.ndarray) -> List[List[int]]:
    """
    Vectorized Deb et al. (2002) fast non-dominated sorting for minimization objectives (N x M).
    """
    le = objectives[:, None, :] <= objectives[None, :, :]
    lt = objectives[:, None, :] < objectives[None, :, :]
    dominates = np.all(le, axis=2) & np.any(lt, axis=2)
    np.fill_diagonal(dominates, False)

    domination_count = dominates.sum(axis=0)
    fronts: List[List[int]] = []
    current = np.where(domination_count == 0)[0].tolist()
    while current:
        fronts.append(current)
        dominated_by_current = dominates[current].sum(axis=0)
        domination_count = domination_count - dominated_by_current
        # Mark already assigned as -1 so they aren't picked again
        domination_count[current] = -1
        current = np.where(domination_count == 0)[0].tolist()
    return fronts


def _crowding_distance(objectives: np.ndarray, front: List[int]) -> np.ndarray:
    """Compute crowding distance for individuals in a Pareto front."""
    k = len(front)
    distances = np.zeros(k, dtype=float)
    if k <= 2:
        distances[:] = np.inf
        return distances

    sub_obj = objectives[front]
    for m in range(sub_obj.shape[1]):
        order = np.argsort(sub_obj[:, m])
        distances[order[0]] = np.inf
        distances[order[-1]] = np.inf
        span = sub_obj[order[-1], m] - sub_obj[order[0], m]
        if span <= 1e-12:
            continue
        for j in range(1, k - 1):
            distances[order[j]] += (sub_obj[order[j + 1], m] - sub_obj[order[j - 1], m]) / span
    return distances


def _parse_district_filter(target_area_id: str) -> str | None:
    norm = target_area_id.strip().lower()
    if norm in ("all", "astana", "all_districts", ""):
        return None
    for d in ("Yesil", "Nura", "Almaty", "Saryarka", "Baikonur"):
        if d.lower() in norm or (d == "Yesil" and "esil" in norm):
            return d
    return None


class GBIOptimizationEngine:
    """NSGA-II Spatial Optimizer integrating LightGBM cooling estimates & NetworkX graph hubs."""

    def __init__(
        self,
        forecast_engine: MicroclimateForecastEngine,
        graph_path: Path | str = "data/astana/astana_gbi_graph.json",
    ) -> None:
        self.forecast_engine = forecast_engine
        self.graph_data = load_gbi_graph(graph_path)
        self.hubs = self.graph_data["nodes"]
        self.hub_xy = np.array([[h["x_utm"], h["y_utm"]] for h in self.hubs], dtype=float)
        self.hub_betw = np.array([h["betweenness_centrality"] for h in self.hubs], dtype=float)

    def _build_candidates(
        self, target_area_id: str, infrastructure_type: str, max_candidates: int = 40
    ) -> pd.DataFrame:
        df = self.forecast_engine.parcels_df
        district = _parse_district_filter(target_area_id)
        if district:
            pool = df[df["district"] == district].copy()
        else:
            pool = df[df["district"] != "Suburban"].copy()

        # Select convertible urban hotspots (significant built-up / bare impervious surface)
        pool["convertible_frac"] = np.clip(pool["built_frac"] + pool["bare_frac"], 0.0, 1.0)
        pool = pool[pool["convertible_frac"] >= 0.30].copy()
        if len(pool) < 10:
            pool = df.copy()
            pool["convertible_frac"] = np.clip(pool["built_frac"] + pool["bare_frac"], 0.0, 1.0)

        # Prioritize top-N hottest urban parcels as candidate GBI intervention sites
        pool = pool.sort_values("pred_lst_baseline", ascending=False).head(max_candidates).reset_index(drop=True)

        # Realistic parcel lot size inside a 210m x 210m block (1.0 - 2.4 ha convertible lot)
        pool["lot_sq_m"] = np.round(np.clip(pool["convertible_frac"] * 26000.0, 9000.0, 24000.0), -2)

        # Precompute ML cooling effects in vectorized batch & graph connectivity bridge score
        if infrastructure_type in ("green", "mixed_green_blue"):
            batch_g = self.forecast_engine.predict_batch_intervention(
                pool, tree_canopy_pct=65.0, water_retention_pct=5.0, permeable_paving_pct=20.0
            )
            green_deltas = np.maximum(0.2, np.abs(batch_g["delta_lst"])).tolist()
        else:
            green_deltas = [0.0] * len(pool)

        if infrastructure_type in ("blue", "mixed_green_blue"):
            batch_b = self.forecast_engine.predict_batch_intervention(
                pool, tree_canopy_pct=30.0, water_retention_pct=45.0, permeable_paving_pct=15.0
            )
            blue_deltas = np.maximum(0.25, np.abs(batch_b["delta_lst"])).tolist()
        else:
            blue_deltas = [0.0] * len(pool)

        conn_gains = []
        for _, row in pool.iterrows():
            dists = np.hypot(self.hub_xy[:, 0] - row["x_utm"], self.hub_xy[:, 1] - row["y_utm"])
            near_mask = dists <= 1800.0
            n_near = int(np.sum(near_mask))
            centrality_sum = float(np.sum(self.hub_betw[near_mask])) if n_near > 0 else 0.0
            bridge_score = min(18.0, 2.2 * min(n_near, 4) + 25.0 * centrality_sum)
            conn_gains.append(round(bridge_score, 2))

        pool["delta_lst_green"] = green_deltas
        pool["delta_lst_blue"] = blue_deltas
        pool["conn_gain"] = conn_gains
        return pool

    def optimize(
        self,
        target_area_id: str = "ALL",
        budget_sq_meters: float = 50000.0,
        infrastructure_type: str = "mixed_green_blue",
        weight_cooling: float = 0.50,
        weight_connectivity: float = 0.35,
        weight_cost: float = 0.15,
        pop_size: int = 44,
        generations: int = 30,
    ) -> Dict[str, Any]:
        """Run NSGA-II to find Pareto-optimal GBI allocations under budget_sq_meters."""
        t0 = time.perf_counter()
        rng = np.random.default_rng(42)
        pool = self._build_candidates(target_area_id, infrastructure_type)
        m = len(pool)

        lots = pool["lot_sq_m"].values
        d_g = pool["delta_lst_green"].values
        d_b = pool["delta_lst_blue"].values
        c_gain = pool["conn_gain"].values

        allowed_modes = (
            [1] if infrastructure_type == "green" else [2] if infrastructure_type == "blue" else [1, 2]
        )

        def repair(chrom: np.ndarray) -> np.ndarray:
            chrom = chrom.copy()
            # Ensure feasible budget constraint sum(lots[chrom > 0]) <= budget_sq_meters
            active = np.where(chrom > 0)[0]
            while active.size > 0 and float(np.sum(lots[active])) > budget_sq_meters:
                drop_idx = rng.choice(active)
                chrom[drop_idx] = 0
                active = np.where(chrom > 0)[0]
            # If empty and budget allows smallest lot, activate best candidate
            if active.size == 0 and np.min(lots) <= budget_sq_meters:
                feasible = np.where(lots <= budget_sq_meters)[0]
                best = feasible[int(np.argmax(d_g[feasible] + d_b[feasible]))]
                chrom[best] = rng.choice(allowed_modes)
            return chrom

        def evaluate(chrom: np.ndarray) -> Tuple[float, float, float]:
            active = np.where(chrom > 0)[0]
            if active.size == 0:
                return (0.0, 0.0, 1e6)
            total_area = float(np.sum(lots[active]))
            cooling_sum = 0.0
            cost_sum = 0.0
            for idx in active:
                mode = chrom[idx]
                delta = d_g[idx] if mode == 1 else d_b[idx]
                cost_factor = 1.0 if mode == 1 else 1.35
                cooling_sum += delta * (lots[idx] / 10000.0)
                cost_sum += cost_factor * (lots[idx] / 10000.0)
            conn_total = float(np.sum(c_gain[active]))
            # NSGA-II minimizes objectives: (-cooling, -connectivity, +cost)
            return (-cooling_sum, -conn_total, cost_sum)

        # Initialize population
        population = []
        for _ in range(pop_size):
            chrom = np.zeros(m, dtype=int)
            n_pick = min(m, max(1, int(budget_sq_meters // 14000) + 1))
            chosen = rng.choice(m, size=n_pick, replace=False)
            for idx in chosen:
                chrom[idx] = rng.choice(allowed_modes)
            population.append(repair(chrom))

        for _ in range(generations):
            objs = np.array([evaluate(ind) for ind in population])
            fronts = _fast_non_dominated_sort(objs)
            rank = np.zeros(len(population), dtype=int)
            crowd = np.zeros(len(population), dtype=float)
            for r_idx, front in enumerate(fronts):
                cd = _crowding_distance(objs, front)
                for pos, ind_idx in enumerate(front):
                    rank[ind_idx] = r_idx
                    crowd[ind_idx] = cd[pos]

            # Binary tournament + crossover + mutation -> offspring
            offspring = []
            while len(offspring) < pop_size:
                p1, p2 = rng.choice(len(population), size=2, replace=False)
                parent_a = population[p1] if (rank[p1], -crowd[p1]) < (rank[p2], -crowd[p2]) else population[p2]
                p3, p4 = rng.choice(len(population), size=2, replace=False)
                parent_b = population[p3] if (rank[p3], -crowd[p3]) < (rank[p4], -crowd[p4]) else population[p4]

                mask = rng.random(m) < 0.5
                child = np.where(mask, parent_a, parent_b)
                for j in range(m):
                    if rng.random() < (1.5 / m):
                        child[j] = 0 if child[j] > 0 else rng.choice(allowed_modes)
                offspring.append(repair(child))

            combined = population + offspring
            comb_objs = np.array([evaluate(ind) for ind in combined])
            comb_fronts = _fast_non_dominated_sort(comb_objs)

            next_pop = []
            for front in comb_fronts:
                if len(next_pop) + len(front) <= pop_size:
                    next_pop.extend([combined[i] for i in front])
                else:
                    cd = _crowding_distance(comb_objs, front)
                    order = np.argsort(-cd)
                    needed = pop_size - len(next_pop)
                    next_pop.extend([combined[front[o]] for o in order[:needed]])
                    break
            population = next_pop

        final_objs = np.array([evaluate(ind) for ind in population])
        pareto_indices = _fast_non_dominated_sort(final_objs)[0]
        pareto_objs = final_objs[pareto_indices]

        # Normalize objectives on Pareto front and select weighted compromise
        mins = pareto_objs.min(axis=0)
        spans = np.where(pareto_objs.max(axis=0) - mins > 1e-9, pareto_objs.max(axis=0) - mins, 1.0)
        norm_objs = (pareto_objs - mins) / spans
        weights = np.array([weight_cooling, weight_connectivity, weight_cost], dtype=float)
        scores = norm_objs @ weights
        best_pos = int(np.argmin(scores))
        best_chrom = population[pareto_indices[best_pos]]

        active = np.where(best_chrom > 0)[0]
        suggested_parcels: List[Dict[str, Any]] = []
        total_alloc = 0.0
        weighted_cooling = 0.0
        total_conn = 0.0

        # Sort selected parcels by cooling impact
        active_sorted = sorted(
            active.tolist(),
            key=lambda idx: d_g[idx] if best_chrom[idx] == 1 else d_b[idx],
            reverse=True,
        )
        for prio, idx in enumerate(active_sorted, start=1):
            row = pool.iloc[idx]
            mode = int(best_chrom[idx])
            delta = float(d_g[idx] if mode == 1 else d_b[idx])
            lot_m2 = float(row["lot_sq_m"])
            base_lst = float(row["pred_lst_baseline"])
            total_alloc += lot_m2
            weighted_cooling += delta * lot_m2
            total_conn += float(c_gain[idx])

            suggested_parcels.append(
                {
                    "parcel_id": str(row["parcel_id"]),
                    "district": str(row["district"]),
                    "type": "park_zone" if mode == 1 else "cooling_pond",
                    "priority": prio,
                    "lat": float(row["lat"]),
                    "lon": float(row["lon"]),
                    "bounds": [
                        float(row["min_lon"]),
                        float(row["min_lat"]),
                        float(row["max_lon"]),
                        float(row["max_lat"]),
                    ],
                    "allocated_sq_m": lot_m2,
                    "baseline_lst_c": round(base_lst, 2),
                    "projected_lst_c": round(base_lst - delta, 2),
                    "delta_lst_c": round(-delta, 2),
                    "connectivity_gain_pct": float(c_gain[idx]),
                }
            )

        mean_reduction = round(weighted_cooling / total_alloc, 2) if total_alloc > 0 else 0.0
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        pareto_sample = [
            {
                "cooling_score": round(float(-pareto_objs[k, 0]), 2),
                "connectivity_gain_pct": round(float(-pareto_objs[k, 1]), 1),
                "cost_index": round(float(pareto_objs[k, 2]), 2),
                "selected": k == best_pos,
            }
            for k in range(min(12, len(pareto_indices)))
        ]

        return {
            "status": "optimized",
            "target_area_id": target_area_id,
            "budget_sq_meters": float(budget_sq_meters),
            "allocated_sq_meters": float(total_alloc),
            "infrastructure_type": infrastructure_type,
            "estimated_lst_reduction_celsius": mean_reduction,
            "ecological_connectivity_gain_pct": round(min(60.0, total_conn), 1),
            "pareto_frontier_size": int(len(pareto_indices)),
            "generations_evaluated": int(generations),
            "execution_time_ms": round(elapsed_ms, 2),
            "suggested_parcels": suggested_parcels,
            "pareto_frontier_sample": pareto_sample,
        }
