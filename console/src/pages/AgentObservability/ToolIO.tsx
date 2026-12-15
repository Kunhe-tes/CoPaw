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
  showBothDirections,
}: {
  runId: string;
  spanId: string;
  sourceKey: string;
  summary?: React.ComponentProps<typeof SnapshotViewer>["summary"];
  active?: boolean;
  refreshKey?: number;
  structured?: boolean;
  showBothDirections?: boolean;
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
      showBothDirections={showBothDirections}
    >
      {(value, direction) => (
        <div className={styles.stack} key={direction}>
          <SnapshotValue value={value} parameters={direction === "input"} />
        </div>
      )}
    </SnapshotViewer>
  );
}
