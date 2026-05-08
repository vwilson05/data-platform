with agg as (

    select * from {{ ref('agg_region_development') }}

),

by_region as (

    select
        region,
        sum(country_count)                  as country_count,
        sum(total_population)               as total_population,
        -- weighted average where possible; fall back to avg of subregion avgs
        avg(avg_gdp_per_capita)             as avg_gdp_per_capita,
        avg(avg_life_expectancy)            as avg_life_expectancy,
        avg(avg_mortality_rate)             as avg_mortality_rate

    from agg
    group by region

),

ranked as (

    select
        region,
        country_count,
        total_population,
        avg_gdp_per_capita,
        avg_life_expectancy,
        avg_mortality_rate,
        rank() over (
            order by avg_gdp_per_capita desc nulls last
        )                                   as gdp_rank,
        rank() over (
            order by avg_life_expectancy desc nulls last
        )                                   as life_expectancy_rank

    from by_region

)

select * from ranked
order by gdp_rank
