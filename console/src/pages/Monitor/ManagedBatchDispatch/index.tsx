import { useCallback, useMemo, useState } from "react";
import {
  Alert,
  Button,
  DatePicker,
  Dropdown,
  Empty,
  Input,
  Modal,
  Pagination,
  Popconfirm,
  Progress,
  Segmented,
  Select,
  Space,
  Spin,
  Tag,
  message,
  type MenuProps,
} from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { Check, ChevronRight, RefreshCw } from "lucide-react";
import {
  managedBatchBoard,
  type ManagedBatch,
  type ManagedRetryResult,
} from "../../../api/modules/managedBatchBoard";
import {
  batchRunMessage,
  schedulerCronApi,
} from "../../../api/modules/schedulerCron";
import { useIframeStore } from "../../../stores/iframeStore";
import { DEFAULT_SOURCE_ID } from "../../../constants/identity";
import { getUserId } from "../../../utils/identity";
import { loadWorkerHistory } from "../CronBatchDispatch/workerHistory";
import styles from "../CronBatchDispatch/index.module.less";
import actionStyles from "./batchActions.module.less";
import workerStyles from "./workers.module.less";
import { batchPriority, batchStatusTag, timeText } from "./format";
import { followLevelOptions } from "@/constants/batchFollow";
import BatchWorkerRatioEditor from "@/components/BatchWorkerRatioEditor";
import { useBoardResource } from "./useBoardResource";
import BatchDetail from "./BatchDetail";
import SharedWorkers from "./SharedWorkers";
import WorkerOccupants from "./WorkerOccupants";
import FailureSummary from "./FailureSummary";

const followFilterOptions = [
  { value: "", label: "全部关注等级" },
  { value: "followed", label: "已关注" },
  { value: "unfollowed", label: "未关注" },
  { value: "1", label: "关注 L1" },
  { value: "2", label: "关注 L2" },
  { value: "3", label: "关注 L3" },
  { value: "4", label: "关注 L4" },
  { value: "5", label: "关注 L5" },
];

function editableWorkerRatio(item: ManagedBatch) {
  return item.batch_worker_ratio_editable ? item.batch_worker_ratio : undefined;
}

function canReschedule(item: ManagedBatch) {
  return (
    item.origin !== "temp_queue" &&
    Boolean(item.job_id && item.tenant_id && item.agent_id)
  );
}

function canOpenBatchMenu(item: ManagedBatch, temporary: boolean) {
  return (
    !temporary &&
    (typeof item.batch_follow_level === "number" ||
      typeof editableWorkerRatio(item) === "number" ||
      canReschedule(item) ||
      canPreempt(item))
  );
}

function canPreempt(item: ManagedBatch) {
  return (
    item.origin !== "temp_queue" && ["running", "pending"].includes(item.status)
  );
}

function batchMenuItems(item: ManagedBatch): MenuProps["items"] {
  const items: NonNullable<MenuProps["items"]> = [];
  if (typeof item.batch_follow_level === "number") {
    items.push({
      key: "priority",
      label: "设置优先级",
      popupClassName: actionStyles.priority,
      children: followLevelOptions.map(({ value, label }) => ({
        key: String(value),
        label,
        className:
          value === item.batch_follow_level ? actionStyles.current : undefined,
        extra:
          value === item.batch_follow_level ? (
            <Check size={16} role="img" aria-label="当前等级" />
          ) : null,
      })),
    });
  }
  const ratio = editableWorkerRatio(item);
  if (typeof ratio === "number") {
    items.push({
      key: "worker-ratio",
      label: "设置占用 Worker 比例",
      extra: <span className={actionStyles.ratio}>{ratio}%</span>,
    });
  }
  if (canReschedule(item)) {
    items.push({ key: "reschedule", label: "重新调度" });
  }
  if (canPreempt(item)) {
    items.push({
      key: "preempt-workers",
      label: "抢占所有资源",
      danger: true,
      disabled: Boolean(item.worker_preempted || item.batch_paused),
    });
  }
  return items;
}

/** 关注筛选转成看板接口的等级区间；空值表示不筛选。 */
function followRange(value: string) {
  if (value === "followed") return { follow_min: 1 };
  if (value === "unfollowed") return { follow_max: 0 };
  if (value) {
    const level = Number(value);
    return { follow_min: level, follow_max: level };
  }
  return {};
}

function buildRange(key: string): [Dayjs, Dayjs] {
  const now = dayjs();
  if (key === "today") return [now.startOf("day"), now.endOf("day")];
  return [
    key === "last24h"
      ? now.subtract(24, "hour")
      : now.subtract(6, "day").startOf("day"),
    now,
  ];
}
function Board({ source, actor }: { source: string; actor: string }) {
  const [tab, setTab] = useState<"cron" | "temp_queue">("cron");
  const temporary = tab === "temp_queue";
  const [controlSaving, setControlSaving] = useState(false);
  const [ratioEditor, setRatioEditor] = useState<{
    batchId: string;
    ratio: number;
  } | null>(null);
  const [ratioSaving, setRatioSaving] = useState(false);
  const [rescheduleTarget, setRescheduleTarget] = useState<ManagedBatch | null>(
    null,
  );
  const [rescheduling, setRescheduling] = useState(false);
  const [preemptTarget, setPreemptTarget] = useState<ManagedBatch | null>(null);
  const [preempting, setPreempting] = useState(false);
  const [menuBatch, setMenuBatch] = useState<string | null>(null);
  const [shortcut, setShortcut] = useState("today");
  const [range, setRange] = useState<[Dayjs, Dayjs]>(() => buildRange("today"));
  const [status, setStatus] = useState("");
  const [memberPresence, setMemberPresence] = useState("");
  const [followFilter, setFollowFilter] = useState("");
  const [dependencyFilter, setDependencyFilter] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [retryResult, setRetryResult] = useState<ManagedRetryResult | null>(
    null,
  );
  const reload = useCallback(() => setRefresh((value) => value + 1), []);
  const preemptWorkers = async () => {
    if (!preemptTarget || preempting) return;
    setPreempting(true);
    try {
      await managedBatchBoard.preemptWorkers(source, preemptTarget.batch_id);
      message.success("抢占已开启，本批次将优先领取空闲 Worker");
      setPreemptTarget(null);
      reload();
    } catch (error) {
      if (
        error instanceof Error &&
        error.message === "cron_batch_preemption_unavailable"
      ) {
        message.error("当前批次已暂停或没有未结束的 Worker 任务");
        setPreemptTarget(null);
        reload();
      } else {
        message.error("开启抢占失败，请重试");
      }
    } finally {
      setPreempting(false);
    }
  };
  const reschedule = async () => {
    if (!rescheduleTarget || rescheduling) return;
    setRescheduling(true);
    try {
      const result = await schedulerCronApi.runBatch(
        {
          actor_id: actor,
          source_id: source,
          tenant_id: rescheduleTarget.tenant_id,
          agent_id: rescheduleTarget.agent_id,
        },
        rescheduleTarget.job_id,
      );
      message.success(
        `整批运行已受理，已登记 ${result.enqueued_intents} 条执行`,
      );
      reload();
    } catch (error) {
      message.error(batchRunMessage(error));
    } finally {
      setRescheduleTarget(null);
      setRescheduling(false);
    }
  };
  // 右键菜单设置关注等级：成功后刷新列表，失败保留原状态。
  const setFollowLevel = useCallback(
    async (batchId: string, level: number) => {
      try {
        await managedBatchBoard.follow(source, batchId, level);
        reload();
      } catch {
        message.error("关注等级更新失败，请重试");
      }
    },
    [source, reload],
  );
  const onQueued = useCallback((result: ManagedRetryResult) => {
    setRetryResult(result);
    setRefresh((value) => value + 1);
  }, []);
  const start = range[0].toISOString();
  const end = range[1].toISOString();
  const batchFilters = useMemo(
    () => ({
      start_time: start,
      end_time: end,
      status,
      has_members: memberPresence ? memberPresence === "true" : undefined,
      query,
      ...followRange(followFilter),
      dependency_status: dependencyFilter || undefined,
    }),
    [start, end, status, memberPresence, query, followFilter, dependencyFilter],
  );
  const loadBatches = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      const queryBatches = temporary
        ? managedBatchBoard.tempBatches
        : managedBatchBoard.batches;
      return queryBatches(
        source,
        {
          ...batchFilters,
          page,
          page_size: 4,
        },
        signal,
      );
    },
    [source, batchFilters, page, refresh, temporary],
  );
  const batches = useBoardResource(loadBatches);
  const loadControl = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      return temporary
        ? managedBatchBoard.tempControl(source, signal)
        : Promise.resolve(null);
    },
    [source, refresh, temporary],
  );
  const tempControl = useBoardResource(loadControl);
  const changeTempQueue = async (action: "pause" | "clear") => {
    if (controlSaving || !tempControl.value) return;
    setControlSaving(true);
    try {
      if (action === "clear") {
        await managedBatchBoard.clearTempQueue(source);
        message.success("清空已受理");
      } else {
        await managedBatchBoard.pauseTempQueue(
          source,
          !tempControl.value.paused,
        );
      }
      reload();
    } catch {
      message.error("临时队列操作失败，请重试");
    } finally {
      setControlSaving(false);
    }
  };
  const loadWorkers = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      return loadWorkerHistory(
        (cursor) =>
          managedBatchBoard.workers(
            source,
            { start_time: start, end_time: end, capacity_cursor: cursor },
            signal,
          ),
        () => !signal.aborted,
      );
    },
    [source, start, end, refresh],
  );
  const workers = useBoardResource(loadWorkers);
  const items = batches.value?.items || [];
  const batch = items.find((item) => item.batch_id === selected) || items[0];
  const stats = batches.value?.stats;
  const metrics = [
    ["批次总数", stats?.total_batches],
    ["任务总数", stats?.total_members],
    ["运行中批次", stats?.running_batches],
    [
      "任务完成率",
      stats?.total_members
        ? `${((stats.done_members / stats.total_members) * 100).toFixed(1)}%`
        : "-",
    ],
    ["失败任务", stats?.failed_members],
    ["全部子任务", stats?.total_subtasks],
    [
      "有效 Worker",
      workers.value?.current_capacity.reduce(
        (sum, item) => sum + item.effective_workers,
        0,
      ),
    ],
  ];
  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1>批调度看板（新）</h1>
        </div>
        <Space>
          <Tag color="blue" className={styles.sourceTag}>
            当前渠道 {source}
          </Tag>
          <Button icon={<RefreshCw size={16} />} onClick={reload}>
            刷新
          </Button>
        </Space>
      </header>
      <Space wrap>
        <Segmented
          aria-label="批次来源"
          value={tab}
          options={[
            { value: "cron", label: "正常批次" },
            { value: "temp_queue", label: "临时任务" },
          ]}
          onChange={(value) => {
            setTab(value === "temp_queue" ? value : "cron");
            setSelected("");
            setMenuBatch(null);
            setStatus("");
            setPage(1);
          }}
        />
        {temporary && (
          <>
            {tempControl.error && (
              <Alert type="error" message={tempControl.error} />
            )}
            <Button
              disabled={!tempControl.value || controlSaving}
              onClick={() => void changeTempQueue("pause")}
            >
              {tempControl.value?.paused ? "恢复临时队列" : "暂停临时队列"}
            </Button>
            <Popconfirm
              title="清空之前受理的未开始临时任务？"
              okText="确认清空"
              cancelText="返回"
              onConfirm={() => changeTempQueue("clear")}
            >
              <Button danger disabled={!tempControl.value || controlSaving}>
                清空未开始任务
              </Button>
            </Popconfirm>
          </>
        )}
      </Space>
      <section className={styles.toolbar}>
        <Segmented
          value={shortcut}
          options={[
            { value: "today", label: "今天" },
            { value: "last24h", label: "近24h" },
            { value: "last7", label: "近7天" },
          ]}
          onChange={(value) => {
            setShortcut(String(value));
            setRange(buildRange(String(value)));
            setPage(1);
          }}
        />
        <DatePicker.RangePicker
          showTime
          allowClear={false}
          value={range}
          className={styles.rangePicker}
          onChange={(value) => {
            if (value?.[0] && value[1]) {
              setRange([value[0], value[1]]);
              setShortcut("custom");
              setPage(1);
            }
          }}
        />
        <Select
          aria-label="新版批次状态"
          value={status}
          className={styles.statusSelect}
          options={[
            { value: "", label: "全部状态" },
            { value: "received", label: "已接收" },
            { value: "pending", label: "等待处理" },
            { value: "running", label: "运行中" },
            { value: "completed", label: "已完成" },
            { value: "failed", label: "失败" },
            ...(temporary ? [{ value: "cancelled", label: "已取消" }] : []),
          ]}
          onChange={(value) => {
            setStatus(value);
            setPage(1);
          }}
        />
        <Select
          aria-label="可执行成员"
          value={memberPresence}
          className={styles.statusSelect}
          options={[
            { value: "", label: "全部成员" },
            { value: "true", label: "有可执行成员" },
            { value: "false", label: "无可执行成员" },
          ]}
          onChange={(value) => {
            setMemberPresence(value);
            setPage(1);
          }}
        />
        <Select
          aria-label="关注等级筛选"
          value={followFilter}
          className={styles.statusSelect}
          options={followFilterOptions}
          onChange={(value) => {
            setFollowFilter(value);
            setPage(1);
          }}
        />
        <Select
          aria-label="依赖状态筛选"
          value={dependencyFilter}
          className={styles.statusSelect}
          options={[
            { value: "", label: "全部依赖状态" },
            { value: "waiting", label: "等待依赖" },
            { value: "ready", label: "依赖已就绪" },
            { value: "exhausted", label: "等待超时" },
            { value: "none", label: "无依赖" },
          ]}
          onChange={(value) => {
            setDependencyFilter(value);
            setPage(1);
          }}
        />
      </section>
      <section
        className={`${styles.summaryStrip} ${workerStyles.subtaskSummary}`}
        aria-label="新版批调度概览"
      >
        {metrics.map(([title, value]) => (
          <div className={styles.summaryMetric} key={title}>
            <span>{title}</span>
            {title === "失败任务" ? (
              <FailureSummary
                source={source}
                filters={batchFilters}
                refresh={refresh}
                value={stats?.failed_members}
              />
            ) : (
              <strong>{value ?? "-"}</strong>
            )}
          </div>
        ))}
      </section>
      {batches.error && <Alert type="error" showIcon message={batches.error} />}
      {retryResult && (
        <Alert
          type="success"
          showIcon
          closable
          onClose={() => setRetryResult(null)}
          message={`人工重试已受理 ${retryResult.queued} 个，跳过 ${
            retryResult.skipped
          } 个${retryResult.reused ? "（复用原请求）" : ""}`}
          description={
            <details>
              <summary>逐项受理结果</summary>
              <ul>
                {retryResult.results.map((item) => (
                  <li key={item.member_id}>
                    {item.member_id}：
                    {item.status === "queued"
                      ? item.transport_only
                        ? "运输重投"
                        : "新增业务尝试"
                      : item.reason}
                    {item.execution_id && (
                      <div style={{ overflowWrap: "anywhere" }}>
                        执行 ID：{item.execution_id}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </details>
          }
        />
      )}
      <section className={`${styles.workspace} ${styles.workspaceWithTimes}`}>
        <article className={`${styles.batchPane} ${styles.batchPaneWithTimes}`}>
          <div className={styles.paneHeader}>
            <div>
              <h2>所有批次</h2>
            </div>
            <strong>共 {batches.value?.total ?? "-"} 个全局结果</strong>
          </div>
          <Input
            allowClear
            aria-label="全局筛选新版批次"
            placeholder="全局筛选批次、任务、租户、Agent 或模型"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setPage(1);
            }}
          />
          <div className={styles.batchListHeader}>
            <span>任务 / 批次</span>
            <span>批次时间</span>
            <span>状态 / 进度</span>
          </div>
          <Spin
            spinning={batches.loading}
            wrapperClassName={styles.batchListSpin}
          >
            <div className={styles.batchList}>
              {items.map((item) => (
                <Dropdown
                  key={item.batch_id}
                  trigger={["contextMenu"]}
                  autoFocus
                  destroyOnHidden
                  overlayClassName={actionStyles.menu}
                  open={
                    canOpenBatchMenu(item, temporary) &&
                    menuBatch === item.batch_id
                  }
                  onOpenChange={(open) =>
                    setMenuBatch((current) =>
                      open
                        ? item.batch_id
                        : current === item.batch_id
                        ? null
                        : current,
                    )
                  }
                  disabled={!canOpenBatchMenu(item, temporary)}
                  menu={{
                    "aria-label": item.job_name || "未命名任务",
                    items: batchMenuItems(item),
                    expandIcon: <ChevronRight size={14} aria-hidden="true" />,
                    triggerSubMenuAction: "hover",
                    selectable: true,
                    selectedKeys: [String(item.batch_follow_level ?? 0)],
                    onKeyDown: (event) => {
                      if (
                        event.key === "Escape" &&
                        event.target instanceof Node &&
                        !event.currentTarget.contains(event.target)
                      ) {
                        // The submenu handles Escape before the outer Dropdown.
                        event.stopPropagation();
                      }
                    },
                    onClick: ({ key }: { key: string }) => {
                      setMenuBatch(null);
                      if (key === "reschedule") {
                        setRescheduleTarget(item);
                      } else if (key === "preempt-workers") {
                        setPreemptTarget(item);
                      } else if (
                        key === "worker-ratio" &&
                        typeof item.batch_worker_ratio === "number"
                      ) {
                        setRatioEditor({
                          batchId: item.batch_id,
                          ratio: item.batch_worker_ratio,
                        });
                      } else {
                        void setFollowLevel(item.batch_id, Number(key));
                      }
                    },
                  }}
                >
                  <button
                    type="button"
                    aria-haspopup={
                      canOpenBatchMenu(item, temporary) ? "menu" : undefined
                    }
                    aria-expanded={
                      canOpenBatchMenu(item, temporary)
                        ? menuBatch === item.batch_id
                        : undefined
                    }
                    onClick={() => setSelected(item.batch_id)}
                    onKeyDown={(event) => {
                      if (
                        canOpenBatchMenu(item, temporary) &&
                        (event.key === "ContextMenu" ||
                          (event.shiftKey && event.key === "F10"))
                      ) {
                        event.preventDefault();
                        setMenuBatch(item.batch_id);
                      }
                    }}
                    className={`${styles.batchRow} ${
                      batch?.batch_id === item.batch_id
                        ? styles.batchRowSelected
                        : ""
                    }`}
                  >
                    <span className={styles.batchIdentity}>
                      <strong>{item.job_name || "未命名任务"}</strong>
                      {batchPriority(
                        item.batch_follow_level,
                        item.batch_worker_ratio,
                      )}
                      <small>{item.job_id}</small>
                      <small title="父任务本次执行的冻结模型；各成员模型见成员列表">
                        {item.provider_id || "-"} / {item.model_id || "-"}
                      </small>
                      <small
                        className={styles.batchPlannedTime}
                        title={`计划 ${timeText(item.logical_fire_at)}`}
                      >
                        计划 {timeText(item.logical_fire_at)}
                      </small>
                    </span>
                    <span className={styles.batchTiming}>
                      <em title={`回调 ${timeText(item.created_at)}`}>
                        回调 {timeText(item.created_at)}
                      </em>
                      <em title={`开始运行 ${timeText(item.started_at)}`}>
                        开始 {timeText(item.started_at)}
                      </em>
                      <em
                        title={`首次完成 ${timeText(item.first_finished_at)}`}
                      >
                        首次完成 {timeText(item.first_finished_at)}
                      </em>
                      <em>
                        结束{" "}
                        {timeText(
                          ["completed", "failed"].includes(item.status)
                            ? item.finished_at
                            : undefined,
                        )}
                      </em>
                    </span>
                    <span className={styles.batchProgress}>
                      {batchStatusTag(item)}
                      {item.dependency_status === "waiting" &&
                        item.dependency_next_check_at && (
                          <small
                            className={styles.batchDependencyTime}
                            title={`下次检查 ${timeText(item.dependency_next_check_at)}`}
                          >
                            下次{" "}
                            {dayjs(item.dependency_next_check_at).format(
                              "HH:mm:ss",
                            )}
                          </small>
                        )}
                      {item.dependency_status === "ready" &&
                        item.dependency_ready_at && (
                          <small
                            className={styles.batchDependencyTime}
                            title={`依赖就绪 ${timeText(item.dependency_ready_at)}`}
                          >
                            就绪{" "}
                            {dayjs(item.dependency_ready_at).format("HH:mm:ss")}
                          </small>
                        )}
                      {item.batch_paused && (
                        <Tag color="warning">本批已暂停</Tag>
                      )}
                      {item.worker_preempted && canPreempt(item) && (
                        <Tag color="error">抢占已开启</Tag>
                      )}
                      {item.dispatch_paused &&
                        item.done_count < item.member_count && (
                          <Tag color="warning">批调度入口已暂停</Tag>
                        )}
                      {(item.skipped_count ?? 0) > 0 && (
                        <strong>跳过／取消 {item.skipped_count} 个</strong>
                      )}
                      {item.status === "failed" ? (
                        <strong className={styles.batchOutcome}>
                          <span>成功 {item.success_count ?? "-"} 个</span>
                          <span>失败 {item.failed_count} 个</span>
                        </strong>
                      ) : item.completion_rate === null ? (
                        <small>无可执行成员</small>
                      ) : (
                        <>
                          <strong>
                            {item.done_count}/{item.member_count}
                          </strong>
                          <Progress
                            percent={Math.round(item.completion_rate * 100)}
                            size="small"
                            showInfo={false}
                            status={item.failed_count ? "exception" : "normal"}
                          />
                        </>
                      )}
                      {(item.subtask_total ?? 0) > 0 && (
                        <small className={workerStyles.batchSubtasks}>
                          <span>全部子任务 {item.subtask_total}</span>
                          {(item.subtask_success ?? 0) > 0 && (
                            <span>成功子任务 {item.subtask_success}</span>
                          )}
                          {(item.subtask_failed ?? 0) > 0 && (
                            <span>失败子任务 {item.subtask_failed}</span>
                          )}
                        </small>
                      )}
                    </span>
                  </button>
                </Dropdown>
              ))}
              {!batches.loading && !items.length && (
                <Empty
                  description={
                    temporary ? "当前范围内暂无临时任务" : "当前范围内暂无批次"
                  }
                />
              )}
            </div>
          </Spin>
          <nav className={styles.batchPagination} aria-label="新版批次分页">
            <Pagination
              current={page}
              pageSize={4}
              total={batches.value?.total || 0}
              showSizeChanger={false}
              size="small"
              onChange={setPage}
            />
          </nav>
        </article>
        <article className={styles.detailPane}>
          {batch ? (
            <BatchDetail
              key={batch.batch_id}
              source={source}
              actor={actor}
              batch={batch}
              refresh={refresh}
              onQueued={onQueued}
              onPauseChanged={reload}
            />
          ) : (
            <div className={styles.detailEmpty}>
              <Empty description="请选择一个批次" />
            </div>
          )}
        </article>
      </section>
      {preemptTarget && (
        <Modal
          open
          title={`抢占「${
            preemptTarget.job_name || preemptTarget.job_id
          }」的模型池资源？`}
          okText="确认抢占"
          cancelText="取消"
          okButtonProps={{ danger: true }}
          cancelButtonProps={{ disabled: preempting }}
          confirmLoading={preempting}
          closable={!preempting}
          maskClosable={!preempting}
          keyboard={!preempting}
          onOk={() => void preemptWorkers()}
          onCancel={() => setPreemptTarget(null)}
        >
          本批次优先领取相关模型池后续空出的 Worker，已领取的任务继续执行。
        </Modal>
      )}
      {rescheduleTarget && (
        <Modal
          open
          title={`重新调度「${
            rescheduleTarget.job_name || rescheduleTarget.job_id
          }」整批？`}
          okText="重新调度"
          cancelText="取消"
          confirmLoading={rescheduling}
          cancelButtonProps={{ disabled: rescheduling }}
          closable={!rescheduling}
          maskClosable={!rescheduling}
          keyboard={!rescheduling}
          onOk={() => void reschedule()}
          onCancel={() => setRescheduleTarget(null)}
        >
          符合条件的父任务和分发子任务将按批调度规则入队。
        </Modal>
      )}
      {ratioEditor && (
        <Modal
          open
          title="配置 Worker 比例"
          footer={null}
          closable={!ratioSaving}
          maskClosable={!ratioSaving}
          keyboard={!ratioSaving}
          onCancel={() => setRatioEditor(null)}
        >
          <BatchWorkerRatioEditor
            value={ratioEditor.ratio}
            onSavingChange={setRatioSaving}
            onSave={async (ratio) => {
              await managedBatchBoard.setWorkerRatio(
                source,
                ratioEditor.batchId,
                ratio,
              );
              reload();
              setRatioEditor(null);
            }}
          />
        </Modal>
      )}
      <SharedWorkers
        scope={{ source, start, end, refresh }}
        onPolicySaved={reload}
        value={workers.value}
        loading={workers.loading}
        error={workers.error}
        occupants={
          <WorkerOccupants
            source={source}
            refresh={refresh}
            onCleared={reload}
            pools={[
              ...(workers.value?.policies ?? []),
              ...(workers.value?.current_capacity ?? []),
            ]}
          />
        }
      />
    </div>
  );
}

export default function ManagedBatchDispatchPage() {
  const source = useIframeStore((state) => state.source) || DEFAULT_SOURCE_ID;
  const user = useIframeStore((state) => state.userId);
  const admin = useIframeStore((state) => state.isSuperManager);
  const manager = useIframeStore((state) => state.manager);
  if (!admin && !manager)
    return (
      <div className={styles.page}>
        <Alert
          type="warning"
          showIcon
          message="仅管理员可访问批调度看板（新）"
        />
      </div>
    );
  const actor = user || getUserId();
  return (
    <Board
      key={JSON.stringify([source, actor, admin, manager])}
      source={source}
      actor={actor}
    />
  );
}
