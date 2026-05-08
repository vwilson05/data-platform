with source as (

    select * from {{ source('raw', 'raw_countries') }}

),

staged as (

    select
        -- identifiers
        upper(trim(cca2))                   as cca2,
        upper(trim(cca3))                   as cca3,

        -- names
        trim(name)                          as name,
        trim(official_name)                 as official_name,

        -- geography
        region,
        subregion,
        nullif(trim(capital), '')           as capital,

        -- measures
        cast(population as integer)         as population,
        cast(area as float)                 as area,

        -- metadata
        loaded_at                           as _loaded_at,
        current_timestamp()                 as _dbt_updated_at

    from source

)

select * from staged
