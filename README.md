# Development of an Intelligent Geographic Information System for Graph-Based Analysis, Forecasting, and Optimization of Green-Blue Infrastructure to Mitigate the Urban Heat Island Effect in Astana

[![Status: Milestone 2](https://img.shields.io/badge/Status-Milestone%202%20(Active%20MVP)-emerald)]()
[![Python: 3.11+](https://img.shields.io/badge/Python-3.11+-blue)]()
[![Tests: 16 Passed](https://img.shields.io/badge/Pytest-16%20Passed-brightgreen)]()
[![License: Academic](https://img.shields.io/badge/License-Academic%20Diploma-green)]()

## 1. Project Title and Brief Description
**Development of an Intelligent Geographic Information System for Graph-Based Analysis, Forecasting, and Optimization of Green-Blue Infrastructure to Mitigate the Urban Heat Island Effect in Astana.**

This project is a software-analytical decision support system (DSS) combining Earth Observation (EO) remote sensing, spatial data science, machine learning, and spatial graph optimization. It identifies localized microclimatic thermal discomfort zones (Urban Heat Island — UHI) across the city of Astana and algorithmically generates science-backed planning scenarios for allocating urban green spaces and water retention corridors (Green-Blue Infrastructure — GBI).

---

## 2. Problem Statement, Target Users, and Expected Outcomes

### Problem Statement
The city of Astana faces severe summer Urban Heat Island (UHI) phenomena driven by rapid urban expansion, high ratios of impervious surface materials (asphalt, concrete), dense multi-story residential blocks, and fragmented existing vegetation. Current municipal urban planning and landscape interventions are implemented without continuous multi-spectral satellite thermal monitoring or predictive mathematical modeling of the thermodynamic cooling capacity of green-blue infrastructure.

### Target Users
1. **Astana Urban Planning & Land Management Authorities**: Municipal specialists responsible for master plan zoning, green space quotas, and district renovation.
2. **Department of Ecology and Environment of Astana**: Environmental auditors monitoring microclimatic risks, surface temperature anomalies, and urban vegetation health.
3. **Urban Planners, Landscape Architects, and Research Centers**: Practitioners modeling localized microclimatic scenarios and evaluating ecological corridor connectivity.

### Expected Outcomes
- An automated ingestion and preprocessing pipeline for multi-spectral satellite imagery (Landsat 8/9 C2 L2, ESA WorldCover 10m, Sentinel-2) with calculation of key remote sensing indices (LST, NDVI, NDWI, NDBI, Albedo).
- A machine learning regression surrogate model forecasting Land Surface Temperature (LST) with accuracy $R^2 \ge 0.75$ and $\text{RMSE} \le 1.8^\circ\text{C}$.
- A spatial graph model assessing the ecological and physical connectivity of the city's green-blue infrastructure.
- A multi-objective optimization engine (NSGA-II) algorithmically prioritizing optimal spatial locations for new green spaces and water bodies under land and budgetary constraints.
- An interactive cloud-ready web dashboard (Leaflet / React, FastAPI) for spatial thermal visualization and dynamic "what-if" planning simulations.

---

## 3. Team Members, Responsibilities, and Supervisor

| Role | Name | Contact | Primary Areas of Responsibility |
|---|---|---|---|
| **Machine Learning & Spatial Data Science Engineer** | **Ivan Kuznetsov** | `241258@astanait.edu.kz` | Satellite remote sensing pipeline (Landsat/WorldCover/Sentinel), LST/NDVI/NDWI spectral indices, ML predictive modeling & spatial cross-validation, GBI optimization algorithms, Git & YouTrack lead |
| **Backend, GIS & Text Analytics Engineer** | **Zhetpis Baigulov** | `242181@astanait.edu.kz` | PostgreSQL/PostGIS spatial database architecture, graph ecological connectivity module, server-side REST API (FastAPI), web dashboard interface, stakeholder survey & UX scenarios |
| **Academic Supervisor** | **Arstan Kutzhanovich Makatov** | Senior Lecturer, School of Software Engineering, Astana IT University | General academic supervision, validation of scientific methodology and architectural decisions, stage milestone reviews |

---

## 4. Project Scope and Current Development Status

- **Current Stage**: **Milestone 2 — Functional ML, Graph & Web GIS MVP (December 2026)**.
- **Milestone Checklist**:
  - [x] **Pre-Defense 1 (24 Oct 2026)**: Proposal, stakeholder survey ($N=30$), 4 expert interviews, literature review (14 sources), systems benchmark, technology comparison, MoSCoW SRS, C4/UML diagrams, and verification plan.
  - [x] **Multi-source Astana Data Ingestion (`src/ml/ingest_astana.py`)**: 11 cloud-free Landsat 8/9 C2 L2 summer scenes (2023–2026), ESA WorldCover 10m, Open-Meteo overpass weather, and OSM Nominatim boundaries for all 5 Astana districts aggregated onto 9,553 parcels ($210\text{ m} \times 210\text{ m}$, `EPSG:32642`).
  - [x] **ML Training & Spatial 5-Fold CV (`src/ml/train_and_evaluate.py`)**: LightGBM surrogate achieves $R^2 = 0.7667$, $\text{RMSE} = 1.405^\circ\text{C}$, $\text{MAE} = 0.996^\circ\text{C}$ across 20 spatial 5 km blocks (outperforming Historical Mean and OLS baselines).
  - [x] **Real-Time What-If Engine (`src/ml/forecast_engine.py`)**: Sub-second (`< 100 ms`) LST response simulation to tree canopy, water retention, and permeable paving edits.
  - [x] **Ecological Graph & NSGA-II Optimizer (`src/ml/graph_network.py`, `src/ml/optimize_nsga2.py`)**: NetworkX GBI network (85 nodes, 89 corridors, `ECI = 0.1841`) and vectorized NSGA-II finding Pareto-optimal parcels under area budgets in `~150–400 ms`.
  - [x] **Live FastAPI + Metro Climate Web GIS Dashboard (`src/backend/main.py`, `src/frontend/index.html`)**: Interactive Leaflet thermal/NDVI/built-up layers, district focus, What-If simulator, NSGA-II optimizer, and `.geojson` export (`16/16` tests passing).
  - [ ] **Upcoming (Dec 2026 – Apr 2027)**: PostgreSQL/PostGIS `GiST` persistence, Docker + GitHub Actions CI, Sentinel-2 10m + SHAP integration, React/TypeScript migration, PDF scenario export, and final thesis compilation.

---

## 5. Selected Technologies

- **Remote Sensing & Spatial Data Pipeline**: Python 3.11+, Planetary Computer STAC API, Rasterio, PyProj, Shapely, SciPy, NumPy, Pandas.
- **Machine Learning & Optimization**: LightGBM, Scikit-Learn, Joblib, Custom Vectorized NSGA-II (Deb et al., 2002).
- **Graph Network Analysis**: NetworkX.
- **Backend & Spatial Database**: FastAPI, Uvicorn, Pydantic; target database: PostgreSQL 16 + PostGIS.
- **Frontend & GIS Visualization**: Interactive Web GIS Dashboard (`src/frontend/index.html` with Leaflet 1.9.4 in Metro Climate floating-card layout; planned migration to React + TypeScript).
- **Infrastructure & Quality Assurance**: Pytest, HTTPX, YouTrack, Git/GitHub PR workflow.

---

## 6. Project Documentation & Management Links

All documentation artifacts are maintained in the [`docs/`](docs/) directory:

1. [01. Project Proposal](docs/01_project_proposal.md)
2. [02. Evidence of Relevance & User Survey](docs/02_evidence_relevance.md)
3. [03. Literature Review](docs/03_literature_review.md)
4. [04. Existing Systems Comparison](docs/04_existing_systems.md)
5. [05. Technology Comparison](docs/05_technology_comparison.md)
6. [06. Requirements Specification (SRS)](docs/06_requirements.md)
7. [07. Architecture and Diagrams](docs/07_architecture.md)
8. [08. UX Scenarios and Prototype](docs/08_prototype/README.md)
9. [09. Verification and Evaluation Plan](docs/09_verification_plan.md)
10. [10. Project Management, Risks, and Git Protocol](docs/10_risks_and_management.md)
11. [11. Supervisor Feedback](docs/11_supervisor_feedback.md)
12. [12. Milestone 2 Progress Report (December 2026)](docs/12_milestone2_progress_report.md)

- **YouTrack Project**: [DIP: GBI-UHI Astana](https://gbi-uhi-astana.youtrack.cloud/projects/DIP) *(Tasks DIP-01 ... DIP-20)*
- **Wireframes & Live UI Screenshot**: See [docs/08_prototype/](docs/08_prototype/) and [live_dashboard_nsga2.png](docs/08_prototype/live_dashboard_nsga2.png)
- **Diagram Sources & Previews**: See [diagrams/README.md](diagrams/README.md)

---

## 7. Setup, Execution, and Testing Instructions

### Prerequisites
- Python 3.11+
- Git

### Dependency Installation
```bash
# Clone the repository
git clone https://github.com/hulahup4ikk/intelligent-gis-astana.git
cd intelligent-gis-astana

# Create and activate a virtual environment
python -m venv venv
# Windows:
venv\Scripts\activate
# Linux/macOS:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### Running the Live Web GIS Dashboard & API
```bash
uvicorn src.backend.main:app --reload --port 8000
```
- **Interactive Metro Climate Web GIS Dashboard**: `http://127.0.0.1:8000`
- **Interactive Swagger UI API Docs**: `http://127.0.0.1:8000/docs`

### Rebuilding Data & Retraining ML Pipeline (Optional)
```bash
# Re-ingest Landsat 8/9 + ESA WorldCover + Open-Meteo + OSM districts
python -m src.ml.ingest_astana

# Re-run 5-Fold Spatial CV, Temporal Holdout 2026, and retrain LightGBM bundle
python -m src.ml.train_and_evaluate

# Rebuild NetworkX GBI ecological graph
python -m src.ml.graph_network
```

### Running the Automated Test Suite
```bash
pytest tests/ -v
# or using standard library unit tests:
python -m unittest discover tests/ -v
```
