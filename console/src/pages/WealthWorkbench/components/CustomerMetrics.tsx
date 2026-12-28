import { useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Tooltip } from "antd";
import type { CustomerField } from "../types";
import styles from "../index.module.less";

const PREVIEW_ROWS = 3;

// 仅隐藏与固定列重复的指标，保留下次接触时间、客户名单来源等独立信息。
const duplicateMetric =
  /^(?:客户(?:姓名|名称|名)|(?:最近(?:一次)?|上次|最后一次)?接触(?:日期|时间))$/;

export function CustomerMetrics({
  fields: source,
}: {
  fields?: CustomerField[];
}) {
  const fields = useMemo(
    () =>
      source?.filter(
        ({ label }) =>
          !duplicateMetric.test(label.trim().replace(/\s+|[：:]$/g, "")),
      ) ?? [],
    [source],
  );
  const [expanded, setExpanded] = useState(false);
  const id = useId();
  const gridRef = useRef<HTMLDListElement>(null);
  const [preview, setPreview] = useState<{ count: number; height: number }>();

  useLayoutEffect(() => {
    const grid = gridRef.current;
    if (!grid || fields.length <= PREVIEW_ROWS) {
      setPreview(undefined);
      setExpanded(false);
      return;
    }

    // 保留所有指标参与换行，避免折叠改变表格列宽和下一次测量结果。
    const measure = () => {
      const items = grid.children;
      let rows = 0;
      let lastTop = -1;
      for (let i = 0; i < items.length; i++) {
        const top = (items[i] as HTMLElement).offsetTop;
        if (top === lastTop) continue;
        if (++rows > PREVIEW_ROWS) {
          const previous = items[i - 1] as HTMLElement;
          const height = lastTop + previous.offsetHeight;
          setPreview((prev) =>
            prev?.count === i && prev.height === height
              ? prev
              : { count: i, height },
          );
          return;
        }
        lastTop = top;
      }
      setPreview(undefined);
      setExpanded(false);
    };

    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(grid);
    return () => observer.disconnect();
  }, [fields]);

  const collapsed = !expanded && preview;
  if (!fields.length)
    return <span className={styles.metricEmpty}>暂无指标</span>;

  return (
    <div className={styles.customerMetrics}>
      <dl
        ref={gridRef}
        id={id}
        className={styles.metricGrid}
        style={
          collapsed
            ? { maxHeight: collapsed.height, overflow: "clip" }
            : undefined
        }
      >
        {fields.map((field, index) => (
          <Tooltip
            key={field.name}
            trigger={["hover", "focus"]}
            title={`${field.label}：${field.value}`}
          >
            <div
              className={styles.metricItem}
              tabIndex={0}
              style={
                collapsed && index >= collapsed.count
                  ? { visibility: "hidden" }
                  : undefined
              }
            >
              <dt>{field.label}：</dt>
              <dd>{field.value}</dd>
            </div>
          </Tooltip>
        ))}
      </dl>
      {preview && (
        <button
          type="button"
          className={styles.metricsToggle}
          aria-expanded={expanded}
          aria-controls={id}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "收起" : `展开剩余 ${fields.length - preview.count} 项`}
        </button>
      )}
    </div>
  );
}
