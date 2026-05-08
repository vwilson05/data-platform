with base as (

    select * from {{ ref('fct_country_indicators') }}

),

total_countries as (

    select count(*) as total from base

),

coverage as (

    select
        'gdp_per_capita'            as indicator_name,
        count(gdp_per_capita)       as countries_with_data,
        avg(gdp_per_capita)         as global_avg
    from base

    union all

    select
        'life_expectancy',
        count(life_expectancy),
        avg(life_expectancy)
    from base

    union all

    select
        'mortality_rate_under5',
        count(mortality_rate_under5),
        avg(mortality_rate_under5)
    from base

    union all

    select
        'literacy_rate',
        count(literacy_rate),
        avg(literacy_rate)
    from base

    union all

    select
        'population_density',
        count(population_density),
        avg(population_density)
    from base

),

final as (

    select
        c.indicator_name,
        c.countries_with_data,
        round(
            100.0 * c.countries_with_data / nullif(t.total, 0),
            1
        )                           as pct_coverage,
        c.global_avg

    from coverage c
    cross join total_countries t

)

select * from final
order by pct_coverage desc
