#!/opt/homebrew/bin/python3.11
"""
Data Haiku Generator
--------------------
Pulls real country data from Snowflake and composes haikus.
Because numbers deserve poetry too.

A haiku is 5-7-5 syllables. We cheat a little — these are
"data haikus" that follow the spirit more than the letter.

Usage:
  python3.11 data_haiku.py
"""

import random
import os
import snowflake.connector


def get_countries():
    conn = snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.environ["SNOWFLAKE_USER"],
        password=os.environ["SNOWFLAKE_PASSWORD"],
        role="ACCOUNTADMIN",
        warehouse="COMPUTE_WH",
        database="DEV",
        schema="ANALYTICS",
    )
    cur = conn.cursor()
    cur.execute("""
        SELECT name, region, population, gdp_per_capita,
               life_expectancy, capital, gdp_bucket
        FROM DEV.ANALYTICS.FCT_COUNTRY_INDICATORS
        WHERE population IS NOT NULL AND life_expectancy IS NOT NULL
    """)
    cols = [d[0].lower() for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    conn.close()
    return rows


# ---------------------------------------------------------------------------
# Haiku templates — each is a 3-line format string
# ---------------------------------------------------------------------------

TEMPLATES = [
    # Contrast poems
    lambda a, b: [
        f"{a['name']}, {a['population']//1_000_000}M souls",
        f"{b['name']} breathes {b['life_expectancy']:.0f} quiet years",
        f"borders mean nothing",
    ],
    # Capital poems
    lambda a, _: [
        f"morning in {a['capital']}",
        f"{int(a['population'])//1_000_000 or 'a few'} million dreams unfold",
        f"the data won't say",
    ],
    # GDP poems
    lambda a, b: [
        f"${a['gdp_per_capita']:,.0f} per life" if a['gdp_per_capita'] else "no price on a life",
        f"{a['region'].lower()} winds carry less",
        f"than {b['name']} forgets",
    ],
    # Life expectancy poems
    lambda a, _: [
        f"{a['life_expectancy']:.0f} years given",
        f"to someone born in {a['name']}",
        f"each one unrepeatable",
    ],
    # Region poems
    lambda a, b: [
        f"in {a['region'].lower()}, {a['name']}",
        f"in {b['region'].lower()}, {b['name']}",
        f"same sky, different math",
    ],
    # Small country poems
    lambda a, _: [
        f"{a['name']}, so small",
        f"the map almost forgets you",
        f"but {int(a['population']):,} don't",
    ],
    # Bucket poems
    lambda a, b: [
        f"one is {a['gdp_bucket'].lower()}",
        f"one is {b['gdp_bucket'].lower()} — who decides?",
        f"rows in a table",
    ],
    # Existential data poem
    lambda a, _: [
        f"loaded at midnight",
        f"{a['name']} became a row",
        f"in someone's warehouse",
    ],
]


def generate_haiku(countries):
    """Pick two random countries and a random template."""
    a, b = random.sample(countries, 2)
    template = random.choice(TEMPLATES)
    try:
        lines = template(a, b)
        return lines, a, b
    except (KeyError, TypeError, ZeroDivisionError):
        # Some countries have missing data — just retry
        return generate_haiku(countries)


def main():
    countries = get_countries()

    print("=" * 50)
    print("  🗺️  DATA HAIKU — poetry from the warehouse  🗺️")
    print("=" * 50)
    print()

    for i in range(5):
        lines, a, b = generate_haiku(countries)
        for line in lines:
            print(f"    {line}")
        print(f"      — {a['name']} × {b['name']}")
        print()

    print("=" * 50)
    print(f"  source: DEV.ANALYTICS.FCT_COUNTRY_INDICATORS")
    print(f"  countries: {len(countries)} | haikus: infinite")
    print("=" * 50)


if __name__ == "__main__":
    main()
