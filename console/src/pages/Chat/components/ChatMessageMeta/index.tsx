import { formatMessageTime } from "../../messageMeta";
import styles from "./index.module.less";

const JEV_STATUS_LABELS: Record<string, string> = {
  blocked: "已阻断",
  denied_approval: "未获批准",
};

export default function ChatMessageMeta(props: {
  align: "start" | "end";
  name: string;
  timestamp?: number;
  jevStatus?: string;
}) {
  const wrapperClass =
    props.align === "end" ? styles.messageMetaEnd : styles.messageMetaStart;
  const timeLabel = formatMessageTime(props.timestamp);
  const statusLabel = props.jevStatus
    ? JEV_STATUS_LABELS[props.jevStatus]
    : undefined;

  return (
    <div className={wrapperClass}>
      <span className={styles.messageMetaName}>{props.name}</span>
      {statusLabel ? (
        <span
          className={styles.messageJevStatus}
          data-testid="jev-user-status"
        >
          {statusLabel}
        </span>
      ) : null}
      {timeLabel ? (
        <time className={styles.messageMetaTime}>{timeLabel}</time>
      ) : null}
    </div>
  );
}
