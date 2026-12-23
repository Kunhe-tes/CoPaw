-- 个人报告池首次建表，在 Scheduler 与 Monitor 共用的 MySQL 业务库执行。
-- 建表后在 RMASSIST 渠道的个人报告池页面设置策略，再开始派发。

CREATE TABLE IF NOT EXISTS swe_cron_report_pool_enqueues (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '入队请求主键',
    request_id VARCHAR(64) DEFAULT NULL COMMENT '调用方幂等号，按客户经理和来源去重，空值允许重复入队',
    source_id VARCHAR(64) NOT NULL COMMENT '来源标识，用于区分报告池',
    trace_id VARCHAR(64) NOT NULL COMMENT '主任务链路标识',
    job_id VARCHAR(64) NOT NULL COMMENT '关联的定时任务标识',
    skill_id VARCHAR(64) NOT NULL COMMENT '报告生成技能标识',
    sap_id VARCHAR(64) NOT NULL COMMENT '客户经理工号，对应基础设施租户标识',
    bbk VARCHAR(64) NOT NULL COMMENT '分行号',
    job_level TINYINT NOT NULL DEFAULT 0 COMMENT '入队时的任务优先级快照，数值越大越优先',
    custs JSON NOT NULL COMMENT '原始入队客户列表，包含客户标识和可选的脱敏姓名',
    accepted_count INT NOT NULL DEFAULT 0 COMMENT '成功展开为报告任务的客户数',
    duplicated_count INT NOT NULL DEFAULT 0 COMMENT '同一请求内重复的客户数',
    skipped_count INT NOT NULL DEFAULT 0 COMMENT '入队时跳过的客户数',
    enqueue_time DATETIME NOT NULL COMMENT '服务端记录的入队时间',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '入队记录创建时间',
    UNIQUE KEY uk_report_pool_enqueue_request (sap_id, source_id, request_id),
    KEY idx_report_pool_enqueue_time (sap_id, source_id, enqueue_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='个人报告池入队请求表';

CREATE TABLE IF NOT EXISTS swe_cron_report_pool_tasks (
    id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '报告执行记录主键，每次尝试独立记录',
    enqueue_id BIGINT NOT NULL COMMENT '所属入队请求主键',
    source_id VARCHAR(64) NOT NULL COMMENT '来源标识，用于区分报告池',
    trace_id VARCHAR(64) NOT NULL COMMENT '主任务链路标识',
    job_id VARCHAR(64) NOT NULL COMMENT '关联的定时任务标识',
    skill_id VARCHAR(64) NOT NULL COMMENT '报告生成技能标识',
    sap_id VARCHAR(64) NOT NULL COMMENT '客户经理工号，对应基础设施租户标识',
    bbk VARCHAR(64) NOT NULL COMMENT '分行号',
    custuid VARCHAR(64) NOT NULL COMMENT '生成报告的客户标识',
    cust_name VARCHAR(255) DEFAULT NULL COMMENT '调用方提供的脱敏客户姓名',
    factory_trace_id VARCHAR(64) NOT NULL COMMENT '工场调用链标识，派发报告时写入 x-b3-traceid 请求头',
    job_level TINYINT NOT NULL DEFAULT 0 COMMENT '继承自原请求的任务优先级，用于派发排序',
    enqueue_time DATETIME NOT NULL COMMENT '原始入队时间，重试沿用此值排序',
    status VARCHAR(16) NOT NULL DEFAULT 'queued' COMMENT '执行状态，queued排队中、dispatching派发中、running执行中、success成功、failed失败、skipped已跳过',
    retry_kind VARCHAR(16) NOT NULL DEFAULT 'auto' COMMENT '尝试类型，auto为首次执行或自动重试，manual为人工重试',
    attempt INT NOT NULL DEFAULT 1 COMMENT '当前尝试序号，从1开始递增',
    task_id VARCHAR(128) DEFAULT NULL COMMENT '外部报告服务返回的子任务标识',
    dispatch_token CHAR(32) DEFAULT NULL COMMENT '本次领取令牌，用于防止过期派发回写状态',
    template_id VARCHAR(128) DEFAULT NULL COMMENT '外部报告模板标识',
    template_result_id VARCHAR(128) DEFAULT NULL COMMENT '外部报告模板结果标识',
    result_id VARCHAR(128) DEFAULT NULL COMMENT '当前客户的报告结果标识',
    index_synced TINYINT(1) NOT NULL DEFAULT 0 COMMENT '报告结果索引是否已写入，0未写入，1已写入',
    worker_feedback_used TINYINT(1) NOT NULL DEFAULT 0 COMMENT '终态结果是否已用于容量调节，0未使用，1已使用',
    not_before_at DATETIME DEFAULT NULL COMMENT '允许派发的最早时间，空值表示无额外等待',
    started_at DATETIME DEFAULT NULL COMMENT 'Scheduler 领取并开始派发的时间',
    finished_at DATETIME DEFAULT NULL COMMENT '记录进入终态的时间',
    error_type VARCHAR(128) DEFAULT NULL COMMENT '错误类型，派发过程也用于记录是否已开始外部调用',
    error_reason VARCHAR(2048) DEFAULT NULL COMMENT '失败原因或外部受理结果未知说明',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '本次尝试记录创建时间',
    updated_at DATETIME DEFAULT NULL COMMENT '本次尝试最后更新时间',
    UNIQUE KEY uk_report_pool_attempt (enqueue_id, custuid, attempt),
    KEY idx_report_pool_dispatch (sap_id, source_id, status, job_level, enqueue_time),
    KEY idx_report_pool_feedback_source (source_id, status, worker_feedback_used, finished_at),
    KEY idx_report_pool_source_skill_time (source_id, skill_id, enqueue_time),
    KEY idx_report_pool_source_queue (source_id, status, job_level DESC, enqueue_time, id, skill_id),
    KEY idx_report_pool_feedback_scope (status, worker_feedback_used, finished_at, source_id),
    KEY idx_report_pool_running_task (status, trace_id, task_id),
    KEY idx_report_pool_trace (sap_id, source_id, trace_id, job_id, custuid, skill_id, id),
    KEY idx_report_pool_index (sap_id, index_synced, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='个人报告池执行尝试表';

CREATE TABLE IF NOT EXISTS swe_cron_report_pool_skill_pauses (
    source_id VARCHAR(64) NOT NULL COMMENT '来源标识，用于区分报告池',
    skill_id VARCHAR(64) NOT NULL COMMENT '技能标识；* 表示该渠道下全部技能',
    paused_by VARCHAR(128) NOT NULL DEFAULT '' COMMENT '操作人标识',
    paused_at DATETIME NOT NULL COMMENT '暂停时间',
    PRIMARY KEY (source_id, skill_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='个人报告池技能维度暂停控制表';

-- 仅登记 RMASSIST 的页面配置入口。默认策略和时段在页面中填写。
INSERT IGNORE INTO swe_cron_dispatch_model_worker_policy
    (source_id, provider_id, model_id, default_strategy_id, strategy_schedule, enabled)
VALUES ('RMASSIST', 'report_pool', 'default', '', JSON_ARRAY(), 1);
