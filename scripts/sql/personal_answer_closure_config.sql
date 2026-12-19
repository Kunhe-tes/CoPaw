CREATE TABLE IF NOT EXISTS swe_personal_answer_closure_config (
    -- 256 Unicode code points need at most 1024 bytes in UTF-8.
    source_id VARBINARY(1024) NOT NULL,
    tenant_id VARBINARY(1024) NOT NULL,
    user_id VARBINARY(1024) NOT NULL,
    preference VARCHAR(8) NOT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,
    -- The three identity columns use a 3072-byte exact composite key.
    PRIMARY KEY (source_id, tenant_id, user_id)
);
