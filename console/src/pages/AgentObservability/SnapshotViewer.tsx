import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Button, Checkbox, Modal, Spin } from "antd";
import { Copy, Maximize2 } from "lucide-react";
import { request } from "../../api/request";
import { copyToClipboard } from "@/utils/clipboard";
import styles from "./snapshotViewer.module.less";

export type Direction = "input" | "output";
const allDirections: Direction[] = ["input", "output"];
type Summary = { label: string; value: string | number }[];

type Result = {
  status: string;
  reason?: string;
  capture?: string;
  payload?: Record<string, unknown>;
};

const inFlightRequests = new Map<string, Promise<Result>>();

function requestSnapshot(key: string, url: string) {
  const existing = inFlightRequests.get(key);
  if (existing) return existing;
  const pending = Promise.resolve()
    .then(() => request<Result>(url))
    .catch(() => ({ status: "unavailable" }));
  inFlightRequests.set(key, pending);
  void pending.finally(() => {
    if (inFlightRequests.get(key) === pending) inFlightRequests.delete(key);
  });
  return pending;
}

const reasons: Record<string, string> = {
  write_pending: "正文仍在等待写入",
  adapter_unsupported: "Provider 正文采集暂不可用",
  capture_disabled: "采集已关闭，未保存正文",
  capture_dropped: "正文采集已丢弃（队列或写入失败）",
  capture_context_missing: "缺少正文采集上下文",
  storage_unavailable: "正文存储暂不可用",
  snapshot_missing: "已尝试写入，但未读到快照",
  document_missing: "未读到正文快照",
  unknown: "缺失原因未知",
};

function statusText(result: Result) {
  if (result.reason === "oversize") return "内容超过单文档上限，未留存";
  if (result.capture === "unsupported" && !result.reason)
    return "Provider 正文采集暂不可用";
  const labels: Record<string, string> = {
    pending: "待写入",
    not_saved: "未留存",
    unavailable: "正文暂不可用",
  };
  const label = labels[result.status] ?? "状态未知";
  return result.reason
    ? `${label} · ${reasons[result.reason] ?? result.reason}`
    : label;
}

function RawSnapshot({
  value,
  wrap,
  onWrap,
}: {
  value: unknown;
  wrap: boolean;
  onWrap: (value: boolean) => void;
}) {
  const text = useMemo(() => JSON.stringify(value, null, 2), [value]);
  const [feedback, setFeedback] = useState("");
  if (text === undefined) return <p role="status">快照没有正文</p>;
  return (
    <>
      <div className={styles.toolbar}>
        <Checkbox
          checked={wrap}
          onChange={(event) => onWrap(event.target.checked)}
        >
          自动换行
        </Checkbox>
        <Button
          size="small"
          icon={<Copy size={14} />}
          onClick={async () => {
            try {
              setFeedback(
                (await copyToClipboard(text)) ? "已复制原始正文" : "复制失败",
              );
            } catch {
              setFeedback("复制失败");
            }
          }}
        >
          复制
        </Button>
        <span role="status">{feedback}</span>
      </div>
      <pre className={wrap ? styles.wrapped : styles.unwrapped}>{text}</pre>
    </>
  );
}

export default function SnapshotViewer({
  endpoint,
  kind,
  summary = [],
  active: enabled = true,
  refreshKey = 0,
  cacheScope = "",
  structured = false,
  showBothDirections = false,
  children,
}: {
  endpoint: string;
  kind: "模型" | "工具";
  summary?: Summary;
  active?: boolean;
  refreshKey?: number;
  cacheScope?: string;
  structured?: boolean;
  showBothDirections?: boolean;
  children: (value: unknown, direction: Direction) => ReactNode;
}) {
  const [direction, setDirection] = useState<Direction>("input");
  const snapshotDirections = showBothDirections ? allDirections : [direction];
  const [raw, setRaw] = useState(!structured);
  const [wrap, setWrap] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const [retries, setRetries] = useState<Record<Direction, number>>({
    input: 0,
    output: 0,
  });
  const [loaded, setLoaded] = useState<
    Partial<
      Record<Direction, { retry: number; refreshKey: number; result: Result }>
    >
  >({});
  useEffect(() => {
    if (!enabled) return;
    let mounted = true;
    const directionsToLoad = showBothDirections ? allDirections : [direction];
    directionsToLoad.forEach((target) => {
      const retry = retries[target];
      const targetLoad = loaded[target];
      if (targetLoad?.retry === retry) {
        if (targetLoad.refreshKey === refreshKey) return;
        if (targetLoad.result.status !== "pending") return;
      }
      const url = `${endpoint}?direction=${target}`;
      const requestKey = JSON.stringify([cacheScope, url, retry, refreshKey]);
      void requestSnapshot(requestKey, url).then((result) => {
        if (mounted) {
          setLoaded((current) => ({
            ...current,
            [target]: { retry, refreshKey, result },
          }));
        }
      });
    });
    return () => {
      mounted = false;
    };
  }, [
    cacheScope,
    direction,
    enabled,
    endpoint,
    loaded,
    refreshKey,
    retries,
    showBothDirections,
  ]);

  const [container] = useState(() => document.createElement("div"));
  const body = useRef<HTMLDivElement>(null);
  const position = useRef({ top: 0, left: 0 });
  const expandButton = useRef<HTMLButtonElement>(null);
  const attach = useCallback(
    (host: HTMLDivElement | null) => {
      if (!host) return;
      host.appendChild(container);
      if (body.current) {
        body.current.scrollTop = position.current.top;
        body.current.scrollLeft = position.current.left;
      }
    },
    [container],
  );
  const changeSize = useCallback((value: boolean) => {
    if (body.current) {
      position.current = {
        top: body.current.scrollTop,
        left: body.current.scrollLeft,
      };
    }
    setExpanded(value);
  }, []);

  useEffect(() => {
    if (!expanded) return;
    // The node inspector can itself be a drawer with an Escape handler.
    const closeReader = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      changeSize(false);
    };
    document.addEventListener("keydown", closeReader, true);
    return () => document.removeEventListener("keydown", closeReader, true);
  }, [expanded, changeSize]);

  const resultFor = (target: Direction) => {
    const targetLoad = loaded[target];
    return targetLoad?.retry === retries[target] &&
      targetLoad.refreshKey === refreshKey
      ? targetLoad.result
      : undefined;
  };
  const valueFor = (target: Direction) => {
    const result = resultFor(target);
    return kind === "工具" ? result?.payload?.payload : result?.payload;
  };
  const [copyFeedback, setCopyFeedback] = useState<
    Partial<Record<Direction, string>>
  >({});
  const copyDirection = async (target: Direction) => {
    const value = valueFor(target);
    const text = JSON.stringify(value, null, 2);
    try {
      const copied = text ? await copyToClipboard(text) : false;
      setCopyFeedback((current) => ({
        ...current,
        [target]: copied ? "已复制正文" : "复制失败",
      }));
    } catch {
      setCopyFeedback((current) => ({ ...current, [target]: "复制失败" }));
    }
  };
  const title = `${kind}输入输出`;
  const content = (
    <section
      className={`${styles.viewer} ${
        structured ? styles.structuredViewer : ""
      }`}
      aria-label={title}
    >
      {summary.length > 0 && (
        <div className={styles.summary} aria-label="节点摘要">
          {summary.map(({ label, value }) => (
            <div key={label}>
              <span>{label}</span>
              <strong>{value}</strong>
            </div>
          ))}
        </div>
      )}
      <div className={styles.toolbar}>
        {!showBothDirections && (
          <div className={styles.segment} role="group" aria-label="快照方向">
            {(["input", "output"] as const).map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={direction === option}
                onClick={() => setDirection(option)}
              >
                {option === "input" ? "输入" : "输出"}
              </button>
            ))}
          </div>
        )}
        {structured &&
          snapshotDirections.some(
            (target) => resultFor(target)?.status === "available",
          ) && (
            <>
              {!raw && !showBothDirections && (
                <Button
                  size="small"
                  icon={<Copy size={14} />}
                  onClick={() => void copyDirection(direction)}
                >
                  复制
                </Button>
              )}
              {!showBothDirections && copyFeedback[direction] && (
                <span role="status">{copyFeedback[direction]}</span>
              )}
              <Button
                size="small"
                onClick={() => setRaw((current) => !current)}
              >
                {raw ? "可视化" : "查看原始数据"}
              </Button>
            </>
          )}
        {!expanded && (
          <Button
            ref={expandButton}
            size="small"
            icon={<Maximize2 size={14} />}
            onClick={() => changeSize(true)}
          >
            展开查看
          </Button>
        )}
      </div>
      <div
        ref={body}
        className={`${styles.body} ${
          showBothDirections ? styles.bothDirections : ""
        }`}
        data-expanded={expanded}
        tabIndex={0}
        role="region"
        aria-label="快照正文"
      >
        {snapshotDirections.map((target) => {
          const result = resultFor(target);
          const value = valueFor(target);
          const url = `${endpoint}?direction=${target}`;
          return (
            <div key={target} className={styles.directionPanel}>
              {showBothDirections && (
                <h4>
                  {kind}
                  {target === "input" ? "输入" : "输出"}
                </h4>
              )}
              {!result ? (
                <div className={styles.state} role="status">
                  <Spin size="small" /> 正在加载{kind}
                  {target === "input" ? "输入" : "输出"}
                </div>
              ) : result.status !== "available" ? (
                <div className={styles.state} role="status">
                  {statusText(result)}
                  {(result.status === "unavailable" ||
                    result.status === "pending") && (
                    <Button
                      size="small"
                      onClick={() =>
                        setRetries((current) => ({
                          ...current,
                          [target]: current[target] + 1,
                        }))
                      }
                    >
                      {result.status === "pending" ? "刷新" : "重试"}
                    </Button>
                  )}
                </div>
              ) : (
                <>
                  {kind === "模型" &&
                    target === "output" &&
                    result.payload?.completeness === "partial" && (
                      <p className={styles.notice} role="status">
                        部分输出
                      </p>
                    )}
                  {structured && showBothDirections && !raw && (
                    <div className={styles.toolbar}>
                      <Button
                        size="small"
                        icon={<Copy size={14} />}
                        onClick={() => void copyDirection(target)}
                      >
                        复制
                      </Button>
                      {copyFeedback[target] && (
                        <span role="status">{copyFeedback[target]}</span>
                      )}
                    </div>
                  )}
                  {raw ? (
                    <RawSnapshot
                      key={url}
                      value={value}
                      wrap={wrap}
                      onWrap={setWrap}
                    />
                  ) : (
                    children(value, target)
                  )}
                </>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );

  return (
    <>
      {!expanded && <div ref={attach} />}
      {createPortal(content, container)}
      <Modal
        title={title}
        open={expanded}
        footer={null}
        keyboard={false}
        width={960}
        focusTriggerAfterClose={false}
        afterClose={() => expandButton.current?.focus()}
        onCancel={() => changeSize(false)}
      >
        {expanded && <div ref={attach} />}
      </Modal>
    </>
  );
}
