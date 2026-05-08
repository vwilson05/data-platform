with base as (

    select * from {{ ref('fct_country_indicators') }}

),

summary as (

    select
        count(*)                                                        as total_countries,
        count(gdp_per_capita)                                           as countries_with_gdp_data,
        avg(gdp_per_capita)                                             as global_avg_gdp_per_capita,
        avg(life_expectancy)                                            as global_avg_life_expectancy,
        avg(mortality_rate_under5)                                      as global_avg_mortality_rate,
        avg(literacy_rate)                                              as global_avg_literacy_rate,
        sum(population)                                                 as global_total_population,

        round(
            100.0 * count(case when gdp_bucket = 'High Income' then 1 end)
            / nullif(count(gdp_per_capita), 0),
            2
        )                                                               as pct_high_income,

        round(
            100.0 * count(case when gdp_bucket = 'Low Income' then 1 end)
            / nullif(count(gdp_per_capita), 0),
            2
        )                                                               as pct_low_income

    from base

)

select * from summary
