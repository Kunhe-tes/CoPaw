CREATE TABLE IF NOT EXISTS swe_personal_answer_closure_config (
    source_id VARCHAR(128) NOT NULL,
    tenant_id VARCHAR(256) NOT NULL,
    user_id VARCHAR(256) NOT NULL,
    preference VARCHAR(8) NOT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (source_id, tenant_id, user_id)
);
