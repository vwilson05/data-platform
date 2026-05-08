with countries as (

    select * from {{ ref('stg_countries') }}

),

wb as (

    select * from {{ ref('stg_world_bank_indicators') }}

),

-- pivot World Bank indicators wide: one row per country
wb_pivoted as (

    select
        cca3,
        max(case when indicator_code = 'NY.GDP.PCAP.CD' then value end) as gdp_per_capita,
        max(case when indicator_code = 'SP.POP.TOTL'    then value end) as population,
        max(case when indicator_code = 'SP.DYN.LE00.IN' then value end) as life_expectancy,
        max(case when indicator_code = 'SH.DYN.MORT'    then value end) as mortality_rate_under5,
        max(case when indicator_code = 'SE.ADT.LITR.ZS' then value end) as literacy_rate

    from wb
    group by cca3

),

joined as (

    select
        -- geography from stg_countries
        c.cca3,
        c.cca2,
        c.name,
        c.region,
        c.subregion,
        c.capital,
        c.area,

        -- World Bank indicators (null where no WB data for the country)
        w.gdp_per_capita,
        w.population,
        w.life_expectancy,
        w.mortality_rate_under5,
        w.literacy_rate,                    -- low coverage (~54 countries)

        -- derived metrics
        round(
            w.population / nullif(c.area, 0),
            2
        )                                   as population_density,

        case
            when w.gdp_per_capita >= 40000  then 'High Income'
            when w.gdp_per_capita >= 10000  then 'Upper Middle'
            when w.gdp_per_capita >= 2000   then 'Lower Middle'
            when w.gdp_per_capita is not null then 'Low Income'
            else null
        end                                 as gdp_bucket

    from countries c
    left join wb_pivoted w
        on c.cca3 = w.cca3

)

select * from joined
