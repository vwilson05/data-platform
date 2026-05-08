with base as (

    select * from {{ ref('fct_country_indicators') }}
    where gdp_bucket is not null

),

total as (

    select count(*) as total_with_bucket from base

),

by_bucket as (

    select
        gdp_bucket,
        count(*)                            as country_count,
        avg(life_expectancy)                as avg_life_expectancy,
        avg(mortality_rate_under5)          as avg_mortality_rate,
        sum(population)                     as total_population

    from base
    group by gdp_bucket

),

final as (

    select
        b.gdp_bucket,
        b.country_count,
        round(
            100.0 * b.country_count / nullif(t.total_with_bucket, 0),
            2
        )                                   as pct_of_total,
        b.avg_life_expectancy,
        b.avg_mortality_rate,
        b.total_population

    from by_bucket b
    cross join total t

)

select * from final
order by
    case gdp_bucket
        when 'High Income'    then 1
        when 'Upper Middle'   then 2
        when 'Lower Middle'   then 3
        when 'Low Income'     then 4
    end
