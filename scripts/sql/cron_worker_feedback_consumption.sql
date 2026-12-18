-- 已有库在升级 Scheduler 前手工核对；字段已存在时跳过。
ALTER TABLE swe_cron_execution_runs
    ADD COLUMN worker_feedback_used TINYINT NOT NULL DEFAULT 0 COMMENT '是否已计入 Worker 容量决策';
