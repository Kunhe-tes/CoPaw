import ModelMedia from "./ModelMedia";
import SnapshotValue, { SnapshotSection } from "./SnapshotValue";
import { asRecord } from "./snapshotValueTypes";
import SnapshotViewer from "./SnapshotViewer";
import styles from "./snapshotViewer.module.less";

const roles = new Map([
  ["system", "系统指令"],
  ["developer", "开发者指令"],
  ["user", "用户消息"],
  ["assistant", "助手消息"],
  ["tool", "工具结果"],
]);

function ModelContent({ value }: { value: unknown }) {
  if (!Array.isArray(value)) return <SnapshotValue value={value} />;
  if (!value.length) return <p className={styles.state}>空内容</p>;
  return (
    <div className={styles.stack}>
      {value.map((item, index) => {
        const block = asRecord(item);
        if (
          (block?.type === "text" ||
            block?.type === "output_text" ||
            block?.type === "input_text") &&
          typeof block.text === "string"
        ) {
          return <SnapshotValue key={index} value={block.text} />;
        }
        if (
          (block?.type === "image" || block?.type === "audio") &&
          "media_reference" in block
        ) {
          return (
            <p key={index} className={styles.state}>
              {block.type === "image" ? "图片" : "音频"}
            </p>
          );
        }
        return <SnapshotValue key={index} value={item} />;
      })}
    </div>
  );
}

function Message({ value }: { value: unknown }) {
  const message = asRecord(value);
  if (!message) return <SnapshotValue value={value} />;
  const { content, tool_calls: toolCalls, ...metadata } = message;
  const identifiers = Object.entries(metadata).filter(
    ([key, value]) =>
      ["name", "tool_call_id", "id", "type"].includes(key) && value != null,
  );
  return (
    <div className={styles.stack}>
      {identifiers.length > 0 && (
        <div className={styles.messageMetadata}>
          {identifiers.map(([key, value]) => (
            <span key={key}>
              <span>{key}</span> <code>{String(value)}</code>
            </span>
          ))}
        </div>
      )}
      {content != null && <ModelContent value={content} />}
      {Array.isArray(toolCalls) && toolCalls.length > 0 && (
        <>
          <h4>工具调用</h4>
          {toolCalls.map((call, index) => {
            const tool = asRecord(call);
            const fn = asRecord(tool?.function);
            const name = fn?.name ?? tool?.name;
            const parameters = fn?.arguments ?? tool?.input;
            return (
              <SnapshotSection
                key={index}
                label={
                  typeof name === "string" ? name : `工具调用 ${index + 1}`
                }
              >
                <SnapshotValue
                  value={parameters === undefined ? call : parameters}
                  parameters
                />
              </SnapshotSection>
            );
          })}
        </>
      )}
      {content == null &&
        !Array.isArray(toolCalls) &&
        identifiers.length === 0 && <SnapshotValue value={metadata} />}
    </div>
  );
}

function ModelInput({
  payload,
  endpoint,
}: {
  payload: Record<string, unknown>;
  endpoint: string;
}) {
  const { messages: requestMessages, ...parameters } =
    asRecord(payload.kwargs) ?? {};
  const messages = Array.isArray(payload.messages)
    ? payload.messages
    : Array.isArray(requestMessages)
    ? requestMessages
    : [];
  return (
    <div className={styles.stack}>
      <ModelMedia value={messages} endpoint={endpoint} />
      {messages.map((message, index) => {
        const role = asRecord(message)?.role;
        const name =
          typeof role === "string" ? roles.get(role) ?? role : "消息";
        return (
          <SnapshotSection key={index} label={`${index + 1}. ${name}`}>
            <Message value={message} />
          </SnapshotSection>
        );
      })}
      {payload.args != null && (
        <SnapshotSection label="位置参数">
          <SnapshotValue value={payload.args} />
        </SnapshotSection>
      )}
      {Object.keys(parameters).length > 0 && (
        <SnapshotSection label="请求参数">
          <SnapshotValue value={parameters} parameters />
        </SnapshotSection>
      )}
      {!messages.length &&
        payload.args == null &&
        Object.keys(parameters).length === 0 && (
          <SnapshotValue value={payload} />
        )}
    </div>
  );
}

function Choice({ value }: { value: unknown }) {
  const choice = asRecord(value);
  if (!choice || choice.message == null) return <SnapshotValue value={value} />;
  return (
    <div className={styles.stack}>
      <Message value={choice.message} />
      {typeof choice.finish_reason === "string" && (
        <p className={styles.state}>
          结束原因 <code>{choice.finish_reason}</code>
        </p>
      )}
    </div>
  );
}

function ModelOutput({
  payload,
  endpoint,
}: {
  payload: Record<string, unknown>;
  endpoint: string;
}) {
  const output = payload.result;
  const record = asRecord(output);
  const choices = record?.choices;
  const content = record?.content;
  if (output == null) {
    return (
      <p className={styles.state}>
        {payload.completeness === "partial"
          ? "未收到模型输出"
          : "模型返回空内容"}
      </p>
    );
  }
  if (
    (Array.isArray(choices) && !choices.length) ||
    (Array.isArray(content) && !content.length)
  ) {
    return (
      <div className={styles.stack}>
        <p className={styles.state}>模型返回空内容</p>
        {record?.usage != null && (
          <SnapshotSection label="Usage">
            <SnapshotValue value={record.usage} />
          </SnapshotSection>
        )}
      </div>
    );
  }
  return (
    <div className={styles.stack}>
      <ModelMedia value={output} endpoint={endpoint} />
      {Array.isArray(choices) ? (
        choices.length === 1 ? (
          <Choice value={choices[0]} />
        ) : (
          choices.map((choice, index) => (
            <SnapshotSection key={index} label={`结果 ${index + 1}`}>
              <Choice value={choice} />
            </SnapshotSection>
          ))
        )
      ) : content != null ? (
        <ModelContent value={content} />
      ) : (
        <SnapshotValue value={output} />
      )}
      {typeof record?.finish_reason === "string" && (
        <p className={styles.state}>
          结束原因 <code>{record.finish_reason}</code>
        </p>
      )}
      {record?.usage != null && (
        <SnapshotSection label="Usage">
          <SnapshotValue value={record.usage} />
        </SnapshotSection>
      )}
    </div>
  );
}

export default function ModelIO({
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
  const endpoint = `/agent-observability/runs/${encodeURIComponent(
    runId,
  )}/spans/${encodeURIComponent(spanId)}/model-io`;
  return (
    <SnapshotViewer
      key={JSON.stringify([runId, spanId, sourceKey])}
      endpoint={endpoint}
      kind="模型"
      summary={summary}
      active={active}
      refreshKey={refreshKey}
      cacheScope={sourceKey}
      structured={structured}
      showBothDirections={showBothDirections}
    >
      {(value, direction) => {
        const payload = asRecord(value);
        if (!payload) return <SnapshotValue value={value} />;
        const media = `${endpoint}/media?direction=${direction}`;
        return direction === "input" ? (
          <ModelInput payload={payload} endpoint={media} />
        ) : (
          <ModelOutput payload={payload} endpoint={media} />
        );
      }}
    </SnapshotViewer>
  );
}
