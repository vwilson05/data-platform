with fct as (

    select * from {{ ref('fct_country_indicators') }}

),

aggregated as (

    select
        region,
        subregion,
        count(*)                            as country_count,
        avg(gdp_per_capita)                 as avg_gdp_per_capita,
        avg(life_expectancy)                as avg_life_expectancy,
        avg(mortality_rate_under5)          as avg_mortality_rate,
        avg(literacy_rate)                  as avg_literacy_rate,
        sum(population)                     as total_population,
        avg(population_density)             as avg_population_density

    from fct
    group by 1, 2

)

select * from aggregated
