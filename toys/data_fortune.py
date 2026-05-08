#!/opt/homebrew/bin/python3.11
"""
Data Fortune 🥠
---------------
One surprising fact from 250 countries, every time you run it.
Add to your shell: alias fortune='python3.11 ~/data-platform/toys/data_fortune.py'

Usage:
  python3.11 data_fortune.py
"""

import random
import os
import snowflake.connector


def get_data():
    conn = snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.environ["SNOWFLAKE_USER"],
        password=os.environ["SNOWFLAKE_PASSWORD"],
        role="ACCOUNTADMIN", warehouse="COMPUTE_WH",
        database="DEV", schema="ANALYTICS",
    )
    cur = conn.cursor()
    cur.execute("""
        SELECT name, region, subregion, population, gdp_per_capita,
               life_expectancy, mortality_rate_under5, literacy_rate, capital, area
        FROM DEV.ANALYTICS.FCT_COUNTRY_INDICATORS
        WHERE population IS NOT NULL
    """)
    cols = [d[0].lower() for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    conn.close()
    return rows


def make_fortunes(countries):
    """Generate all possible fortunes, return one at random."""
    fortunes = []

    # Sort-based superlatives
    by_pop = sorted(countries, key=lambda c: c["population"] or 0, reverse=True)
    by_le = sorted([c for c in countries if c["life_expectancy"]], key=lambda c: c["life_expectancy"], reverse=True)
    by_gdp = sorted([c for c in countries if c["gdp_per_capita"]], key=lambda c: c["gdp_per_capita"], reverse=True)
    by_area = sorted([c for c in countries if c["area"]], key=lambda c: c["area"], reverse=True)
    by_density = sorted(
        [c for c in countries if c["area"] and c["area"] > 0],
        key=lambda c: c["population"] / c["area"], reverse=True
    )
    tiny = sorted([c for c in countries if c["population"] and c["population"] > 0],
                  key=lambda c: c["population"])

    # Superlative fortunes
    if by_le:
        top = by_le[0]
        bot = by_le[-1]
        gap = top["life_expectancy"] - bot["life_expectancy"]
        fortunes.append(
            f"People in {top['name']} live to {top['life_expectancy']:.0f} on average. "
            f"In {bot['name']}, it's {bot['life_expectancy']:.0f}. "
            f"That's a {gap:.0f}-year gap — roughly a whole generation."
        )

    if by_gdp:
        richest = by_gdp[0]
        poorest = by_gdp[-1]
        ratio = richest["gdp_per_capita"] / poorest["gdp_per_capita"] if poorest["gdp_per_capita"] else 0
        fortunes.append(
            f"{richest['name']}'s GDP per capita (${richest['gdp_per_capita']:,.0f}) is "
            f"{ratio:,.0f}× that of {poorest['name']} (${poorest['gdp_per_capita']:,.0f})."
        )

    if by_density:
        densest = by_density[0]
        d = densest["population"] / densest["area"]
        fortunes.append(
            f"{densest['name']} has {d:,.0f} people per km². "
            f"That's roughly one person every {1_000_000 / d:.0f} square meters."
        )

    if tiny:
        t = tiny[0]
        fortunes.append(
            f"{t['name']} has a population of {int(t['population']):,}. "
            f"A mid-size concert venue holds more people."
        )

    # Comparison fortunes — pick two random countries
    for _ in range(20):
        a, b = random.sample(countries, 2)

        if a["life_expectancy"] and b["life_expectancy"]:
            diff = abs(a["life_expectancy"] - b["life_expectancy"])
            if diff > 15:
                longer, shorter = (a, b) if a["life_expectancy"] > b["life_expectancy"] else (b, a)
                fortunes.append(
                    f"A baby born today in {longer['name']} can expect to live "
                    f"{diff:.0f} years longer than one born in {shorter['name']}."
                )

        if a["population"] and b["population"] and b["population"] > 0:
            ratio = a["population"] / b["population"]
            if ratio > 100:
                fortunes.append(
                    f"{a['name']} has {ratio:,.0f}× the population of {b['name']}. "
                    f"One is a rounding error of the other."
                )

        if a["area"] and b["area"] and a["area"] > 0 and b["area"] > 0:
            if a["area"] > b["area"] * 500:
                times = a["area"] / b["area"]
                fortunes.append(
                    f"You could fit {b['name']} inside {a['name']} roughly {int(times):,} times."
                )

    # Region-based
    regions = {}
    for c in countries:
        r = c.get("region")
        if r:
            regions.setdefault(r, []).append(c)

    for region, members in regions.items():
        with_le = [c for c in members if c["life_expectancy"]]
        if len(with_le) >= 2:
            best = max(with_le, key=lambda c: c["life_expectancy"])
            worst = min(with_le, key=lambda c: c["life_expectancy"])
            if best["life_expectancy"] - worst["life_expectancy"] > 10:
                fortunes.append(
                    f"Within {region} alone, life expectancy ranges from "
                    f"{worst['life_expectancy']:.0f} ({worst['name']}) to "
                    f"{best['life_expectancy']:.0f} ({best['name']})."
                )

    # Existential fortunes
    total_pop = sum(c["population"] for c in countries if c["population"])
    fortunes.append(
        f"This database contains {len(countries)} countries representing "
        f"{total_pop/1e9:.1f} billion people. Each one is a single row."
    )

    avg_le = sum(c["life_expectancy"] for c in countries if c["life_expectancy"]) / len(by_le) if by_le else 0
    fortunes.append(
        f"The global average life expectancy is {avg_le:.1f} years. "
        f"That's about {avg_le * 365.25:,.0f} days, give or take a sunrise."
    )

    return random.choice(fortunes)


def main():
    countries = get_data()
    fortune = make_fortunes(countries)

    print()
    print("  🥠  DATA FORTUNE")
    print("  " + "─" * 60)
    # Word-wrap at ~58 chars
    words = fortune.split()
    lines = []
    current = ""
    for w in words:
        if len(current) + len(w) + 1 > 58:
            lines.append(current)
            current = w
        else:
            current = f"{current} {w}" if current else w
    if current:
        lines.append(current)

    for line in lines:
        print(f"  {line}")
    print("  " + "─" * 60)
    print(f"  source: {len(countries)} countries · DEV.ANALYTICS")
    print()


if __name__ == "__main__":
    main()
