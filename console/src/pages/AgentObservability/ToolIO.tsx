import SnapshotViewer from "./SnapshotViewer";
import SnapshotValue from "./SnapshotValue";
import styles from "./snapshotViewer.module.less";

export default function ToolIO({
  runId,
  spanId,
  sourceKey,
  summary,
  active,
  refreshKey,
  structured,
}: {
  runId: string;
  spanId: string;
  sourceKey: string;
  summary?: React.ComponentProps<typeof SnapshotViewer>["summary"];
  active?: boolean;
  refreshKey?: number;
  structured?: boolean;
}) {
  return (
    <SnapshotViewer
      key={JSON.stringify([runId, spanId, sourceKey])}
      endpoint={`/agent-observability/runs/${encodeURIComponent(
        runId,
      )}/spans/${encodeURIComponent(spanId)}/tool-io`}
      kind="工具"
      summary={summary}
      active={active}
      refreshKey={refreshKey}
      cacheScope={sourceKey}
      structured={structured}
    >
      {(value, direction) => (
        <div className={styles.stack} key={direction}>
          <h4>{direction === "input" ? "工具参数" : "工具返回值"}</h4>
          <SnapshotValue value={value} parameters={direction === "input"} />
        </div>
      )}
    </SnapshotViewer>
  );
}
