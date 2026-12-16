import { useCallback, useState } from "react";
import { Alert, Empty, Pagination, Progress, Spin, Table } from "antd";
import { ChevronRight } from "lucide-react";
import { managedBatchBoard } from "@/api/modules/managedBatchBoard";
import type { CronDispatchCapacityItem } from "@/api/modules/monitor";
import styles from "../CronBatchDispatch/index.module.less";
import { loadWorkerHistory } from "../CronBatchDispatch/workerHistory";
import workerStyles from "./workers.module.less";
import { timeText } from "./format";
import { useBoardResource } from "./useBoardResource";
import WorkerTrendDialog from "./WorkerTrendDialog";

const CAPACITY_PAGE_SIZE = 8;

function CapacityBody({
  value,
  events,
  page,
  total,
  onPageChange,
  onOpen,
}: {
  value: CronDispatchCapacityItem | null;
  events: CronDispatchCapacityItem[];
  page: number;
  total: number;
  onPageChange: (page: number) => void;
  onOpen: (value: CronDispatchCapacityItem) => void;
}) {
  if (!value && total === 0) {
    return <Empty description="暂无报告池容量记录" />;
  }
  return (
    <div className={workerStyles.workerPanelBody}>
      {value && (
        <div
          className={`${styles.capacityList} ${workerStyles.capacityViewport}`}
        >
          <button
            type="button"
            className={styles.capacityRow}
            aria-label="查看个人报告池运行趋势"
            aria-haspopup="dialog"
            onClick={() => onOpen(value)}
          >
            <span className={styles.capacityMeta}>
              <strong>个人报告池</strong>
              <span>{value.decision_reason || "未记录原因"}</span>
            </span>
            <Progress
              percent={Math.min(
                100,
                Math.round(
                  (value.effective_workers / Math.max(value.max_workers, 1)) *
                    100,
                ),
              )}
              showInfo={false}
              size="small"
            />
            <span className={styles.capacityValue}>
              <strong>
                {value.effective_workers} / {value.max_workers}
              </strong>
              <span>有效并发 / 上限</span>
            </span>
            <ChevronRight
              size={15}
              className={styles.capacityChevron}
              aria-hidden="true"
            />
          </button>
        </div>
      )}
      <div className={workerStyles.workerHistory}>
        <div className={styles.subSectionTitle}>
          区间内调整记录（{total} 条）
        </div>
        <div className={workerStyles.workerHistoryViewport}>
          <Table<CronDispatchCapacityItem>
            size="small"
            rowKey="id"
            pagination={false}
            dataSource={events}
            columns={[
              { title: "时间", dataIndex: "created_at", render: timeText },
              {
                title: "有效并发",
                render: (_, row) =>
                  `${row.previous_workers} → ${row.effective_workers}`,
              },
              {
                title: "成功 / 失败",
                render: (_, row) =>
                  `${row.success_count} / ${row.failure_count}`,
              },
              {
                title: "决策原因",
                dataIndex: "decision_reason",
                ellipsis: true,
              },
            ]}
          />
        </div>
        {total > 0 && (
          <Pagination
            aria-label="报告池容量历史分页"
            className={workerStyles.workerHistoryPagination}
            current={page}
            pageSize={CAPACITY_PAGE_SIZE}
            total={total}
            showSizeChanger={false}
            onChange={onPageChange}
          />
        )}
      </div>
    </div>
  );
}

/** 报告池变动：仅依赖渠道、时间范围与容量分页，无刷新按钮。 */
export default function ReportPoolCapacityPanel({
  source,
  start,
  end,
  refresh,
}: {
  source: string;
  start: string;
  end: string;
  refresh: number;
}) {
  const capacityScope = JSON.stringify([source, start, end]);
  const [capacitySelection, setCapacitySelection] = useState({
    scope: capacityScope,
    page: 1,
  });
  const capacityPage =
    capacitySelection.scope === capacityScope ? capacitySelection.page : 1;
  const [trendPool, setTrendPool] = useState<CronDispatchCapacityItem | null>(
    null,
  );
  const load = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      return managedBatchBoard.reportPoolCapacity(
        source,
        {
          start_time: start,
          end_time: end,
          page: capacityPage,
          page_size: CAPACITY_PAGE_SIZE,
        },
        signal,
      );
    },
    [source, start, end, capacityPage, refresh],
  );
  const resource = useBoardResource(load);
  const value = resource.value;
  const loadTrend = useCallback(
    (signal: AbortSignal) => {
      void refresh;
      if (!trendPool) return Promise.resolve(null);
      const cutoff = Math.min(Date.parse(end), Date.now());
      if (!(Date.parse(start) < cutoff)) return Promise.resolve(null);
      return loadWorkerHistory(
        (cursor) =>
          managedBatchBoard.reportPoolWorkerHistory(
            source,
            {
              start_time: start,
              end_time: new Date(cutoff).toISOString(),
              capacity_cursor: cursor,
            },
            signal,
          ),
        () => !signal.aborted,
      );
    },
    [trendPool, source, start, end, refresh],
  );
  const trend = useBoardResource(loadTrend);

  return (
    <>
      <article className={`${styles.panel} ${workerStyles.rightPanel}`}>
        <div className={styles.panelHeader}>
          <h2>报告池变动</h2>
        </div>
        {resource.loading ? (
          <div className={workerStyles.reportOccupantsLoading} role="status">
            <Spin size="small" />
            正在加载报告池变动
          </div>
        ) : resource.error ? (
          <Alert type="error" showIcon message="容量历史查询失败" />
        ) : (
          <CapacityBody
            value={value?.current_capacity || null}
            events={value?.capacity_events || []}
            page={capacityPage}
            total={value?.capacity_events_total ?? 0}
            onPageChange={(page) =>
              setCapacitySelection({ scope: capacityScope, page })
            }
            onOpen={setTrendPool}
          />
        )}
      </article>
      {trendPool && (
        <WorkerTrendDialog
          pool={trendPool}
          title="个人报告池"
          scope={{ source, start, end, refresh }}
          history={trend.value?.capacity_events ?? []}
          loading={trend.loading}
          error={trend.error}
          onClose={() => setTrendPool(null)}
        />
      )}
    </>
  );
}
