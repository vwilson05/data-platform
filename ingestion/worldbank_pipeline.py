#!/opt/homebrew/bin/python3.11
"""
World Bank Indicators Pipeline → Snowflake DEV.RAW
---------------------------------------------------
Loads 5 key economic indicators for all countries into
DEV.RAW.RAW_WORLD_BANK_INDICATORS via dlt.

Usage:
  python3.11 worldbank_pipeline.py
"""

import dlt
import requests
import time
from datetime import datetime, timezone
from observability import log_dlt_run

API_BASE = "https://api.worldbank.org/v2/country/all/indicator"

INDICATORS = [
    "NY.GDP.PCAP.CD",   # GDP per capita (USD)
    "SP.POP.TOTL",      # Total population
    "SP.DYN.LE00.IN",   # Life expectancy at birth
    "SH.DYN.MORT",      # Under-5 mortality rate
    "SE.ADT.LITR.ZS",   # Adult literacy rate
]

MAX_RETRIES = 3
RETRY_DELAY = 5  # seconds


def fetch_indicator(indicator_code: str) -> list[dict]:
    """Fetch most recent value for all countries for a single indicator.

    Retries up to MAX_RETRIES on timeout or server errors. Returns empty
    list and logs a warning if all attempts fail (never crashes the pipeline).
    """
    url = f"{API_BASE}/{indicator_code}?format=json&mrv=1&per_page=300"
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.get(url, timeout=45)
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, list) or len(payload) < 2 or not payload[1]:
                return []
            return payload[1]
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            print(f"[worldbank] WARNING: {indicator_code} attempt {attempt}/{MAX_RETRIES} "
                  f"failed (timeout/connection): {e}")
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY * attempt)
        except requests.exceptions.HTTPError as e:
            print(f"[worldbank] WARNING: {indicator_code} returned HTTP {resp.status_code} "
                  f"on attempt {attempt}/{MAX_RETRIES}: {e}")
            if resp.status_code >= 500 and attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY * attempt)
            else:
                # 4xx errors won't recover with retries
                break
        except Exception as e:
            print(f"[worldbank] WARNING: {indicator_code} unexpected error: {e}")
            break

    print(f"[worldbank] SKIPPING indicator {indicator_code} — all attempts failed")
    return []


def fetch_all_indicators():
    """Yield flattened records for all indicators."""
    now = datetime.now(timezone.utc).isoformat()
    for code in INDICATORS:
        rows = fetch_indicator(code)
        if not rows:
            print(f"[worldbank] No data returned for {code}, continuing with remaining indicators")
            continue
        for r in rows:
            iso3 = r.get("countryiso3code")
            if not iso3:
                continue
            yield {
                "cca3": iso3,
                "country_name": r.get("country", {}).get("value"),
                "indicator_code": r.get("indicator", {}).get("id"),
                "indicator_name": r.get("indicator", {}).get("value"),
                "value": float(r["value"]) if r.get("value") is not None else None,
                "year": int(r["date"]) if r.get("date") else None,
                "loaded_at": now,
            }


@dlt.resource(name="raw_world_bank_indicators", write_disposition="replace")
def indicators_resource():
    yield from fetch_all_indicators()


def main():
    pipeline = dlt.pipeline(
        pipeline_name="worldbank",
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
    load_info = pipeline.run(indicators_resource())
    print(load_info)
    print(f"\nRow counts: {pipeline.last_trace.last_normalize_info.row_counts}")
    try:
        log_dlt_run("worldbank", load_info, started_at)
    except Exception as e:
        print(f"[observability] WARNING: failed to log run — {e}")


if __name__ == "__main__":
    main()
