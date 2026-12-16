-- 个人报告池技能维度暂停控制表增量升级；在 Scheduler 与 Monitor 共用的 MySQL 业务库执行。
-- 已有表不能靠 CREATE IF NOT EXISTS 升级，执行前先核对实际表结构。
CREATE TABLE IF NOT EXISTS swe_cron_report_pool_skill_pauses (
    source_id VARCHAR(64) NOT NULL COMMENT '来源标识，用于区分报告池',
    skill_id VARCHAR(64) NOT NULL COMMENT '技能标识；* 表示该渠道下全部技能',
    paused_by VARCHAR(128) NOT NULL DEFAULT '' COMMENT '操作人标识',
    paused_at DATETIME NOT NULL COMMENT '暂停时间',
    PRIMARY KEY (source_id, skill_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='个人报告池技能维度暂停控制表';
