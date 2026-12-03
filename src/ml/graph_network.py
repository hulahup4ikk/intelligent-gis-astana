"""
Graph-Based Spatial Ecological Connectivity Engine (NetworkX).

Extracts contiguous Green-Blue Infrastructure (GBI) patches from Astana's 210m
parcel grid (derived from ESA WorldCover 10m + Landsat 8/9), constructs a weighted
spatial ecological network in UTM Zone 42N (EPSG:32642), and computes betweenness
centrality, degree centrality, connected components, and ecological connectivity.

Author: Ivan Kuznetsov & Zhetpis Baigulov
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import networkx as nx
import numpy as np
import pandas as pd
from scipy.ndimage import label

# Verified Astana green/blue landmark reference points (lat, lon)
ASTANA_LANDMARKS = [
    ("Astana Botanical Garden", 51.1075, 71.4171),
    ("Presidential Park", 51.1135, 71.4443),
    ("Triathlon Park", 51.1320, 71.4488),
    ("Zhetysu Park", 51.1360, 71.4386),
    ("Ataturk Park", 51.1520, 71.4314),
    ("Central Park (Yesil Bend)", 51.1585, 71.4110),
    ("Taldykol Lake Corridor", 51.1040, 71.3650),
    ("Astana Green Belt (North)", 51.2200, 71.3500),
    ("Astana Green Belt (South)", 51.0680, 71.4700),
    ("Yesil River Central Reach", 51.1480, 71.4300),
]


def _match_landmark(lat: float, lon: float, node_type: str, district: str, idx: int) -> str:
    best_name = None
    best_d = 1e9
    for name, l_lat, l_lon in ASTANA_LANDMARKS:
        d = np.hypot(lat - l_lat, (lon - l_lon) * np.cos(np.radians(lat))) * 111.0  # km
        if d < 1.2 and d < best_d:
            best_d = d
            best_name = name
    if best_name:
        return best_name
    label_type = "Water Corridor" if node_type == "blue_water" else "Green Patch"
    return f"{district} {label_type} #{idx}"


def build_gbi_graph(
    parcels_path: Path | str = "data/astana/astana_parcels.csv.gz",
    output_path: Path | str = "data/astana/astana_gbi_graph.json",
    max_edge_dist_m: float = 1800.0,
) -> Tuple[nx.Graph, Dict[str, Any]]:
    """Build Astana GBI spatial graph from satellite-derived green & blue clusters."""
    df = pd.read_csv(parcels_path)
    ny = int(df["row_idx"].max()) + 1
    nx_grid = int(df["col_idx"].max()) + 1

    # Grid masks for green (tree >= 22% or grass+tree >= 65% with low built) and blue (water >= 18%)
    green_mask = np.zeros((ny, nx_grid), dtype=bool)
    blue_mask = np.zeros((ny, nx_grid), dtype=bool)
    built_grid = np.zeros((ny, nx_grid), dtype=np.float32)

    r_idx = df["row_idx"].values
    c_idx = df["col_idx"].values
    built_grid[r_idx, c_idx] = df["built_frac"].values
    blue_mask[r_idx, c_idx] = df["water_frac"].values >= 0.18
    green_mask[r_idx, c_idx] = (~blue_mask[r_idx, c_idx]) & (
        (df["tree_frac"].values >= 0.22)
        | ((df["tree_frac"].values + df["grass_frac"].values >= 0.72) & (df["built_frac"].values <= 0.10))
    )

    nodes: List[Dict[str, Any]] = []
    node_id_counter = 1
    used_names: Dict[str, int] = {}

    for n_type, mask, min_cells in [("blue_water", blue_mask, 1), ("green_patch", green_mask, 2)]:
        lbl, n_comp = label(mask, structure=np.ones((3, 3)))
        for comp_id in range(1, n_comp + 1):
            rr, cc = np.where(lbl == comp_id)
            if len(rr) < min_cells:
                continue
            sub = df[df["row_idx"].isin(rr) & df["col_idx"].isin(cc)]
            # Filter exactly matching (row_idx, col_idx) pairs
            pair_set = set(zip(rr.tolist(), cc.tolist()))
            sub = sub[[(r, c) in pair_set for r, c in zip(sub["row_idx"], sub["col_idx"])]]
            if sub.empty:
                continue

            lat = float(sub["lat"].mean())
            lon = float(sub["lon"].mean())
            x_utm = float(sub["x_utm"].mean())
            y_utm = float(sub["y_utm"].mean())
            area_ha = round(float(len(sub) * 4.41), 2)
            district = str(sub["district"].mode().iloc[0])

            raw_name = _match_landmark(lat, lon, n_type, district, node_id_counter)
            if raw_name in used_names:
                used_names[raw_name] += 1
                name = f"{raw_name} ({used_names[raw_name]})"
            else:
                used_names[raw_name] = 1
                name = raw_name

            nodes.append(
                {
                    "node_id": f"GBI-{node_id_counter:03d}",
                    "name": name,
                    "node_type": n_type,
                    "district": district,
                    "lat": round(lat, 6),
                    "lon": round(lon, 6),
                    "x_utm": round(x_utm, 1),
                    "y_utm": round(y_utm, 1),
                    "area_ha": area_ha,
                    "mean_lst_c": round(float(sub["lst_2026"].mean()), 2),
                    "mean_ndvi": round(float(sub["ndvi_2026"].mean()), 3),
                }
            )
            node_id_counter += 1

    # Keep top 85 most ecologically significant nodes by area + urban proximity
    nodes = sorted(nodes, key=lambda n: n["area_ha"], reverse=True)[:85]

    G = nx.Graph()
    for n in nodes:
        G.add_node(n["node_id"], **n)

    # Connect ecological corridors within max_edge_dist_m weighted by intervening built-up barrier
    edges: List[Dict[str, Any]] = []
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            ni, nj = nodes[i], nodes[j]
            dist_m = float(np.hypot(ni["x_utm"] - nj["x_utm"], ni["y_utm"] - nj["y_utm"]))
            if dist_m <= max_edge_dist_m:
                # Sample built_frac barrier along midpoint
                mid_x = (ni["x_utm"] + nj["x_utm"]) / 2.0
                mid_y = (ni["y_utm"] + nj["y_utm"]) / 2.0
                near = df[
                    (np.abs(df["x_utm"] - mid_x) <= 350.0) & (np.abs(df["y_utm"] - mid_y) <= 350.0)
                ]
                barrier = float(near["built_frac"].mean()) if len(near) else 0.2
                eff_resistance = dist_m * (1.0 + 2.5 * barrier)
                weight = round(1000.0 / max(100.0, eff_resistance), 4)
                G.add_edge(
                    ni["node_id"],
                    nj["node_id"],
                    distance_m=round(dist_m, 1),
                    barrier_built_frac=round(barrier, 3),
                    resistance=round(eff_resistance, 1),
                    weight=weight,
                )
                edges.append(
                    {
                        "source": ni["node_id"],
                        "target": nj["node_id"],
                        "source_coords": [ni["lat"], ni["lon"]],
                        "target_coords": [nj["lat"], nj["lon"]],
                        "distance_m": round(dist_m, 1),
                        "resistance": round(eff_resistance, 1),
                    }
                )

    betw = nx.betweenness_centrality(G, weight="resistance", normalized=True)
    deg = nx.degree_centrality(G)

    for n in nodes:
        nid = n["node_id"]
        n["betweenness_centrality"] = round(float(betw.get(nid, 0.0)), 4)
        n["degree_centrality"] = round(float(deg.get(nid, 0.0)), 4)
        G.nodes[nid]["betweenness_centrality"] = n["betweenness_centrality"]

    # Integral Index of Connectivity (IIC) proxy normalized [0, 1]
    total_area = sum(n["area_ha"] for n in nodes) or 1.0
    comp_scores = 0.0
    for comp in nx.connected_components(G):
        comp_area = sum(G.nodes[nid]["area_ha"] for nid in comp)
        comp_scores += (comp_area / total_area) ** 2
    eci = round(float(comp_scores), 4)

    graph_summary = {
        "node_count": G.number_of_nodes(),
        "edge_count": G.number_of_edges(),
        "connected_components": nx.number_connected_components(G),
        "ecological_connectivity_index": eci,
        "top_hubs": sorted(nodes, key=lambda n: n["betweenness_centrality"], reverse=True)[:5],
        "nodes": nodes,
        "edges": edges,
    }

    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(graph_summary, f, indent=2)

    return G, graph_summary


def load_gbi_graph(graph_path: Path | str = "data/astana/astana_gbi_graph.json") -> Dict[str, Any]:
    with open(graph_path, encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    _, summary = build_gbi_graph()
    print(
        f"GBI Graph: {summary['node_count']} nodes, {summary['edge_count']} edges, "
        f"{summary['connected_components']} components, ECI={summary['ecological_connectivity_index']}"
    )
    print("Top hubs:", [(h["name"], h["betweenness_centrality"], h["area_ha"]) for h in summary["top_hubs"]])
