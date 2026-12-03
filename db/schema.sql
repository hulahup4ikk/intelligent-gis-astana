-- =============================================================================
-- GBI-UHI Intelligent GIS (Astana) — PostgreSQL 16 + PostGIS Spatial Schema
-- Task: DIP-16 | Responsible: Zhetpis Baigulov
-- Coordinate Reference System: WGS84 (EPSG:4326) for GeoJSON/Web GIS serving
-- Spatial Indexing: R-Tree over GiST (Generalized Search Tree) on all geometries
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS postgis;

-- -----------------------------------------------------------------------------
-- 1. Administrative Districts (Nura, Yesil, Almaty, Saryarka, Baikonur)
--    Matches data/astana/astana_districts.geojson (Polygon & MultiPolygon)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS districts (
    id              SERIAL PRIMARY KEY,
    name            VARCHAR(64) NOT NULL UNIQUE,
    parcel_count    INTEGER NOT NULL DEFAULT 0,
    mean_lst_2026_c DOUBLE PRECISION,
    p95_lst_2026_c  DOUBLE PRECISION,
    mean_tree_pct   DOUBLE PRECISION,
    mean_built_pct  DOUBLE PRECISION,
    mean_ndvi_2026  DOUBLE PRECISION,
    geom            GEOMETRY(MultiPolygon, 4326) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_districts_geom_gist
    ON districts USING GIST (geom);

-- -----------------------------------------------------------------------------
-- 2. Urban Planning Parcels (9,553 grid cells of 210m x 210m across Astana)
--    Matches data/astana/astana_parcels.csv.gz schema & LightGBM features
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS parcels (
    id                  SERIAL PRIMARY KEY,
    parcel_id           VARCHAR(32) NOT NULL UNIQUE,
    district_id         INTEGER REFERENCES districts(id) ON DELETE SET NULL,
    district            VARCHAR(64) NOT NULL,
    row_idx             INTEGER NOT NULL,
    col_idx             INTEGER NOT NULL,
    spatial_block       INTEGER NOT NULL,
    x_utm               DOUBLE PRECISION NOT NULL,
    y_utm               DOUBLE PRECISION NOT NULL,
    lon                 DOUBLE PRECISION NOT NULL,
    lat                 DOUBLE PRECISION NOT NULL,
    min_lon             DOUBLE PRECISION NOT NULL,
    min_lat             DOUBLE PRECISION NOT NULL,
    max_lon             DOUBLE PRECISION NOT NULL,
    max_lat             DOUBLE PRECISION NOT NULL,
    area_sq_m           DOUBLE PRECISION NOT NULL DEFAULT 44100.0,

    -- ESA WorldCover 10m land-cover fractions
    tree_frac           DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    grass_frac          DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    crop_frac           DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    built_frac          DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    bare_frac           DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    water_frac          DOUBLE PRECISION NOT NULL DEFAULT 0.0,

    -- Spatial morphology & neighborhood focal buffers (3x3 and 5x5 cells)
    dist_water_m        DOUBLE PRECISION,
    dist_park_m         DOUBLE PRECISION,
    nbr_tree_3          DOUBLE PRECISION,
    nbr_built_3         DOUBLE PRECISION,
    nbr_water_3         DOUBLE PRECISION,
    nbr_tree_5          DOUBLE PRECISION,
    nbr_built_5         DOUBLE PRECISION,

    -- Multi-temporal spectral indices & SUHI/LST observations
    ndvi_train          DOUBLE PRECISION,
    ndwi_train          DOUBLE PRECISION,
    ndbi_train          DOUBLE PRECISION,
    albedo_train        DOUBLE PRECISION,
    suhi_train          DOUBLE PRECISION,
    lst_train           DOUBLE PRECISION,
    ndvi_2026           DOUBLE PRECISION,
    ndwi_2026           DOUBLE PRECISION,
    ndbi_2026           DOUBLE PRECISION,
    albedo_2026         DOUBLE PRECISION,
    suhi_2026           DOUBLE PRECISION,
    lst_2026            DOUBLE PRECISION,
    pred_lst_baseline   DOUBLE PRECISION,

    -- PostGIS geometries (WGS84 EPSG:4326)
    geom                GEOMETRY(Polygon, 4326) NOT NULL,
    centroid            GEOMETRY(Point, 4326) NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_parcels_grid_cell UNIQUE (row_idx, col_idx)
);

-- Spatial GiST indices for sub-second ST_Intersects / ST_DWithin / bbox queries
CREATE INDEX IF NOT EXISTS idx_parcels_geom_gist
    ON parcels USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_parcels_centroid_gist
    ON parcels USING GIST (centroid);

-- B-tree indices for district filtering, spatial CV blocks, and hotspot ranking
CREATE INDEX IF NOT EXISTS idx_parcels_district_id
    ON parcels (district_id);

CREATE INDEX IF NOT EXISTS idx_parcels_district_name
    ON parcels (district);

CREATE INDEX IF NOT EXISTS idx_parcels_spatial_block
    ON parcels (spatial_block);

CREATE INDEX IF NOT EXISTS idx_parcels_lst_2026_desc
    ON parcels (lst_2026 DESC);

-- -----------------------------------------------------------------------------
-- 3. Green-Blue Infrastructure (GBI) Graph Nodes & Ecological Corridors
--    Matches data/astana/astana_gbi_graph.json (NetworkX spatial graph)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gbi_nodes (
    id                      SERIAL PRIMARY KEY,
    node_id                 VARCHAR(32) NOT NULL UNIQUE,
    name                    VARCHAR(128) NOT NULL,
    node_type               VARCHAR(32) NOT NULL CHECK (node_type IN ('green_patch', 'blue_water')),
    district_id             INTEGER REFERENCES districts(id) ON DELETE SET NULL,
    district                VARCHAR(64) NOT NULL,
    lat                     DOUBLE PRECISION NOT NULL,
    lon                     DOUBLE PRECISION NOT NULL,
    x_utm                   DOUBLE PRECISION NOT NULL,
    y_utm                   DOUBLE PRECISION NOT NULL,
    area_ha                 DOUBLE PRECISION NOT NULL CHECK (area_ha >= 0.0),
    mean_lst_c              DOUBLE PRECISION,
    mean_ndvi               DOUBLE PRECISION,
    betweenness_centrality  DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    degree_centrality       DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    geom                    GEOMETRY(Point, 4326) NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gbi_nodes_geom_gist
    ON gbi_nodes USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_gbi_nodes_type
    ON gbi_nodes (node_type);

CREATE INDEX IF NOT EXISTS idx_gbi_nodes_district_id
    ON gbi_nodes (district_id);

CREATE INDEX IF NOT EXISTS idx_gbi_nodes_betweenness_desc
    ON gbi_nodes (betweenness_centrality DESC);

CREATE TABLE IF NOT EXISTS gbi_edges (
    id              SERIAL PRIMARY KEY,
    source_node_id  VARCHAR(32) NOT NULL REFERENCES gbi_nodes(node_id) ON DELETE CASCADE,
    target_node_id  VARCHAR(32) NOT NULL REFERENCES gbi_nodes(node_id) ON DELETE CASCADE,
    distance_m      DOUBLE PRECISION NOT NULL CHECK (distance_m >= 0.0),
    resistance      DOUBLE PRECISION NOT NULL CHECK (resistance >= 0.0),
    geom            GEOMETRY(LineString, 4326) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_gbi_edges_endpoints UNIQUE (source_node_id, target_node_id),
    CONSTRAINT chk_gbi_edges_no_self_loop CHECK (source_node_id <> target_node_id)
);

CREATE INDEX IF NOT EXISTS idx_gbi_edges_geom_gist
    ON gbi_edges USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_gbi_edges_source
    ON gbi_edges (source_node_id);

CREATE INDEX IF NOT EXISTS idx_gbi_edges_target
    ON gbi_edges (target_node_id);

-- -----------------------------------------------------------------------------
-- 4. Persisted What-If & NSGA-II Planning Scenarios (supports FR-08 export)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simulation_scenarios (
    id                      SERIAL PRIMARY KEY,
    scenario_type           VARCHAR(32) NOT NULL CHECK (scenario_type IN ('what_if', 'nsga2_optimize')),
    target_district         VARCHAR(64),
    budget_sq_meters        DOUBLE PRECISION,
    baseline_lst_c          DOUBLE PRECISION,
    projected_lst_c         DOUBLE PRECISION,
    delta_lst_c             DOUBLE PRECISION,
    connectivity_gain_pct   DOUBLE PRECISION,
    parameters_json         JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_json             JSONB NOT NULL DEFAULT '{}'::jsonb,
    target_geom             GEOMETRY(Geometry, 4326),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_simulation_scenarios_geom_gist
    ON simulation_scenarios USING GIST (target_geom);

-- -----------------------------------------------------------------------------
-- 5. Analytical View: Live District Microclimate Summary from PostGIS Parcels
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_district_microclimate_summary AS
SELECT
    d.id AS district_id,
    d.name AS district_name,
    COUNT(p.id) AS total_parcels,
    ROUND(AVG(p.lst_2026)::numeric, 2) AS avg_lst_2026_c,
    ROUND(AVG(p.ndvi_2026)::numeric, 3) AS avg_ndvi_2026,
    ROUND((AVG(p.tree_frac) * 100.0)::numeric, 2) AS avg_tree_pct,
    ROUND((AVG(p.built_frac) * 100.0)::numeric, 2) AS avg_built_pct
FROM districts d
LEFT JOIN parcels p ON p.district_id = d.id
GROUP BY d.id, d.name;
