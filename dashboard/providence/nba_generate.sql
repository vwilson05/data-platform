-- ============================================================================
-- Cortex Next-Best-Action Recommendations for Providence TA POC
-- ============================================================================

USE DATABASE ANALYTICS;
USE SCHEMA PROVIDENCE_TA_POC;

CREATE TABLE IF NOT EXISTS T_NBA_RECOMMENDATIONS (
    ROLE_FAMILY     VARCHAR(100)  NOT NULL,
    REGION          VARCHAR(50)   NOT NULL,
    FORECAST_MONTH  DATE          NOT NULL,
    RECOMMENDATIONS VARCHAR(4000),
    GENERATED_AT    TIMESTAMP_TZ  DEFAULT CURRENT_TIMESTAMP()
);

-- Regenerate all recommendations (idempotent)
TRUNCATE TABLE T_NBA_RECOMMENDATIONS;

INSERT INTO T_NBA_RECOMMENDATIONS
    (ROLE_FAMILY, REGION, FORECAST_MONTH, RECOMMENDATIONS)
SELECT
    f.ROLE_FAMILY::VARCHAR,
    f.REGION,
    f.FORECAST_MONTH::DATE,
    SNOWFLAKE.CORTEX.COMPLETE('llama3.1-70b',
        'You are a healthcare talent acquisition advisor for Providence Health. ' ||
        'Given this forecast data, provide exactly 3 concise, actionable next-best-action recommendations. ' ||
        'Format as numbered list (1. 2. 3.), each under 50 words. Be specific to healthcare recruiting.\n\n' ||
        'Role Family: ' || f.ROLE_FAMILY::VARCHAR || '\n' ||
        'Region: ' || f.REGION || '\n' ||
        'Month: ' || TO_CHAR(f.FORECAST_MONTH, 'YYYY-MM') || '\n' ||
        'Predicted Time-to-Fill: ' || ROUND(f.PREDICTED_AVG_TTF, 1)::VARCHAR || ' days\n' ||
        'Predicted Volume: ' || ROUND(f.PREDICTED_VOLUME)::VARCHAR || ' hires\n' ||
        'Predicted Cost/Hire: $' || ROUND(f.PREDICTED_AVG_COST)::VARCHAR || '\n' ||
        'Cost Anomaly Flagged: ' || COALESCE(
            (SELECT 'YES (percentile: ' || ROUND(a.PERCENTILE, 2)::VARCHAR || ')'
             FROM T_COST_ANOMALIES a
             WHERE a.SERIES::VARCHAR = f.ROLE_FAMILY::VARCHAR
               AND a.TS = f.FORECAST_MONTH
               AND a.IS_ANOMALY = TRUE),
            'No') || '\n\nRecommendations:'
    )
FROM V_2026_FORECAST f;
