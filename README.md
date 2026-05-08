# data-platform

End-to-end data pipeline built on **dlt** (ingestion) + **dbt** (transformation) + **Snowflake** (storage). Ingests country reference data and World Bank development indicators into a structured analytical layer ready for BI tools and ad-hoc analysis.

---

## Architecture

```
┌──────────────────────┐   ┌──────────────────────────┐
│  REST Countries API   │   │  World Bank API           │
│  restcountries.com    │   │  api.worldbank.org        │
│  250 countries        │   │  5 indicators × 261 rows  │
└────────┬─────────────┘   └──────────┬───────────────┘
         │ HTTP GET (dlt)              │ HTTP GET (dlt)
         ▼                            ▼
┌────────────────────────────────────────────────────────────┐
│  dlt ingestion layer   ~/data-platform/ingestion/          │
│  write_disposition = replace (safe to rerun)               │
└────────────────────┬───────────────────────────────────────┘
                     │ flattened, normalised rows
                     ▼
┌────────────────────────────────────────────────────────────┐
│  DEV.RAW  (raw landing zone)                               │
│  ├── RAW_COUNTRIES              250 rows                   │
│  └── RAW_WORLD_BANK_INDICATORS  1,305 rows (long format)   │
└────────────────────┬───────────────────────────────────────┘
                     │ dbt source() references
                     ▼
┌────────────────────────────────────────────────────────────┐
│  DEV.STAGING  (dbt views — clean, typed, filtered)         │
│  ├── stg_countries              250 rows (view)            │
│  └── stg_world_bank_indicators  ~1,250 rows (view)         │
│                                 (WB aggregates filtered)   │
└────────────────────┬───────────────────────────────────────┘
                     │ dbt ref() references
                     ▼
┌────────────────────────────────────────────────────────────┐
│  DEV.ANALYTICS  (dbt tables — enriched, analysis-ready)    │
│  ├── dim_countries              250 rows  (country dim)    │
│  ├── agg_regions                 25 rows  (geo rollup)     │
│  ├── fct_country_indicators     250 rows  (WB pivot+join)  │
│  └── agg_region_development      25 rows  (dev metrics)    │
└────────────────────────────────────────────────────────────┘
```

---

## Repository Layout

```
data-platform/
├── ingestion/
│   ├── countries_pipeline.py          # dlt: REST Countries API → DEV.RAW
│   ├── world_bank_pipeline.py         # dlt: World Bank API → DEV.RAW
│   └── requirements.txt
└── transform/
    └── data_platform/                 # dbt project
        ├── dbt_project.yml
        ├── macros/
        │   ├── generate_schema_name.sql   # exact schema routing (no prefix)
        │   └── show_columns.sql           # dev utility
        └── models/
            ├── staging/
            │   ├── sources.yml                      # DEV.RAW source definitions
            │   ├── schema.yml                       # staging model docs + tests
            │   ├── stg_countries.sql                # view: clean + cast raw countries
            │   └── stg_world_bank_indicators.sql    # view: clean + filter WB data
            └── marts/
                ├── schema.yml                       # mart model docs + tests
                ├── dim_countries.sql                # table: enriched country dimension
                ├── agg_regions.sql                  # table: geo rollup (pop + area)
                ├── fct_country_indicators.sql       # table: WB pivot joined to countries
                └── agg_region_development.sql       # table: regional development metrics
```

---

## Snowflake

| Property | Value |
|---|---|
| Account | `<your-snowflake-account>` |
| Database | `DEV` |
| Warehouse | `COMPUTE_WH` |
| Role | `ACCOUNTADMIN` |

### Schema map

| Schema | Object | Type | Rows | Description |
|---|---|---|---|---|
| `RAW` | `RAW_COUNTRIES` | table | 250 | Raw country data from REST Countries API, loaded by dlt |
| `RAW` | `RAW_WORLD_BANK_INDICATORS` | table | 1,305 | Long-format WB indicators (5 indicators × 261 country codes) |
| `STAGING` | `STG_COUNTRIES` | view | 250 | Cleaned, typed staging layer — base for all mart models |
| `STAGING` | `STG_WORLD_BANK_INDICATORS` | view | ~1,250 | WB data filtered to valid ISO country codes only |
| `ANALYTICS` | `DIM_COUNTRIES` | table | 250 | Country dimension with population buckets, area flags, region codes |
| `ANALYTICS` | `AGG_REGIONS` | table | 25 | Region × subregion rollup (country count, population, area) |
| `ANALYTICS` | `FCT_COUNTRY_INDICATORS` | table | 250 | WB indicators pivoted wide, joined to country geography |
| `ANALYTICS` | `AGG_REGION_DEVELOPMENT` | table | 25 | Regional averages for GDP, life expectancy, mortality, literacy |

---

## Running the Pipeline

### 1. Ingest raw data (dlt)

```bash
cd ~/data-platform/ingestion

# Countries reference data
python3.11 countries_pipeline.py

# World Bank development indicators
python3.11 world_bank_pipeline.py
```

Both use `write_disposition="replace"` — safe to rerun at any time.
Credentials in `~/.dlt/secrets.toml`.

### 2. Transform with dbt

```bash
cd ~/data-platform/transform/data_platform

# Verify Snowflake connection
dbt debug

# Build all models (in DAG order)
dbt run

# Run all tests
dbt test

# Compile only (no execution)
dbt compile

# Browse documentation locally
dbt docs generate && dbt docs serve
```

### 3. Verify results in Snowflake

```bash
# Row counts for all analytics tables
snow sql -q "
  SELECT TABLE_SCHEMA, TABLE_NAME, ROW_COUNT
  FROM DEV.INFORMATION_SCHEMA.TABLES
  WHERE TABLE_SCHEMA IN ('STAGING', 'ANALYTICS')
  ORDER BY TABLE_SCHEMA, TABLE_NAME;
"

# Regional development snapshot
snow sql -q "
  SELECT region,
         ROUND(AVG(avg_gdp_per_capita), 0) AS avg_gdp,
         ROUND(AVG(avg_life_expectancy), 1) AS avg_life_exp
  FROM DEV.ANALYTICS.AGG_REGION_DEVELOPMENT
  GROUP BY region
  ORDER BY avg_gdp DESC NULLS LAST;
"
```

### Run a single model or layer

```bash
dbt run --select stg_countries                      # one staging model
dbt run --select marts.*                            # all mart models
dbt run --select +fct_country_indicators            # fact + all upstream deps
dbt run --select tag:staging                        # by tag (if configured)
```

---

## dbt Models

### Staging layer (DEV.STAGING — views)

#### `stg_countries`
Thin cleaning layer over `RAW_COUNTRIES`. Type casts, ISO code uppercasing, whitespace trimming, null-safe capital, and dbt audit columns (`_loaded_at`, `_dbt_updated_at`).

#### `stg_world_bank_indicators`
Filters `RAW_WORLD_BANK_INDICATORS` to valid ISO country codes only by inner-joining to `stg_countries`. Removes World Bank regional aggregate codes (e.g. `WLD`, `EAP`, `SSA`). Remains in long format.

### Analytics layer (DEV.ANALYTICS — tables)

#### `dim_countries`
Enriched country dimension built on `stg_countries`. Adds:
- `population_bucket` — `'tiny'` / `'small'` / `'medium'` / `'large'`
- `is_large_country` — area > 1,000,000 km²
- `region_code` — 3-char region abbreviation

#### `agg_regions`
Region × subregion rollup from `stg_countries`. Metrics: country count, total population, average area.

#### `fct_country_indicators`
Wide-format fact table. Pivots WB long data to one column per indicator, then left-joins to `stg_countries` so all 250 countries are present. Derived columns:
- `population_density` — WB population ÷ area
- `gdp_bucket` — High Income / Upper Middle / Lower Middle / Low Income

#### `agg_region_development`
Region × subregion aggregate over `fct_country_indicators`. Metrics: avg GDP per capita, avg life expectancy, avg under-5 mortality, avg literacy rate, total population, avg population density.

---

## Known Adaptations

### dlt JSON flattening (REST Countries API)
The REST Countries API returns nested JSON for `currencies`, `languages`, `independent`, and `un_member`. The current dlt loader:
1. **Flattened `currencies` and `languages`** into hundreds of individual columns (`CURRENCIES__USD__NAME`, `LANGUAGES__ENG`, etc.) — present in `DEV.RAW` but not surfaced in dbt models
2. **Did not capture `independent` or `un_member`** — these boolean flags are absent from `DEV.RAW.RAW_COUNTRIES`

**Fix:** Update the ingestion pipeline to capture `independent`/`un_member` as top-level columns and store `currencies`/`languages` as Snowflake `VARIANT`.

### World Bank regional aggregates
The World Bank API returns rows for non-country aggregate codes (`WLD` = World, `EAP` = East Asia & Pacific, `SSA` = Sub-Saharan Africa, etc.). These are filtered out in `stg_world_bank_indicators` via inner join to `stg_countries`.

### Sparse literacy data
`SE.ADT.LITR.ZS` (adult literacy rate) is only available for ~54 of 250 countries. `avg_literacy_rate` in `agg_region_development` reflects only countries with available data.

---

## Dashboard

Interactive Streamlit app on top of `DEV.ANALYTICS` tables — KPI cards, regional summaries, scatter plots, income bucket distribution, and a country explorer.

```bash
cd ~/data-platform/dashboard
pip install -r requirements.txt
set -a && source ~/workflows/.env && set +a
streamlit run app.py
```

Opens at **http://localhost:8501**.

Requires `SNOWFLAKE_*` env vars (account, user, password, role, warehouse).

---

## Setup

```bash
# Install ingestion dependencies
pip install -r ingestion/requirements.txt

# dlt credentials
# Edit ~/.dlt/secrets.toml with Snowflake credentials

# dbt profile (already configured)
# ~/.dbt/profiles.yml — profile: snowflake, target: dev, database: DEV
```

---

## CI/CD — Automated Promotion to TEST

A GitHub Actions workflow (`.github/workflows/promote-to-test.yml`) runs automatically on every push to `main` (and on-demand via `workflow_dispatch`).

### Flow

```
push to main
     │
     ▼
┌──────────────────────────────┐
│  Job 1: dbt test (DEV)        │  dbt test --target dev
│  Validates data quality        │  all tests must pass to proceed
└──────────────┬───────────────┘
               │ on success
               ▼
┌──────────────────────────────┐
│  Job 2: dbt run + test (TEST) │  dbt run --target test
│  Rebuilds all models in TEST   │  then dbt test --target test
└──────────────────────────────┘
```

### Targets

| Target | Database | When used |
|--------|----------|-----------|
| `dev`  | `DEV`    | Local development + CI gate |
| `test` | `TEST`   | Automated promotion on merge to main |
| `prod` | `PROD`   | Manual promotion — Victor approval required |

### GitHub Actions secrets

Set in **Settings → Secrets and variables → Actions**:

| Secret | Description |
|--------|-------------|
| `SNOWFLAKE_ACCOUNT` | Snowflake account identifier |
| `SNOWFLAKE_USER` | Snowflake username |
| `SNOWFLAKE_PASSWORD` | Snowflake password |
| `SNOWFLAKE_WAREHOUSE` | Warehouse name |

---

## Promotion to PROD — Approval Required

PROD promotion is **never automatic**. It requires explicit approval from Victor and is triggered manually.

### Workflow: `.github/workflows/promote-to-prod.yml`

```
Victor approves → brain agent triggers workflow_dispatch
                        │
                        ▼
          ┌─────────────────────────────┐
          │  Guard: confirm == "promote" │  rejects accidental triggers
          └──────────────┬──────────────┘
                         │
                         ▼
          ┌─────────────────────────────┐
          │  Job 1: dbt test (TEST)      │  verify TEST is clean first
          └──────────────┬──────────────┘
                         │ on success
                         ▼
          ┌─────────────────────────────┐
          │  Job 2: dbt run (PROD)       │  builds PROD.STAGING + PROD.ANALYTICS
          │  + dbt test (PROD)           │  smoke tests PROD after build
          └─────────────────────────────┘
```

### How to promote to PROD

1. Brain agent notifies Victor via Telegram that TEST is ready
2. Victor replies **"approve"** or **"push to prod"**
3. Brain agent runs:

```bash
gh workflow run promote-to-prod.yml \
  --repo vwilson05/data-platform \
  --field confirmed=promote
```

4. Monitor progress:

```bash
gh run list --repo vwilson05/data-platform --limit 5
gh run watch <run-id> --repo vwilson05/data-platform
```

### Safety notes

- The workflow only triggers via `workflow_dispatch` — no push or schedule will ever run it automatically
- The `confirmed=promote` input field acts as a second confirmation gate; any other value aborts immediately
- Job 2 runs under the `production` GitHub Environment, providing a deployment audit trail in GitHub UI
- If `dbt test --target test` fails in Job 1, the PROD run is blocked entirely
