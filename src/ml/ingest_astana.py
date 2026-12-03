"""
Automated Ingestion & Preprocessing Pipeline for Astana Urban Heat Island Analysis.

Fetches:
  1. Multi-spectral summer Landsat 8/9 Collection 2 Level-2 COGs (Microsoft Planetary Computer STAC)
  2. 10m land cover mapping from ESA WorldCover 2021 v200
  3. Overpass meteorological measurements from Open-Meteo Historical Archive API
  4. Official Astana administrative district boundaries from OpenStreetMap Nominatim

Outputs compact, reproducible parcel-level datasets in `data/astana/` in EPSG:32642 (UTM Zone 42N)
and WGS84 (EPSG:4326) without committing heavy raw GeoTIFFs.

Author: Ivan Kuznetsov (Machine Learning & Spatial Data Science Engineer)
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
import planetary_computer
import pystac_client
import rasterio
import requests
from pyproj import Transformer
from rasterio.transform import from_bounds as transform_from_bounds
from rasterio.warp import Resampling, reproject
from scipy.ndimage import distance_transform_edt, label, uniform_filter
from shapely.geometry import Point, mapping, shape

from src.ml.indices import calculate_ndbi, calculate_ndvi, calculate_ndwi

ASTANA_BBOX = [71.30, 51.05, 71.58, 51.24]  # [min_lon, min_lat, max_lon, max_lat]
UTM_CRS = "EPSG:32642"
WGS84_CRS = "EPSG:4326"
CELL_SIZE_M = 210  # 7 x 7 Landsat 30m pixels = 4.41 ha planning parcel
LANDSAT_RES_M = 30
WORLDCOVER_RES_M = 10
SPATIAL_BLOCK_M = 5000  # 5 km x 5 km Spatial K-Fold block size

DISTRICT_QUERIES = {
    "Nura": "Nura District, Astana, Kazakhstan",
    "Yesil": "Esil District, Astana, Kazakhstan",
    "Saryarka": "Saryarka District, Astana, Kazakhstan",
    "Almaty": "Almaty District, Astana, Kazakhstan",
    "Baikonur": "Baikonur District, Astana, Kazakhstan",
}

DISTRICT_CODES = {
    "Yesil": "YES",
    "Nura": "NUR",
    "Almaty": "ALM",
    "Saryarka": "SAR",
    "Baikonur": "BAI",
    "Suburban": "SUB",
}


def compute_grid_spec(bbox: List[float] = ASTANA_BBOX) -> Dict[str, Any]:
    """Compute snapped UTM Zone 42N grid bounds aligned to 210m parcels and 30m/10m pixels."""
    to_utm = Transformer.from_crs(WGS84_CRS, UTM_CRS, always_xy=True)
    xmin, ymin = to_utm.transform(bbox[0], bbox[1])
    xmax, ymax = to_utm.transform(bbox[2], bbox[3])

    xmin = float(np.floor(xmin / CELL_SIZE_M) * CELL_SIZE_M)
    ymin = float(np.floor(ymin / CELL_SIZE_M) * CELL_SIZE_M)
    nx_cells = int(np.ceil((xmax - xmin) / CELL_SIZE_M))
    ny_cells = int(np.ceil((ymax - ymin) / CELL_SIZE_M))
    xmax = xmin + nx_cells * CELL_SIZE_M
    ymax = ymin + ny_cells * CELL_SIZE_M

    w30 = nx_cells * (CELL_SIZE_M // LANDSAT_RES_M)
    h30 = ny_cells * (CELL_SIZE_M // LANDSAT_RES_M)
    w10 = nx_cells * (CELL_SIZE_M // WORLDCOVER_RES_M)
    h10 = ny_cells * (CELL_SIZE_M // WORLDCOVER_RES_M)

    return {
        "xmin": xmin,
        "ymin": ymin,
        "xmax": xmax,
        "ymax": ymax,
        "nx_cells": nx_cells,
        "ny_cells": ny_cells,
        "w30": w30,
        "h30": h30,
        "w10": w10,
        "h10": h10,
        "transform_30": transform_from_bounds(xmin, ymin, xmax, ymax, w30, h30),
        "transform_10": transform_from_bounds(xmin, ymin, xmax, ymax, w10, h10),
    }


def fetch_open_meteo_overpass(date_str: str) -> Dict[str, float]:
    """Fetch Astana meteorological conditions at ~11:00 local time (06:00 UTC Landsat overpass)."""
    url = (
        "https://archive-api.open-meteo.com/v1/archive"
        f"?latitude=51.1694&longitude=71.4491&start_date={date_str}&end_date={date_str}"
        "&hourly=temperature_2m,relative_humidity_2m,shortwave_radiation,wind_speed_10m&timezone=UTC"
    )
    resp = requests.get(url, timeout=20)
    resp.raise_for_status()
    hourly = resp.json()["hourly"]
    idx = 6  # 06:00 UTC == 11:00 Asia/Almaty
    return {
        "air_temp_c": float(hourly["temperature_2m"][idx]),
        "rel_humidity_pct": float(hourly["relative_humidity_2m"][idx]),
        "solar_rad_wm2": float(hourly["shortwave_radiation"][idx]),
        "wind_speed_kmh": float(hourly["wind_speed_10m"][idx]),
    }


def fetch_astana_districts() -> Dict[str, Any]:
    """Fetch official Astana administrative district boundaries from OpenStreetMap Nominatim."""
    polygons = {}
    for name, query in DISTRICT_QUERIES.items():
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "json", "limit": 1, "polygon_geojson": 1},
            headers={"User-Agent": "GBI-UHI-Astana-Diploma/1.0 (241258@astanait.edu.kz)"},
            timeout=20,
        )
        resp.raise_for_status()
        results = resp.json()
        if results and "geojson" in results[0]:
            geom = shape(results[0]["geojson"]).buffer(0)
            polygons[name] = geom
        time.sleep(1.05)
    # In OSM, historical Esil boundary still encompasses the newer Nura district carved out of it.
    if "Yesil" in polygons and "Nura" in polygons:
        polygons["Yesil"] = polygons["Yesil"].difference(polygons["Nura"]).buffer(0)
    return polygons


def _read_reprojected(
    href: str,
    dst_shape: Tuple[int, int],
    dst_transform: Any,
    resampling: Resampling = Resampling.bilinear,
    dtype: Any = np.float32,
) -> np.ndarray:
    dst = np.zeros(dst_shape, dtype=dtype)
    with rasterio.open(href) as src:
        reproject(
            source=rasterio.band(src, 1),
            destination=dst,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=dst_transform,
            dst_crs=UTM_CRS,
            resampling=resampling,
        )
    return dst


def _block_mean_2d(arr: np.ndarray, fy: int, fx: int) -> np.ndarray:
    ny, nx = arr.shape[0] // fy, arr.shape[1] // fx
    return np.nanmean(arr[: ny * fy, : nx * fx].reshape(ny, fy, nx, fx), axis=(1, 3))


def build_landsat_composite(
    scene_items: List[Any],
    grid: Dict[str, Any],
    green_ref_mask_30: np.ndarray,
    meteo_records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Build a cloud-masked multi-temporal summer composite normalized against the Astana
    vegetated Green Belt reference temperature to suppress inter-date weather variance.
    """
    suhi_stack, lst_stack, ndvi_stack, ndwi_stack, ndbi_stack, alb_stack = [], [], [], [], [], []
    ref_temps: List[float] = []
    shape30 = (grid["h30"], grid["w30"])
    t30 = grid["transform_30"]

    for item in scene_items:
        date_str = str(item.datetime.date())
        qa = _read_reprojected(item.assets["qa_pixel"].href, shape30, t30, Resampling.nearest, np.uint16)
        # Mask fill(0), dilated cloud(1), cirrus(2), cloud(3), cloud shadow(4), snow(5)
        clear = (qa & ((1 << 0) | (1 << 1) | (1 << 2) | (1 << 3) | (1 << 4) | (1 << 5))) == 0

        lwir = _read_reprojected(item.assets["lwir11"].href, shape30, t30)
        blue = _read_reprojected(item.assets["blue"].href, shape30, t30)
        red = _read_reprojected(item.assets["red"].href, shape30, t30)
        nir = _read_reprojected(item.assets["nir08"].href, shape30, t30)
        swir1 = _read_reprojected(item.assets["swir16"].href, shape30, t30)
        swir2 = _read_reprojected(item.assets["swir22"].href, shape30, t30)

        valid = clear & (lwir > 0) & (blue > 0) & (red > 0) & (nir > 0) & (swir1 > 0) & (swir2 > 0)
        valid_ratio = float(valid.mean())
        if valid_ratio < 0.70:
            print(f"  [Skip] {item.id} ({date_str}): clear coverage {valid_ratio:.1%} < 70%")
            continue

        lst_c = np.where(valid, lwir * 0.00341802 + 149.0 - 273.15, np.nan)
        t_ref = float(np.nanmedian(lst_c[valid & green_ref_mask_30]))
        suhi = lst_c - t_ref
        ref_temps.append(t_ref)

        b_sr = np.clip(blue * 2.75e-05 - 0.2, 0.0, 1.0)
        r_sr = np.clip(red * 2.75e-05 - 0.2, 0.0, 1.0)
        n_sr = np.clip(nir * 2.75e-05 - 0.2, 0.0, 1.0)
        s1_sr = np.clip(swir1 * 2.75e-05 - 0.2, 0.0, 1.0)
        s2_sr = np.clip(swir2 * 2.75e-05 - 0.2, 0.0, 1.0)

        # Liang (2001) shortwave surface albedo approximation
        albedo = np.where(
            valid,
            0.356 * b_sr + 0.130 * r_sr + 0.373 * n_sr + 0.085 * s1_sr + 0.072 * s2_sr - 0.0018,
            np.nan,
        )
        ndvi = np.where(valid, calculate_ndvi(n_sr, r_sr), np.nan)
        ndwi = np.where(valid, calculate_ndwi(n_sr, s1_sr), np.nan)
        ndbi = np.where(valid, calculate_ndbi(s1_sr, n_sr), np.nan)

        suhi_stack.append(suhi)
        lst_stack.append(lst_c)
        ndvi_stack.append(ndvi)
        ndwi_stack.append(ndwi)
        ndbi_stack.append(ndbi)
        alb_stack.append(albedo)

        meteo = fetch_open_meteo_overpass(date_str)
        scene_mean_lst = float(np.nanmean(lst_c))
        meteo_records.append(
            {
                "scene_id": item.id,
                "date": date_str,
                "year": int(item.datetime.year),
                "cloud_cover_pct": float(item.properties.get("eo:cloud_cover", 0.0)),
                "valid_pixel_ratio": round(valid_ratio, 4),
                "mean_city_lst_c": round(scene_mean_lst, 2),
                "green_belt_ref_lst_c": round(t_ref, 2),
                "mean_suhi_over_green_c": round(scene_mean_lst - t_ref, 2),
                **meteo,
            }
        )
        print(
            f"  [OK] {item.id} ({date_str}): T_air={meteo['air_temp_c']:.1f}C | "
            f"GreenRef={t_ref:.2f}C | CityMean={scene_mean_lst:.2f}C"
        )

    ref_med = float(np.median(ref_temps))
    suhi_med = np.nanmedian(np.stack(suhi_stack), axis=0)
    return {
        "ref_green_lst_c": ref_med,
        "suhi": suhi_med,
        "lst_norm": ref_med + suhi_med,
        "ndvi": np.nanmedian(np.stack(ndvi_stack), axis=0),
        "ndwi": np.nanmedian(np.stack(ndwi_stack), axis=0),
        "ndbi": np.nanmedian(np.stack(ndbi_stack), axis=0),
        "albedo": np.nanmedian(np.stack(alb_stack), axis=0),
    }


def run_ingestion(output_dir: Path | str = "data/astana") -> Dict[str, Any]:
    """Execute end-to-end Astana multi-source geospatial ingestion and save compact outputs."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    print("1. Computing EPSG:32642 (UTM Zone 42N) grid for Astana...")
    grid = compute_grid_spec()

    print("2. Connecting to Planetary Computer STAC API...")
    cat = pystac_client.Client.open(
        "https://planetarycomputer.microsoft.com/api/stac/v1",
        modifier=planetary_computer.sign_inplace,
    )

    print("3. Reading ESA WorldCover 10m land cover map over Astana...")
    wc_item = next(
        cat.search(collections=["esa-worldcover"], ids=["ESA_WorldCover_10m_2021_v200_N51E069"]).items()
    )
    wc_10 = _read_reprojected(
        wc_item.assets["map"].href,
        (grid["h10"], grid["w10"]),
        grid["transform_10"],
        Resampling.nearest,
        np.uint8,
    )

    water_10 = (wc_10 == 80) | (wc_10 == 90)
    tree_10 = wc_10 == 10
    grass_10 = wc_10 == 30
    lbl, _ = label(tree_10 | grass_10)
    sizes = np.bincount(lbl.ravel())
    major_green_10 = (lbl > 0) & (sizes[lbl] >= 200)  # >= 2.0 ha contiguous green space

    tree_30 = _block_mean_2d(tree_10.astype(np.float32), 3, 3)
    built_30 = _block_mean_2d((wc_10 == 50).astype(np.float32), 3, 3)
    green_ref_30 = (tree_30 > 0.50) & (built_30 < 0.05)

    print("4. Querying summer Landsat 8/9 C2 L2 scenes (2023-2026, cloud < 10%)...")
    search = cat.search(
        collections=["landsat-c2-l2"],
        bbox=ASTANA_BBOX,
        datetime="2023-06-01/2026-08-31",
        query={
            "eo:cloud_cover": {"lt": 10},
            "landsat:wrs_path": {"eq": "155"},
            "landsat:wrs_row": {"eq": "024"},
            "platform": {"in": ["landsat-8", "landsat-9"]},
        },
    )
    summer_items = [
        it for it in sorted(list(search.items()), key=lambda x: x.datetime) if it.datetime.month in (6, 7, 8)
    ]

    meteo_records: List[Dict[str, Any]] = []
    print("   Building 2023-2025 training composite...")
    comp_train = build_landsat_composite(
        [it for it in summer_items if it.datetime.year in (2023, 2024, 2025)],
        grid,
        green_ref_30,
        meteo_records,
    )
    print("   Building 2026 temporal holdout composite...")
    comp_2026 = build_landsat_composite(
        [it for it in summer_items if it.datetime.year == 2026],
        grid,
        green_ref_30,
        meteo_records,
    )

    print("5. Aggregating 210m x 210m parcels and morphological features...")
    f_wc = CELL_SIZE_M // WORLDCOVER_RES_M  # 21
    f_ls = CELL_SIZE_M // LANDSAT_RES_M     # 7

    tree_f = _block_mean_2d((wc_10 == 10).astype(np.float32), f_wc, f_wc)
    grass_f = _block_mean_2d((wc_10 == 30).astype(np.float32), f_wc, f_wc)
    crop_f = _block_mean_2d((wc_10 == 40).astype(np.float32), f_wc, f_wc)
    built_f = _block_mean_2d((wc_10 == 50).astype(np.float32), f_wc, f_wc)
    bare_f = _block_mean_2d((wc_10 == 60).astype(np.float32), f_wc, f_wc)
    water_f = _block_mean_2d(water_10.astype(np.float32), f_wc, f_wc)

    dist_water_m = _block_mean_2d(distance_transform_edt(~water_10) * WORLDCOVER_RES_M, f_wc, f_wc)
    dist_park_m = _block_mean_2d(distance_transform_edt(~major_green_10) * WORLDCOVER_RES_M, f_wc, f_wc)

    nbr_tree_3 = uniform_filter(tree_f, size=3, mode="nearest")
    nbr_built_3 = uniform_filter(built_f, size=3, mode="nearest")
    nbr_water_3 = uniform_filter(water_f, size=3, mode="nearest")
    nbr_tree_5 = uniform_filter(tree_f, size=5, mode="nearest")
    nbr_built_5 = uniform_filter(built_f, size=5, mode="nearest")

    yy, xx = np.mgrid[0 : grid["ny_cells"], 0 : grid["nx_cells"]]
    x_utm = grid["xmin"] + (xx + 0.5) * CELL_SIZE_M
    y_utm = grid["ymax"] - (yy + 0.5) * CELL_SIZE_M
    spatial_block = ((grid["ymax"] - y_utm) // SPATIAL_BLOCK_M).astype(int) * 100 + (
        (x_utm - grid["xmin"]) // SPATIAL_BLOCK_M
    ).astype(int)

    to_wgs = Transformer.from_crs(UTM_CRS, WGS84_CRS, always_xy=True)
    lon, lat = to_wgs.transform(x_utm, y_utm)
    min_lon, min_lat = to_wgs.transform(x_utm - CELL_SIZE_M / 2, y_utm - CELL_SIZE_M / 2)
    max_lon, max_lat = to_wgs.transform(x_utm + CELL_SIZE_M / 2, y_utm + CELL_SIZE_M / 2)

    print("6. Assigning official Astana administrative districts via Nominatim polygons...")
    district_polys = fetch_astana_districts()
    flat_lon = lon.ravel()
    flat_lat = lat.ravel()
    districts = []
    for lo, la in zip(flat_lon, flat_lat):
        pt = Point(lo, la)
        assigned = "Suburban"
        for d_name, poly in district_polys.items():
            if poly.contains(pt):
                assigned = d_name
                break
        districts.append(assigned)

    df = pd.DataFrame(
        {
            "row_idx": yy.ravel(),
            "col_idx": xx.ravel(),
            "district": districts,
            "x_utm": np.round(x_utm.ravel(), 1),
            "y_utm": np.round(y_utm.ravel(), 1),
            "lon": np.round(flat_lon, 6),
            "lat": np.round(flat_lat, 6),
            "min_lon": np.round(min_lon.ravel(), 6),
            "min_lat": np.round(min_lat.ravel(), 6),
            "max_lon": np.round(max_lon.ravel(), 6),
            "max_lat": np.round(max_lat.ravel(), 6),
            "area_sq_m": float(CELL_SIZE_M * CELL_SIZE_M),
            "spatial_block": spatial_block.ravel(),
            "tree_frac": np.round(tree_f.ravel(), 4),
            "grass_frac": np.round(grass_f.ravel(), 4),
            "crop_frac": np.round(crop_f.ravel(), 4),
            "built_frac": np.round(built_f.ravel(), 4),
            "bare_frac": np.round(bare_f.ravel(), 4),
            "water_frac": np.round(water_f.ravel(), 4),
            "dist_water_m": np.round(dist_water_m.ravel(), 1),
            "dist_park_m": np.round(dist_park_m.ravel(), 1),
            "nbr_tree_3": np.round(nbr_tree_3.ravel(), 4),
            "nbr_built_3": np.round(nbr_built_3.ravel(), 4),
            "nbr_water_3": np.round(nbr_water_3.ravel(), 4),
            "nbr_tree_5": np.round(nbr_tree_5.ravel(), 4),
            "nbr_built_5": np.round(nbr_built_5.ravel(), 4),
            "ndvi_train": np.round(_block_mean_2d(comp_train["ndvi"], f_ls, f_ls).ravel(), 4),
            "ndwi_train": np.round(_block_mean_2d(comp_train["ndwi"], f_ls, f_ls).ravel(), 4),
            "ndbi_train": np.round(_block_mean_2d(comp_train["ndbi"], f_ls, f_ls).ravel(), 4),
            "albedo_train": np.round(_block_mean_2d(comp_train["albedo"], f_ls, f_ls).ravel(), 4),
            "suhi_train": np.round(_block_mean_2d(comp_train["suhi"], f_ls, f_ls).ravel(), 3),
            "lst_train": np.round(_block_mean_2d(comp_train["lst_norm"], f_ls, f_ls).ravel(), 3),
            "ndvi_2026": np.round(_block_mean_2d(comp_2026["ndvi"], f_ls, f_ls).ravel(), 4),
            "ndwi_2026": np.round(_block_mean_2d(comp_2026["ndwi"], f_ls, f_ls).ravel(), 4),
            "ndbi_2026": np.round(_block_mean_2d(comp_2026["ndbi"], f_ls, f_ls).ravel(), 4),
            "albedo_2026": np.round(_block_mean_2d(comp_2026["albedo"], f_ls, f_ls).ravel(), 4),
            "suhi_2026": np.round(_block_mean_2d(comp_2026["suhi"], f_ls, f_ls).ravel(), 3),
            "lst_2026": np.round(_block_mean_2d(comp_2026["lst_norm"], f_ls, f_ls).ravel(), 3),
        }
    ).dropna()

    df["parcel_id"] = [
        f"AST-{DISTRICT_CODES.get(d, 'URB')}-{idx:04d}" for idx, d in enumerate(df["district"], start=1)
    ]

    parcels_path = out_path / "astana_parcels.csv.gz"
    df.to_csv(parcels_path, index=False, compression="gzip")

    # Save district boundaries & aggregate microclimate stats
    district_features = []
    for d_name, poly in district_polys.items():
        sub = df[df["district"] == d_name]
        district_features.append(
            {
                "type": "Feature",
                "properties": {
                    "district": d_name,
                    "parcel_count": int(len(sub)),
                    "mean_lst_2026_c": round(float(sub["lst_2026"].mean()), 2) if len(sub) else None,
                    "p95_lst_2026_c": round(float(sub["lst_2026"].quantile(0.95)), 2) if len(sub) else None,
                    "mean_tree_pct": round(float(sub["tree_frac"].mean() * 100), 1) if len(sub) else None,
                    "mean_built_pct": round(float(sub["built_frac"].mean() * 100), 1) if len(sub) else None,
                    "mean_ndvi_2026": round(float(sub["ndvi_2026"].mean()), 3) if len(sub) else None,
                },
                "geometry": mapping(poly),
            }
        )
    with open(out_path / "astana_districts.geojson", "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": district_features}, f)

    summary = {
        "bbox_wgs84": ASTANA_BBOX,
        "utm_crs": UTM_CRS,
        "cell_size_m": CELL_SIZE_M,
        "grid_shape": [grid["ny_cells"], grid["nx_cells"]],
        "valid_parcels": int(len(df)),
        "spatial_blocks_5km": int(df["spatial_block"].nunique()),
        "ref_green_lst_train_c": round(comp_train["ref_green_lst_c"], 3),
        "ref_green_lst_2026_c": round(comp_2026["ref_green_lst_c"], 3),
        "scenes": meteo_records,
    }
    with open(out_path / "astana_meteo_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print(f"Saved {len(df)} parcels to {parcels_path} ({parcels_path.stat().st_size / 1024:.1f} KB)")
    return summary


if __name__ == "__main__":
    run_ingestion()
