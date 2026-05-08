with stg as (

    select * from {{ ref('stg_countries') }}

),

aggregated as (

    select
        region,
        subregion,
        count(*)                            as country_count,
        sum(population)                     as total_population,
        avg(area)                           as avg_area

    from stg
    group by 1, 2

)

select * from aggregated
