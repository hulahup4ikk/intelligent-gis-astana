"""
Main FastAPI application entry point for Green-Blue Infrastructure & UHI Decision Support System.

Provides real-time microclimate forecasting via trained LightGBM surrogate models,
NetworkX spatial ecological graph analytics, NSGA-II multi-objective GBI parcel
optimization, and an interactive Leaflet Web GIS dashboard.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from src.ml.forecast_engine import MicroclimateForecastEngine
from src.ml.graph_network import load_gbi_graph
from src.ml.optimize_nsga2 import GBIOptimizationEngine

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data" / "astana"
MODELS_DIR = BASE_DIR / "models"
FRONTEND_PATH = BASE_DIR / "src" / "frontend" / "index.html"

app = FastAPI(
    title="Green-Blue Infrastructure & UHI Intelligence API",
    description="Backend API for spatial analysis, microclimate forecasting, and GBI optimization in Astana",
    version="0.2.0-milestone2",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize ML, Graph, and Optimization engines once on startup
forecast_engine = MicroclimateForecastEngine(
    parcels_path=DATA_DIR / "astana_parcels.csv.gz",
    bundle_path=MODELS_DIR / "lst_lightgbm_bundle.joblib",
)
optimization_engine = GBIOptimizationEngine(
    forecast_engine=forecast_engine,
    graph_path=DATA_DIR / "astana_gbi_graph.json",
)
gbi_graph_data = load_gbi_graph(DATA_DIR / "astana_gbi_graph.json")

with open(DATA_DIR / "astana_districts.geojson", encoding="utf-8") as f:
    districts_geojson = json.load(f)

with open(MODELS_DIR / "evaluation_metrics.json", encoding="utf-8") as f:
    evaluation_metrics = json.load(f)

with open(DATA_DIR / "astana_meteo_summary.json", encoding="utf-8") as f:
    meteo_summary = json.load(f)


class HealthResponse(BaseModel):
    status: str
    version: str
    service: str
    parcels_loaded: int
    graph_nodes: int


class LayerMeta(BaseModel):
    layer_id: str
    name: str
    type: str
    description: str
    last_updated: str


class ForecastRequest(BaseModel):
    bounds: List[float] = Field(..., description="[min_lon, min_lat, max_lon, max_lat]")
    resolution_meters: int = 30
    date_range: Optional[str] = "2026-07-01_2026-08-31"
    tree_canopy_pct: float = Field(0.0, ge=0.0, le=100.0)
    water_retention_pct: float = Field(0.0, ge=0.0, le=100.0)
    permeable_paving_pct: float = Field(0.0, ge=0.0, le=100.0)


class OptimizeRequest(BaseModel):
    target_area_id: str = "ALL"
    budget_sq_meters: float = Field(50000.0, gt=0.0)
    infrastructure_type: str = Field(
        "mixed_green_blue", description="green, blue, or mixed_green_blue"
    )
    weight_cooling: float = Field(0.50, ge=0.0, le=1.0)
    weight_connectivity: float = Field(0.35, ge=0.0, le=1.0)
    weight_cost: float = Field(0.15, ge=0.0, le=1.0)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def serve_dashboard():
    if not FRONTEND_PATH.exists():
        raise HTTPException(status_code=404, detail="Frontend dashboard not found")
    return HTMLResponse(content=FRONTEND_PATH.read_text(encoding="utf-8"))


@app.get("/api/v1/health", response_model=HealthResponse, tags=["System"])
def health_check():
    return {
        "status": "healthy",
        "version": "0.2.0-milestone2",
        "service": "GBI-UHI-Backend-FastAPI",
        "parcels_loaded": int(len(forecast_engine.parcels_df)),
        "graph_nodes": int(gbi_graph_data["node_count"]),
    }


@app.get("/api/v1/layers", response_model=List[LayerMeta], tags=["GIS Layers"])
def list_available_layers():
    return [
        {
            "layer_id": "uhi_lst_astana",
            "name": "Land Surface Temperature (LST)",
            "type": "raster",
            "description": "Summer 2026 Landsat 8/9 C2 L2 thermal composite normalized by Green Belt baseline (EPSG:32642)",
            "last_updated": "2026-08-12",
        },
        {
            "layer_id": "ndvi_astana",
            "name": "Normalized Difference Vegetation Index (NDVI)",
            "type": "raster",
            "description": "Vegetation density and health calculated from Landsat 8/9 NIR and Red surface reflectance",
            "last_updated": "2026-08-12",
        },
        {
            "layer_id": "worldcover_built_astana",
            "name": "Urban Impervious & Built-up Fraction",
            "type": "raster",
            "description": "10m ESA WorldCover urban built-up density aggregated onto 210m Astana planning parcels",
            "last_updated": "2021-12-31",
        },
        {
            "layer_id": "gbi_nodes_network",
            "name": "Green-Blue Infrastructure Graph Nodes",
            "type": "vector",
            "description": "Parks, water bodies, and ecological corridors represented as a NetworkX spatial graph",
            "last_updated": "2026-08-12",
        },
        {
            "layer_id": "astana_districts",
            "name": "Astana Administrative Districts",
            "type": "vector",
            "description": "Official district polygons (Yesil, Nura, Almaty, Saryarka, Baikonur) with microclimate stats",
            "last_updated": "2026-08-12",
        },
    ]


@app.get("/api/v1/grid", tags=["GIS Layers"])
def get_thermal_grid(
    district: Optional[str] = Query(None, description="Optional district filter (Yesil, Nura, Almaty, Saryarka, Baikonur)"),
    stride: int = Query(1, ge=1, le=4, description="Downsampling stride for fast map rendering"),
):
    """Return Astana 210m parcels with LST, NDVI, and ESA WorldCover attributes for interactive mapping."""
    df = forecast_engine.parcels_df
    if district and district.lower() not in ("all", "astana"):
        df = df[df["district"].str.lower() == district.strip().lower()]
    if stride > 1:
        df = df[(df["row_idx"] % stride == 0) & (df["col_idx"] % stride == 0)]

    records = df[
        [
            "parcel_id",
            "district",
            "lat",
            "lon",
            "min_lon",
            "min_lat",
            "max_lon",
            "max_lat",
            "lst_2026",
            "pred_lst_baseline",
            "ndvi_2026",
            "ndwi_2026",
            "tree_frac",
            "built_frac",
            "water_frac",
        ]
    ].to_dict(orient="records")
    return {"count": len(records), "parcels": records}


@app.get("/api/v1/districts", tags=["GIS Layers"])
def get_astana_districts():
    """Return Astana administrative district GeoJSON boundaries and microclimate aggregates."""
    return JSONResponse(content=districts_geojson)


@app.get("/api/v1/graph", tags=["Graph Analysis"])
def get_ecological_graph():
    """Return NetworkX GBI ecological graph nodes, edges, betweenness centrality, and ECI."""
    return gbi_graph_data


@app.get("/api/v1/metrics", tags=["Model Evaluation"])
def get_evaluation_metrics():
    """Return 5-Fold Spatial Block CV, Temporal Holdout 2026, and Open-Meteo scene diagnostics."""
    return {
        "evaluation": evaluation_metrics,
        "ingestion_summary": meteo_summary,
    }


@app.post("/api/v1/forecast", tags=["Prediction"])
def generate_uhi_forecast(request: ForecastRequest):
    if len(request.bounds) != 4:
        raise HTTPException(status_code=422, detail="bounds must have 4 coordinates [min_lon, min_lat, max_lon, max_lat]")
    result = forecast_engine.simulate_what_if(
        bounds=request.bounds,
        tree_canopy_pct=request.tree_canopy_pct,
        water_retention_pct=request.water_retention_pct,
        permeable_paving_pct=request.permeable_paving_pct,
    )
    result["resolution"] = request.resolution_meters
    return result


@app.post("/api/v1/optimize", tags=["Optimization"])
def optimize_gbi_allocation(request: OptimizeRequest):
    if request.infrastructure_type not in ("green", "blue", "mixed_green_blue"):
        raise HTTPException(
            status_code=422,
            detail="infrastructure_type must be one of: green, blue, mixed_green_blue",
        )
    return optimization_engine.optimize(
        target_area_id=request.target_area_id,
        budget_sq_meters=request.budget_sq_meters,
        infrastructure_type=request.infrastructure_type,
        weight_cooling=request.weight_cooling,
        weight_connectivity=request.weight_connectivity,
        weight_cost=request.weight_cost,
    )
