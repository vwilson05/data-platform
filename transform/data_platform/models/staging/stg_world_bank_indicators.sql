with source as (

    select * from {{ source('raw', 'raw_world_bank_indicators') }}

),

valid_countries as (

    -- resolve the set of valid cca3 codes from our countries staging model
    select cca3 from {{ ref('stg_countries') }}

),

cleaned as (

    select
        s.cca3,
        s.country_name,
        s.indicator_code,
        s.indicator_name,
        cast(s.value as float)              as value,
        cast(s.year as int)                 as year,
        s.loaded_at

    from source s
    -- keep only rows with a valid 3-letter alpha cca3 (no digits, exactly 3 chars)
    inner join valid_countries v
        on upper(trim(s.cca3)) = v.cca3
    where length(trim(s.cca3)) = 3
      and s.cca3 not regexp '.*[0-9].*'

)

select * from cleaned
