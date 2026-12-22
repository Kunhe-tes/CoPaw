-- Preserve existing keys. PersonalConfigStore reads legacy runtime tenant keys
-- and clears both key formats when restoring the source default.
ALTER TABLE swe_personal_answer_closure_config
    MODIFY COLUMN source_id VARBINARY(1024) NOT NULL,
    MODIFY COLUMN tenant_id VARBINARY(1024) NOT NULL,
    MODIFY COLUMN user_id VARBINARY(1024) NOT NULL;
