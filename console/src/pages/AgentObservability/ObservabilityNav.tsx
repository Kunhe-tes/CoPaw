import { Activity, MessagesSquare, Workflow } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import styles from "./index.module.less";

export default function ObservabilityNav({
  embedded,
  source,
  active,
}: {
  embedded: string;
  source: string;
  active?: "sessions" | "runs";
}) {
  const location = useLocation();
  const current =
    active ??
    (location.pathname.startsWith("/agent-observability/runs")
      ? "runs"
      : "sessions");
  return (
    <header className={styles.workspaceBar}>
      <div className={styles.workspaceLabel}>
        <span className={styles.workspaceIcon}>
          <Activity size={17} aria-hidden="true" />
        </span>
        智能体观测
      </div>
      <nav className={styles.viewSwitch} aria-label="智能体观测">
        <Link
          aria-current={current === "sessions" ? "page" : undefined}
          to={`/agent-observability/sessions${embedded}`}
        >
          <MessagesSquare size={15} aria-hidden="true" />
          会话列表
        </Link>
        <Link
          aria-current={current === "runs" ? "page" : undefined}
          to={`/agent-observability/runs${embedded}`}
        >
          <Workflow size={15} aria-hidden="true" />
          执行记录
        </Link>
      </nav>
      <span className={styles.source} title={source}>
        当前 Source：{source}
      </span>
    </header>
  );
}
