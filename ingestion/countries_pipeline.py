#!/opt/homebrew/bin/python3.11
"""
Countries Pipeline — REST Countries API → Snowflake DEV.RAW
------------------------------------------------------------
Fetches all countries from restcountries.com and loads selected fields
into DEV.RAW.RAW_COUNTRIES via dlt. Nested objects (currencies, languages)
are stored as JSON strings (→ VARIANT in Snowflake).

The API limits field queries to 10, so we fetch in two batches and merge
on cca3.

Usage:
  python3.11 countries_pipeline.py
"""

import json
import dlt
import requests
from datetime import datetime, timezone
from observability import log_dlt_run


API_BASE = "https://restcountries.com/v3.1/all"
BATCH1_FIELDS = "name,cca2,cca3,region,subregion,population,area,capital,independent,unMember"
BATCH2_FIELDS = "cca3,currencies,languages"


def fetch_countries():
    """Fetch all countries in two batches, merge, and yield transformed records."""
    resp1 = requests.get(f"{API_BASE}?fields={BATCH1_FIELDS}", timeout=30)
    resp1.raise_for_status()

    resp2 = requests.get(f"{API_BASE}?fields={BATCH2_FIELDS}", timeout=30)
    resp2.raise_for_status()

    # Index batch 2 by cca3 for merge
    nested_by_code = {c["cca3"]: c for c in resp2.json()}
    now = datetime.now(timezone.utc).isoformat()

    for c in resp1.json():
        code = c.get("cca3")
        extra = nested_by_code.get(code, {})
        _curr = extra.get("currencies")
        _lang = extra.get("languages")

        yield {
            "name": (c.get("name") or {}).get("common"),
            "official_name": (c.get("name") or {}).get("official"),
            "cca2": c.get("cca2"),
            "cca3": code,
            "region": c.get("region"),
            "subregion": c.get("subregion"),
            "population": c.get("population"),
            "area": c.get("area"),
            "capital": (c.get("capital") or [None])[0],
            "independent": c.get("independent"),
            "un_member": c.get("unMember"),
            "currencies": json.dumps(_curr) if _curr is not None else None,
            "languages": json.dumps(_lang) if _lang is not None else None,
            "loaded_at": now,
        }


@dlt.resource(name="raw_countries", write_disposition="replace", primary_key="cca3")
def countries_resource():
    yield from fetch_countries()


def main():
    pipeline = dlt.pipeline(
        pipeline_name="countries",
        destination=dlt.destinations.snowflake(
            credentials={
                "database": "DEV",
                "password": dlt.secrets["destination.snowflake.credentials.password"],
                "username": dlt.secrets["destination.snowflake.credentials.username"],
                "host": dlt.secrets["destination.snowflake.credentials.host"],
                "warehouse": dlt.secrets["destination.snowflake.credentials.warehouse"],
                "role": dlt.secrets["destination.snowflake.credentials.role"],
            },
            enable_dataset_name_normalization=False,
        ),
        dataset_name="RAW",
    )

    started_at = datetime.now(timezone.utc)
    load_info = pipeline.run(countries_resource())
    print(load_info)
    print(f"\nRow counts: {pipeline.last_trace.last_normalize_info.row_counts}")
    try:
        log_dlt_run("countries", load_info, started_at)
    except Exception as e:
        print(f"[observability] WARNING: failed to log run — {e}")


if __name__ == "__main__":
    main()
