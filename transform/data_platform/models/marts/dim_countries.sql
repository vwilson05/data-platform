with stg as (

    select * from {{ ref('stg_countries') }}

),

enriched as (

    select
        -- base fields from staging
        cca2,
        cca3,
        name,
        official_name,
        region,
        subregion,
        capital,
        population,
        area,
        _loaded_at,
        _dbt_updated_at,

        -- derived dimensions
        case
            when population < 1000000       then 'tiny'
            when population < 10000000      then 'small'
            when population < 100000000     then 'medium'
            else                                 'large'
        end                                 as population_bucket,

        case
            when area > 1000000             then true
            else                                 false
        end                                 as is_large_country,

        upper(left(region, 3))              as region_code

    from stg

)

select * from enriched
