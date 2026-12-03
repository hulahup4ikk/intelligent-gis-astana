import time
from fastapi.testclient import TestClient
from src.backend.main import app

client = TestClient(app)


def test_dashboard_html_served():
    response = client.get("/")
    assert response.status_code == 200
    assert "GBI-UHI ASTANA" in response.text


def test_health_endpoint():
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert "GBI-UHI" in data["service"]
    assert data["parcels_loaded"] > 9000
    assert data["graph_nodes"] > 50


def test_layers_endpoint():
    response = client.get("/api/v1/layers")
    assert response.status_code == 200
    layers = response.json()
    assert len(layers) >= 4
    layer_ids = [l["layer_id"] for l in layers]
    assert "uhi_lst_astana" in layer_ids
    assert "ndvi_astana" in layer_ids


def test_grid_and_districts_endpoints():
    res_dist = client.get("/api/v1/districts")
    assert res_dist.status_code == 200
    gj = res_dist.json()
    assert len(gj["features"]) == 5

    res_grid = client.get("/api/v1/grid", params={"district": "Yesil", "stride": 2})
    assert res_grid.status_code == 200
    grid = res_grid.json()
    assert grid["count"] > 100


def test_graph_endpoint():
    response = client.get("/api/v1/graph")
    assert response.status_code == 200
    data = response.json()
    assert data["node_count"] >= 50
    assert data["edge_count"] >= 20
    assert 0.0 < data["ecological_connectivity_index"] <= 1.0


def test_forecast_endpoint_and_whatif_cooling():
    base_payload = {
        "bounds": [71.40, 51.10, 71.45, 51.14],
        "resolution_meters": 30,
    }
    t0 = time.perf_counter()
    base_resp = client.post("/api/v1/forecast", json=base_payload)
    elapsed = time.perf_counter() - t0
    assert base_resp.status_code == 200
    assert elapsed < 3.0
    base_data = base_resp.json()
    assert base_data["status"] == "simulated"
    assert "mean_projected_lst_celsius" in base_data

    sim_payload = {
        "bounds": [71.40, 51.10, 71.45, 51.14],
        "resolution_meters": 30,
        "tree_canopy_pct": 60.0,
        "water_retention_pct": 20.0,
        "permeable_paving_pct": 20.0,
    }
    sim_resp = client.post("/api/v1/forecast", json=sim_payload)
    assert sim_resp.status_code == 200
    sim_data = sim_resp.json()
    assert sim_data["delta_lst_celsius"] < 0.0
    assert sim_data["mean_projected_lst_celsius"] < base_data["mean_projected_lst_celsius"]


def test_optimize_endpoint_and_budget_constraint():
    payload = {
        "target_area_id": "Yesil",
        "budget_sq_meters": 50000.0,
        "infrastructure_type": "mixed_green_blue",
    }
    t0 = time.perf_counter()
    response = client.post("/api/v1/optimize", json=payload)
    elapsed = time.perf_counter() - t0
    assert response.status_code == 200
    assert elapsed < 3.0
    data = response.json()
    assert data["status"] == "optimized"
    assert 0.0 < data["allocated_sq_meters"] <= 50000.0
    assert data["estimated_lst_reduction_celsius"] > 0.0
    assert len(data["suggested_parcels"]) >= 1
    assert data["pareto_frontier_size"] >= 1
