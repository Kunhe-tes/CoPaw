import {
  useLayoutEffect,
  useRef,
  useState,
  type MouseEventHandler,
  type ReactNode,
} from "react";
import { Alert, Empty, Pagination, Progress, Spin } from "antd";
import { ChevronRight } from "lucide-react";
import type {
  CronDispatchWorkersResponse,
  CronDispatchCapacityItem,
} from "../../../api/modules/monitor";
import styles from "../CronBatchDispatch/index.module.less";
import WorkerAdjustmentDetails from "./WorkerAdjustmentDetails";
import workerStyles from "./workers.module.less";
import WorkerPolicyPanel from "./WorkerPolicyPanel";
import WorkerTrendDialog, { type WorkerTrendScope } from "./WorkerTrendDialog";

const DEFAULT_PAGE_SIZE = 8;

const capacityKey = (item: CronDispatchCapacityItem) =>
  JSON.stringify([item.provider_id, item.model_id]);

function CapacityRow({
  item,
  onOpen,
}: {
  item: CronDispatchCapacityItem;
  onOpen: MouseEventHandler<HTMLButtonElement>;
}) {
  return (
    <div>
      <button
        type="button"
        className={styles.capacityRow}
        aria-label={`查看 ${item.provider_id} / ${item.model_id} 的 Worker 调整过程`}
        aria-haspopup="dialog"
        onClick={onOpen}
      >
        <span className={styles.capacityMeta}>
          <strong>{item.model_id}</strong>
          <span>{item.provider_id}</span>
        </span>
        <Progress
          percent={Math.min(
            100,
            Math.round(
              (item.effective_workers / Math.max(item.max_workers, 1)) * 100,
            ),
          )}
          showInfo={false}
          size="small"
        />
        <span className={styles.capacityValue}>
          <strong>{item.effective_workers}</strong>
          <span>{item.decision_reason || "未记录原因"}</span>
        </span>
        <ChevronRight
          size={15}
          className={styles.capacityChevron}
          aria-hidden="true"
        />
      </button>
    </div>
  );
}

function WorkerHistory({
  events,
  firstRecord,
  onPageStartChange,
}: {
  events: CronDispatchCapacityItem[];
  firstRecord: number;
  onPageStartChange: (index: number) => void;
}) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const page = Math.min(
    Math.floor(firstRecord / pageSize) + 1,
    Math.max(1, Math.ceil(events.length / pageSize)),
  );

  useLayoutEffect(() => {
    const viewport = viewportRef.current;
    const list = listRef.current;
    if (!viewport || !list) return;

    const measure = () => {
      const fit = getComputedStyle(viewport).getPropertyValue(
        "--fit-worker-history",
      );
      if (fit.trim() === "0") {
        setPageSize(DEFAULT_PAGE_SIZE);
        return;
      }
      const record = list.firstElementChild;
      const summary = record?.querySelector("summary");
      if (!record || !summary || !viewport.clientHeight) return;
      const style = getComputedStyle(record);
      // Measure the summary so opening details does not change page boundaries.
      const rowHeight =
        summary.getBoundingClientRect().height +
        (Number.parseFloat(style.borderTopWidth) || 0) +
        (Number.parseFloat(style.borderBottomWidth) || 0);
      if (rowHeight <= 0) return;
      const gap = Number.parseFloat(getComputedStyle(list).rowGap) || 0;
      setPageSize(
        Math.max(
          1,
          Math.floor((viewport.clientHeight + gap) / (rowHeight + gap)),
        ),
      );
    };

    measure();
    const observer =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(measure);
    observer?.observe(viewport);
    observer?.observe(list);
    window.addEventListener("resize", measure);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, []);

  return (
    <div className={workerStyles.workerHistory}>
      <div className={styles.subSectionTitle}>
        区间内调整记录（{events.length} 条）
      </div>
      <div
        ref={viewportRef}
        role="region"
        aria-label="Worker 调整记录"
        className={workerStyles.workerHistoryViewport}
      >
        <div ref={listRef} className={styles.workerEventList}>
          {events.slice((page - 1) * pageSize, page * pageSize).map((event) => (
            <WorkerAdjustmentDetails key={event.id} item={event} />
          ))}
        </div>
      </div>
      <Pagination
        aria-label="新版容量记录分页"
        className={workerStyles.workerHistoryPagination}
        current={page}
        pageSize={pageSize}
        total={events.length}
        showSizeChanger={false}
        onChange={(next) => {
          onPageStartChange((next - 1) * pageSize);
          if (viewportRef.current) viewportRef.current.scrollTop = 0;
        }}
      />
    </div>
  );
}

export default function SharedWorkers({
  value,
  loading,
  error,
  occupants,
  scope,
  onPolicySaved,
}: {
  value?: CronDispatchWorkersResponse | null;
  loading: boolean;
  error?: string;
  occupants?: ReactNode;
  scope: WorkerTrendScope;
  onPolicySaved?: () => void;
}) {
  const [firstRecord, setFirstRecord] = useState(0);
  const [pool, setPool] = useState<CronDispatchCapacityItem | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const events = value?.capacity_events || [];
  return (
    <>
      <section className={workerStyles.workerGrid}>
        <div className={workerStyles.leftColumn}>{occupants}</div>
        <article className={`${styles.panel} ${workerStyles.rightPanel}`}>
          <div className={styles.panelHeader}>
            <div>
              <h2>Worker 变动</h2>
            </div>
          </div>
          {error ? (
            <Alert type="error" message={`容量历史不完整：${error}`} />
          ) : loading ? (
            <div className={workerStyles.policyLoading}>
              <Spin />
            </div>
          ) : (
            <div className={workerStyles.workerPanelBody}>
              <div className={workerStyles.capacityViewport}>
                {value?.current_capacity.length ? (
                  <div className={styles.capacityList}>
                    {value.current_capacity.map((item) => (
                      <CapacityRow
                        key={capacityKey(item)}
                        item={item}
                        onOpen={(event) => {
                          trigger.current = event.currentTarget;
                          setPool(item);
                        }}
                      />
                    ))}
                  </div>
                ) : (
                  <Empty description="暂无 capacity" />
                )}
              </div>
              <WorkerHistory
                events={events}
                firstRecord={firstRecord}
                onPageStartChange={setFirstRecord}
              />
            </div>
          )}
        </article>
        {pool && (
          <WorkerTrendDialog
            pool={pool}
            scope={scope}
            history={events}
            onClose={() => {
              setPool(null);
              requestAnimationFrame(() => trigger.current?.focus());
            }}
          />
        )}
      </section>
      <WorkerPolicyPanel
        policies={value?.policies ?? []}
        loading={loading}
        source={scope.source}
        onSaved={onPolicySaved}
      />
    </>
  );
}
