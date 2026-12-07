import { useEffect, useRef, useState } from "react";
import { Button, Spin } from "antd";
import { request } from "../../api/request";
import styles from "./evidence.module.less";

type Result = {
  status: string;
  reason?: string;
  payload?: { payload?: unknown };
};

export default function ToolIO({
  runId,
  spanId,
  sourceKey,
}: {
  runId: string;
  spanId: string;
  sourceKey: string;
}) {
  const [direction, setDirection] = useState<"input" | "output">("input");
  const [result, setResult] = useState<Result | null>(null);
  const [loading, setLoading] = useState(false);
  const [retry, setRetry] = useState(0);
  const generation = useRef(0);
  const identity = JSON.stringify([runId, spanId, sourceKey]);

  useEffect(() => {
    setDirection("input");
  }, [identity]);

  useEffect(() => {
    const version = ++generation.current;
    setResult(null);
    setLoading(true);
    const base = `/agent-observability/runs/${encodeURIComponent(
      runId,
    )}/spans/${encodeURIComponent(spanId)}/tool-io`;
    request<Result>(`${base}?direction=${direction}`)
      .then((value) => {
        if (generation.current === version) setResult(value);
      })
      .catch(() => {
        if (generation.current === version) setResult({ status: "unavailable" });
      })
      .finally(() => {
        if (generation.current === version) setLoading(false);
      });
    return () => {
      generation.current += 1;
    };
  }, [identity, runId, spanId, direction, retry]);

  return (
    <section aria-label="工具输入输出" className={styles.evidence}>
      <div>
        <Button
          size="small"
          type={direction === "input" ? "primary" : "default"}
          onClick={() => setDirection("input")}
        >
          输入
        </Button>{" "}
        <Button
          size="small"
          type={direction === "output" ? "primary" : "default"}
          onClick={() => setDirection("output")}
        >
          输出
        </Button>
      </div>
      {loading && (
        <div role="status">
          <Spin size="small" /> 正在加载工具
          {direction === "input" ? "输入" : "输出"}
        </div>
      )}
      {!loading && result?.status === "available" && (
        <details>
          <summary>{direction === "input" ? "工具参数" : "工具返回值"}</summary>
          <pre>{JSON.stringify(result.payload?.payload, null, 2)}</pre>
        </details>
      )}
      {!loading && result && result.status !== "available" && (
        <p role="status">
          {result.reason === "oversize"
            ? "内容超过单文档上限，未留存"
            : result.status === "unavailable"
              ? "正文暂不可用"
              : "未留存"}{" "}
          {result.status === "unavailable" && (
            <Button size="small" onClick={() => setRetry((value) => value + 1)}>
              重试
            </Button>
          )}
        </p>
      )}
    </section>
  );
}
