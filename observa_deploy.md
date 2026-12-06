# SWE Agent 可观测生产部署手册

适用环境为 **Kubernetes 多副本、共享 NAS、MySQL 会话目录与观测表、Elasticsearch 6.6**。下文使用 `swe` 作为应用库示例名。执行前替换为现场库名、服务地址、NAS 路径、Service Unit 和 Secret 名。ES 保留期、分片数和告警阈值按现场数据量及 SLO 确定。

**发布顺序**为 MySQL 建表或升级 → ES 平台注册模板并配置分区 → 部署采集器和 SWE 配置 → 灰度元数据 → 分别灰度会话搜索与模型快照 → 放量。

## 1. 部署拓扑

| 数据 | 写入链路 | 查询入口 |
| --- | --- | --- |
| Run、Attempt、Span 和独立事件 | SWE stdout → 外部采集器 → MySQL 四张观测目标表 | Console Agent 可观测 |
| Chat、Session 及归属 | SWE → 应用 MySQL | 会话列表、标题搜索和业务授权 |
| 模型、工具和审批原始内容 | SWE 有界异步写入 → Elasticsearch | Run 详情和节点正文视图 |

DBA 负责应用库表结构，ES 平台负责索引模板和保留策略，日志平台负责按记录类型直写目标表，SWE 负责查询与 Console 展示。观测运行路径不使用 inbox、SWE 投影器或 NAS 正文。

## 2. MySQL 建库与建表

观测数据写入 `SWE_DB_NAME` 指定的应用库。使用 TDSQL 或其他兼容库时，在隔离环境验证四表 DDL、索引和参数化写入。采集器按日志契约校验 schema version、record type 和字段映射。

首次部署先执行 **2.1** 的会话目录建表，再执行 **2.2** 的观测四表 DDL。现有会话目录切换按 **2.4** 独立验收。观测旧 inbox 不执行迁移或历史回填。

### 2.1 应用库会话目录

在四张会话目录表均不存在时执行。

```sql
USE swe;

CREATE TABLE swe_conversation_sessions (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    service_unit_key VARBINARY(256) NOT NULL,
    tenant_key VARBINARY(256) NOT NULL,
    source_key VARBINARY(256) NOT NULL,
    agent_key VARBINARY(256) NOT NULL,
    user_key VARBINARY(256) NOT NULL,
    channel_key VARBINARY(64) NOT NULL,
    external_session_key VARBINARY(1024) NOT NULL,
    nas_filename VARBINARY(255) NULL,
    draft_chat_id BIGINT UNSIGNED NULL,
    created_at DATETIME(6) NOT NULL,
    updated_at DATETIME(6) NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_conv_session_identity
        (service_unit_key, tenant_key, source_key, agent_key,
         user_key, channel_key, external_session_key),
    UNIQUE KEY uq_conv_nas_filename
        (service_unit_key, tenant_key, source_key, agent_key, nas_filename),
    KEY ix_conv_session_lookup
        (service_unit_key, tenant_key, source_key, agent_key,
         channel_key, external_session_key, user_key)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4;

CREATE TABLE swe_conversation_chats (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    service_unit_key VARBINARY(256) NOT NULL,
    session_id BIGINT UNSIGNED NOT NULL,
    external_chat_key VARBINARY(128) NOT NULL,
    external_session_key VARBINARY(1024) NOT NULL,
    registry_order BIGINT UNSIGNED NOT NULL,
    tenant_key VARBINARY(256) NOT NULL,
    source_key VARBINARY(256) NOT NULL,
    agent_key VARBINARY(256) NOT NULL,
    user_key VARBINARY(256) NOT NULL,
    channel_key VARBINARY(64) NOT NULL,
    title TEXT NOT NULL,
    metadata_text MEDIUMTEXT NOT NULL,
    extended_metadata_text MEDIUMTEXT NULL,
    resources_cleaned_at DATETIME(6) NULL,
    metadata_revision BIGINT UNSIGNED NOT NULL DEFAULT 0,
    expert_binding_revision BIGINT UNSIGNED NOT NULL DEFAULT 0,
    expert_id VARBINARY(256) NULL,
    status VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL DEFAULT 'idle',
    created_at DATETIME(6) NOT NULL,
    updated_at DATETIME(6) NOT NULL,
    deleted_at DATETIME(6) NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_conv_chat_external
        (service_unit_key, tenant_key, source_key, agent_key, external_chat_key),
    KEY ix_conv_chat_recent
        (service_unit_key, tenant_key, source_key, agent_key,
         user_key, deleted_at, updated_at, external_chat_key),
    KEY ix_conv_chat_channel_recent
        (service_unit_key, tenant_key, source_key, agent_key,
         user_key, channel_key, deleted_at, updated_at, external_chat_key),
    KEY ix_conv_chat_session (session_id, updated_at, registry_order),
    KEY ix_conv_chat_registry
        (service_unit_key, tenant_key, source_key, agent_key, registry_order),
    KEY ix_conv_chat_session_first (session_id, deleted_at, registry_order),
    KEY ix_conv_chat_obs_source
        (service_unit_key, source_key, deleted_at, updated_at, id),
    KEY ix_conv_chat_obs_session
        (service_unit_key, source_key, external_session_key, deleted_at, updated_at, id)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4;

CREATE TABLE swe_conversation_metadata_sources (
    service_unit_key VARBINARY(256) NOT NULL,
    tenant_key VARBINARY(256) NOT NULL,
    source_key VARBINARY(256) NOT NULL,
    migration_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    manifest_digest BINARY(32) NOT NULL,
    published TINYINT UNSIGNED NOT NULL DEFAULT 0,
    PRIMARY KEY (service_unit_key, tenant_key, source_key)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC;

CREATE TABLE swe_conversation_metadata_workspaces (
    service_unit_key VARBINARY(256) NOT NULL,
    tenant_key VARBINARY(256) NOT NULL,
    source_key VARBINARY(256) NOT NULL,
    agent_key VARBINARY(256) NOT NULL,
    workspace_root VARBINARY(1024) NOT NULL,
    imported_count BIGINT UNSIGNED NOT NULL DEFAULT 0,
    registry_digest BINARY(32) NOT NULL,
    PRIMARY KEY (service_unit_key, tenant_key, source_key, agent_key),
    UNIQUE KEY uq_conv_metadata_root (service_unit_key, workspace_root)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC;
```

### 2.2 应用库观测表

DBA 在 `SWE_DB_NAME` 指定的应用库执行[四表 DDL](scripts/sql/agent_observability_schema.sql)。该 DDL 创建 Runs、Attempts、Spans 和 Events 及其查询索引，不包含 inbox、触发器或生成列。SWE 查询复用现有 `SWE_DB_*` 配置。

日志采集器将完整快照按稳定实体 ID UPSERT 到 Runs、Attempts、Spans，将独立事实按 `event_id` 幂等插入 Events。字段映射和串行写入约束见[采集契约](docs/agent-observability-events.md)。

### 2.3 存量库增量

观测架构没有历史表迁移或回填。新环境只创建四张目标表。若现场曾试装旧 inbox 或投影器，它们不属于新运行路径，不能按本节增加索引、恢复投影或继续导入旧事件。会话目录本身的索引核对应按 2.1 中的 DDL 与现有会话迁移流程执行。

### 2.4 从 NAS `chats.json` 切换到 MySQL 会话目录

仅在现网使用 `legacy` 且本次计划切换时执行。迁移进程和线上副本应看到相同的 workspace 绝对路径，并使用同一个 `CMB_CAAS_SERVICEUNITID`。正式迁移期间停止旧服务、定时任务及其他会话写入口，等待在途写入结束，为应用 MySQL 和 NAS 保存同一恢复点。

在具备目标 MySQL 连接配置和 NAS 访问权限的迁移环境运行。审计目录应可写并位于业务 workspace 之外。

```bash
NAS_ROOT='/nas/swe'
AUDIT_DIR='/audit/conversation-migration'
MANIFEST="$AUDIT_DIR/workspace-scan.json"

swe conversation-storage prepare \
  --workspace-root "$NAS_ROOT" \
  --manifest "$MANIFEST" \
  --workers 4

swe conversation-storage migrate \
  --manifest "$MANIFEST" \
  --full-audit

swe conversation-storage migrate \
  --manifest "$MANIFEST" \
  --apply \
  --full-audit
```

核对清单覆盖全部待迁移 workspace，处理报告中的失败项，并确认目标来源已发布。保持停写，将受控实例切到 `SWE_CONVERSATION_STORAGE_AUTHORITY=mysql-metadata`。验收旧 Chat 列表、历史读取、续聊、新用户首轮和重启读回。确认新消息写入原 NAS 路径，再统一切换副本并恢复流量。

## 3. Elasticsearch 索引

### 3.1 安装模板

在 ES 平台注册下列共享模板。模板名默认是 `swe-content-v1`，如现场使用其他名称，按平台规则设置匹配模式并在 SWE 中配置同名模板。将 `partition_at` 配置为分区日期字段，以 UTC 自然日划分分区。平台自动创建分区并管理留存。下例采用 ES 6.6 模板注册接口，现场平台也可通过其管理界面录入相同映射。

```http
PUT /_template/swe-content-v1
{
  "index_patterns": ["swe-content-v1-*"],
  "mappings": {
    "_doc": {
      "dynamic": "strict",
      "properties": {
        "doc_kind": {"type": "keyword"},
        "service_unit_id": {"type": "keyword"},
        "source_id": {"type": "keyword"},
        "tenant_id": {"type": "keyword"},
        "agent_id": {"type": "keyword"},
        "chat_id": {"type": "keyword"},
        "user_id": {"type": "keyword"},
        "message_key": {"type": "keyword"},
        "role": {"type": "keyword"},
        "text": {
          "type": "text",
          "analyzer": "standard",
          "index_options": "offsets"
        },
        "run_id": {"type": "keyword"},
        "span_id": {"type": "keyword"},
        "direction": {"type": "keyword"},
        "model_media_manifest": {
          "type": "keyword",
          "index": false,
          "doc_values": false,
          "store": true
        },
        "payload": {
          "type": "object",
          "enabled": false
        },
        "attempt_id": {"type": "keyword"},
        "partition_at": {"type": "date"},
        "occurred_at": {"type": "date"}
      }
    }
  }
}
```

```http
GET /_template/swe-content-v1
```

SWE 通过模板名执行 `PUT /{template}/_doc/{id}`、`GET /{template}/_doc/{id}` 和 `POST /{template}/_doc/_search`。运行账号只需要这些文档操作权限。模型快照的分区日期取 Span 开始时间，会话消息取首次提交时间。修订使用同一文档 ID 和分区日期，并使用外部版本。

### 3.2 存量分区升级

已有需保留的正文时，先由平台将存量分区纳入模板名入口，或迁入该入口可读写的分区。检查仍会接收写入的分区是否包含 `partition_at` 和 `model_media_manifest` 的映射，并通过平台补齐缺失映射。切换前为需继续可搜索的旧会话正文回填 `partition_at`。优先使用首次提交时间，缺失时使用已核验的原 UTC 分区日零点。保留原文档 ID、版本和 `occurred_at`，并验证新的修订仍可更新原文档。旧快照缺少附件清单时，应用可回读快照正文。

### 3.3 留存、容量和访问

- `chat_message` 保存已提交的可见提问与助手回复，`text` 可搜索。`model_io` 按 Span 和方向保存快照，从 `_source` 读取 `payload`。模型快照包含采集字段的原值，ES 数据面仅供 SWE 和受控运维身份访问。
- 会话正文搜索按 `partition_at` 覆盖 UTC 当天及之前 29 日。需要完整覆盖时，平台保留对应日期的分区。模型快照与会话正文共用保留期，联调时验证过期分区及晚到修订按平台留存规则处理。
- ES 磁盘容量以“日均主分片数据量 × 留存天数 ×（1 + 副本数）”估算，再计入峰值和恢复余量。模型输入可在一轮中的多个逻辑调用和 Provider 尝试重复留存，使用灰度实测数据估算。由 ES 平台按实际写入量和查询压力确定分片数、副本数。
- 验证 ES 接入层能承载模型输入 **16 MiB**、输出 **4 MiB**、会话消息 **1 MiB** 的应用上限。当前异步写入器每进程预算 **64 MiB**，其中 **8 MiB** 为会话消息保留额度，单写入并发，写入超时 **2 秒**。超时、写入失败或超预算会丢弃对应文档，聊天继续执行。正文搜索在索引刷新后可见。
- 会话删除后，应用依据当前 Chat 状态隐藏相关内容。索引中的物理副本由 ES 平台按统一保留策略清理。备份和恢复也采用现场定义的保留期。

## 4. Kubernetes 服务配置

在现有 SWE Deployment 上合并下列 Pod 配置。`swe-runtime-secrets` 由现场 Secret 管理流程生成。`swe-shared-nas` 指向现有共享 NAS PVC。所有参与同一作用域的副本使用一致的工作区路径和 Service Unit。

```yaml
# 合并到现有 Deployment 的 spec.template.spec
containers:
  - name: swe
    env:
      - name: SWE_ENV
        value: "prd"
      - name: CMB_CAAS_SERVICEUNITID
        value: "your-production-service-unit"
      - name: SWE_WORKING_DIR
        value: "/nas/swe"
      - name: SWE_CONVERSATION_ARCHIVE_CURSOR_SECRET
        valueFrom:
          secretKeyRef:
            name: swe-runtime-secrets
            key: conversation-archive-cursor-secret
      - name: SWE_CONVERSATION_STORAGE_AUTHORITY
        value: "mysql-metadata"  # 首装或完成目录迁移后使用

      - name: SWE_DB_HOST
        value: "app-mysql.internal"
      - name: SWE_DB_PORT
        value: "3306"
      - name: SWE_DB_NAME
        value: "swe"
      - name: SWE_DB_USER
        value: "swe_app"
      - name: SWE_DB_ACCESS
        valueFrom:
          secretKeyRef:
            name: swe-runtime-secrets
            key: app-mysql-password

      - name: SWE_CONTENT_ELASTICSEARCH_URL
        value: "https://content-es.internal:9200"
      - name: SWE_CONTENT_ELASTICSEARCH_INDEX_TEMPLATE
        value: "swe-content-v1"
      - name: SWE_CONTENT_ELASTICSEARCH_USERNAME
        valueFrom:
          secretKeyRef:
            name: swe-runtime-secrets
            key: elasticsearch-username
      - name: SWE_CONTENT_ELASTICSEARCH_PASSWORD
        valueFrom:
          secretKeyRef:
            name: swe-runtime-secrets
            key: elasticsearch-password

      - name: SWE_AGENTOBS_ENABLED
        value: "false"
      - name: SWE_AGENTOBS_CONTENT_ENABLED
        value: "false"
      - name: SWE_CHAT_SEARCH_ENABLED
        value: "false"

    volumeMounts:
      - name: swe-shared-nas
        mountPath: /nas/swe
volumes:
  - name: swe-shared-nas
    persistentVolumeClaim:
      claimName: swe-shared-nas
```

- 观测查询复用 `SWE_DB_*` 的地址、端口、库名、凭据、TLS、超时与连接池设置。每进程的应用连接和观测连接分别计数，连接预算纳入滚动发布新增副本。
- YAML 示例使用 ES Basic Auth。若现场 ES 接入层采用其他已验证的访问方式，按现场方式设置，Basic Auth 变量只在使用该认证方式时注入。通过目标 SWE 镜像验证 ES 证书信任与连接。
- 本方案保留现有业务 Service 和存活探针。管理员健康接口用于验收观测链路。

Agent 可观测正文不从 NAS 读取。模型、工具和审批内容以单文档写入 Elasticsearch，详情 API 在读取时复核当前 Source、Run/Span/Event 关联和 ES 文档身份。

新上传的附件使用已有会话归档密钥认证上传者。多副本通过同一 Secret 注入现有 `SWE_CONVERSATION_ARCHIVE_CURSOR_SECRET`，或共享持久化的 `SWE_SECRET_DIR`。升级时沿用已部署的归档密钥。灰度时在一个 Pod 上传并由另一 Pod 读取附件预览，随后重启读取 Pod 再验证。使用旧证据恢复密钥签名的上传记录在模型快照中无法预览，附件文件仍保存在原路径。

## 5. 日志采集与 MySQL 直写

1. 收集每个 SWE 副本的应用 stdout。Supervisor 模板默认位置为容器内 `/var/log/app.out.log`。
2. 筛选 `^AGENTOBS `，移除一次前缀与行结束符，解析 schema version 2 JSON。采集器按 `record_type` 验证目标表和完整字段映射。
3. `run_snapshot`、`attempt_snapshot`、`span_snapshot` 按稳定实体 ID 对完整目标行执行参数化 UPSERT。`fact_event` 按 `event_id` 幂等插入。
4. 同一租户的日志由同一 Pod 按产生顺序串行写入。采集器不缓存版本、不合并生命周期记录。数据库提交结果未知时可重放同一快照或 `event_id`。

完整列映射、索引及失败边界见[四表 DDL](scripts/sql/agent_observability_schema.sql)和[日志采集契约](docs/agent-observability-events.md)。

## 6. 灰度、验收与告警

### 6.1 灰度顺序

| 阶段 | 变更 | 验收 |
| --- | --- | --- |
| 默认关闭 | `SWE_AGENTOBS_ENABLED=false`、`SWE_AGENTOBS_CONTENT_ENABLED=false` | 准备 MySQL 四表、ES 模板和日志采集器 |
| 元数据 | `SWE_AGENTOBS_ENABLED=true` | 健康接口 `storage_ready=true`，采集器把 Run 快照直接写入 Runs 表，Console 显示执行中 Run |
| 原始内容 | `SWE_AGENTOBS_CONTENT_ENABLED=true` | 检查模型、工具和审批正文、单文档上限与 ES 缺失状态 |
| 放量 | 按阶段增加流量 | 对比首 Token、整轮 P95/P99、RSS、采集失败、ES 写入及读取状态 |

Run 列表只使用已入库的 Run 快照，并显示当前 Source 下所有租户。Console 验收应覆盖当前浏览器、真实 Chromium 108 或对应 360 内核，以及适用的 `hideMenu=true` 场景。

### 6.2 端到端验收

1. 发起一次包含模型和工具调用的会话，检查执行中、审批等待和终态 Run 在对应状态行入库后均可见。
2. 检查 Run 详情中的 Attempts、Spans、Events 和查询时统计。审批请求与决定应分别展示发生时间和原始内容。
3. 使用当前 Source 管理员读取模型、工具和审批正文，再验证其他 Source 和伪造文档身份无法读取。
4. 在隔离 MySQL 与 ES 环境验证四表 DDL、快照 UPSERT、重复 Event 幂等、内容往返、超限、MySQL/ES 单侧不可用及 Console 节点切换行为。
5. 验证 Agent 在观测 MySQL 或 ES 不可用时仍完成业务执行。执行过程不依赖生产数据迁移或历史回填。

### 6.3 生产监控

| 监控项 | 关注信号 |
| --- | --- |
| 日志采集 | 采集位点停滞、目标表写入失败和重试量 |
| MySQL 观测表 | `storage_ready`、连接池耗尽、索引查询耗时和表增长 |
| 元数据写出 | `observer.health` 的丢弃事件增量 |
| ES 正文 | `content_*_written`、`content_*_dropped_<reason>`、请求超时和文档缺失 |
| 业务影响 | 首 Token 和整轮 P95/P99、进程 RSS |

Run、Attempt、Span 是稳定身份完整快照，Event 使用 `event_id` 去重。不存在 inbox 积压或投影器状态。

## 7. 回退

### 7.1 开关回退

- **原始正文采集异常**时关闭 `SWE_AGENTOBS_CONTENT_ENABLED`，保留授权查询能力读取 ES 中仍存在的历史文档。
- **元数据链路异常**时关闭 `SWE_AGENTOBS_ENABLED`，Agent 业务执行继续。由日志采集平台重试已保留的原始快照和 Event。
- **镜像回退**前核对旧镜像是否兼容现有四表结构。新方案不迁移旧 inbox 数据，不运行历史回填。

### 7.2 会话目录模式回退

若新模式已接收业务写入，先停止新旧写入口并记录当前 NAS 恢复点，再用当前应用库导出旧版目录。导出目标路径应尚不存在。执行前确认该 Service Unit 没有尚未发布的迁移来源。

```bash
swe conversation-storage export-metadata \
  --destination "$AUDIT_DIR/rollback-export"
```

按导出报告将各 workspace 对应的 `chats.json` 与同一恢复点的 NAS 配套。先由受控旧实例验收会话列表、历史读取和续聊写入，再恢复流量。若新模式尚未接收业务写入，可使用切换前保留的原目录和 NAS 恢复点。

---

本文的观测链路按四表直写和 ES 单文档方案编写。实际 MySQL/TDSQL DDL、ES 映射和 Kubernetes 灰度需在隔离目标环境预演。
