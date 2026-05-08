with base as (

    select
        cca3,
        name,
        region,
        gdp_per_capita,
        life_expectancy,
        mortality_rate_under5

    from {{ ref('fct_country_indicators') }}

),

-- GDP per capita extremes
gdp_top as (
    select cca3, name, region,
           gdp_per_capita           as metric_value,
           'gdp_per_capita'         as metric_name,
           'top'                    as extreme_type,
           row_number() over (order by gdp_per_capita desc nulls last) as rn
    from base
    where gdp_per_capita is not null
),

gdp_bottom as (
    select cca3, name, region,
           gdp_per_capita           as metric_value,
           'gdp_per_capita'         as metric_name,
           'bottom'                 as extreme_type,
           row_number() over (order by gdp_per_capita asc nulls last) as rn
    from base
    where gdp_per_capita is not null
),

-- Life expectancy extremes
life_top as (
    select cca3, name, region,
           life_expectancy          as metric_value,
           'life_expectancy'        as metric_name,
           'top'                    as extreme_type,
           row_number() over (order by life_expectancy desc nulls last) as rn
    from base
    where life_expectancy is not null
),

life_bottom as (
    select cca3, name, region,
           life_expectancy          as metric_value,
           'life_expectancy'        as metric_name,
           'bottom'                 as extreme_type,
           row_number() over (order by life_expectancy asc nulls last) as rn
    from base
    where life_expectancy is not null
),

-- Mortality rate extremes (top = worst, bottom = best)
mort_top as (
    select cca3, name, region,
           mortality_rate_under5    as metric_value,
           'mortality_rate_under5'  as metric_name,
           'top'                    as extreme_type,
           row_number() over (order by mortality_rate_under5 desc nulls last) as rn
    from base
    where mortality_rate_under5 is not null
),

mort_bottom as (
    select cca3, name, region,
           mortality_rate_under5    as metric_value,
           'mortality_rate_under5'  as metric_name,
           'bottom'                 as extreme_type,
           row_number() over (order by mortality_rate_under5 asc nulls last) as rn
    from base
    where mortality_rate_under5 is not null
),

combined as (

    select cca3, name, region, metric_value, metric_name, extreme_type, rn from gdp_top
    union all
    select cca3, name, region, metric_value, metric_name, extreme_type, rn from gdp_bottom
    union all
    select cca3, name, region, metric_value, metric_name, extreme_type, rn from life_top
    union all
    select cca3, name, region, metric_value, metric_name, extreme_type, rn from life_bottom
    union all
    select cca3, name, region, metric_value, metric_name, extreme_type, rn from mort_top
    union all
    select cca3, name, region, metric_value, metric_name, extreme_type, rn from mort_bottom

)

select
    metric_name,
    extreme_type,
    rn                              as rank_position,
    cca3,
    name,
    region,
    metric_value

from combined
where rn <= 10
order by metric_name, extreme_type, rn
