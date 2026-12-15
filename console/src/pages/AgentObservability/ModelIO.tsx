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
  const thinking = value
    .map(thinkingText)
    .filter((part): part is string => typeof part === "string");
  const visible = value.filter((item) => thinkingText(item) === undefined);
  return (
    <div className={styles.stack}>
      {visible.map((item, index) => {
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
      {thinking.length > 0 && (
        <SnapshotSection label="思考过程（Thinking）">
          <div className={styles.stack}>
            {thinking.map((part, index) => (
              <SnapshotValue key={index} value={part} />
            ))}
          </div>
        </SnapshotSection>
      )}
    </div>
  );
}

function thinkingText(value: unknown) {
  const block = asRecord(value);
  if (!block) return undefined;
  const kind = block.type;
  const isThinking =
    kind === "thinking" ||
    kind === "reasoning" ||
    typeof block.thinking === "string" ||
    typeof block.reasoning === "string" ||
    typeof block.summary === "string";
  if (!isThinking) return undefined;
  return [block.thinking, block.reasoning, block.summary, block.text].find(
    (part): part is string => typeof part === "string",
  );
}

function ToolRequests({
  calls,
  requested = true,
}: {
  calls: unknown[];
  requested?: boolean;
}) {
  if (!calls.length) return null;
  return (
    <div className={styles.toolRequests}>
      {calls.map((call, index) => {
        const tool = asRecord(call);
        const fn = asRecord(tool?.function);
        const name = fn?.name ?? tool?.name;
        const parameters = fn?.arguments ?? tool?.input ?? tool?.arguments;
        return (
          <SnapshotSection
            key={index}
            label={`${
              typeof name === "string" ? name : `工具调用 ${index + 1}`
            }${requested ? " · 已请求" : ""}`}
          >
            <SnapshotValue
              value={parameters === undefined ? call : parameters}
              parameters
            />
          </SnapshotSection>
        );
      })}
    </div>
  );
}

function Message({ value }: { value: unknown }) {
  const message = asRecord(value);
  if (!message) return <SnapshotValue value={value} />;
  const {
    content,
    tool_calls: toolCalls,
    reasoning_content: reasoning,
    thinking,
    ...metadata
  } = message;
  const contentItems = Array.isArray(content) ? content : undefined;
  const hiddenThinking =
    contentItems
      ?.map(thinkingText)
      .filter((part): part is string => typeof part === "string") ?? [];
  const visibleContent = contentItems
    ? contentItems.filter((item) => thinkingText(item) === undefined)
    : content;
  const thinkingParts = [
    typeof reasoning === "string" ? reasoning : undefined,
    typeof thinking === "string" ? thinking : undefined,
    ...hiddenThinking,
  ].filter(
    (part): part is string => typeof part === "string" && part.length > 0,
  );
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
      {visibleContent != null &&
        (!Array.isArray(visibleContent) || visibleContent.length > 0) && (
          <ModelContent value={visibleContent} />
        )}
      {thinkingParts.length > 0 && (
        <SnapshotSection label="思考过程（Thinking）">
          <div className={styles.stack}>
            {thinkingParts.map((part, index) => (
              <SnapshotValue key={index} value={part} />
            ))}
          </div>
        </SnapshotSection>
      )}
      {Array.isArray(toolCalls) && (
        <ToolRequests
          calls={toolCalls}
          requested={message.role === "assistant"}
        />
      )}
      {content == null &&
        !Array.isArray(toolCalls) &&
        !thinkingParts.length &&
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
  let latestUserIndex = -1;
  messages.forEach((message, index) => {
    if (asRecord(message)?.role === "user") latestUserIndex = index;
  });
  const latestUser = latestUserIndex >= 0 ? messages[latestUserIndex] : null;
  const history = messages.filter((_, index) => index !== latestUserIndex);
  return (
    <div className={styles.stack}>
      <ModelMedia value={messages} endpoint={endpoint} />
      {latestUser != null && (
        <article className={styles.userInput}>
          <strong>用户消息</strong>
          <Message value={latestUser} />
        </article>
      )}
      {history.length > 0 && (
        <SnapshotSection label={`系统提示与历史上下文 · ${history.length} 条`}>
          <div className={styles.history}>
            {history.map((message, index) => {
              const role = asRecord(message)?.role;
              const name =
                typeof role === "string" ? roles.get(role) ?? role : "消息";
              return (
                <article key={index} className={styles.historyMessage}>
                  <strong>{name}</strong>
                  <Message value={message} />
                </article>
              );
            })}
          </div>
        </SnapshotSection>
      )}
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
  const topLevelToolCalls = Array.isArray(record?.tool_calls)
    ? record.tool_calls
    : Array.isArray(payload.tool_calls)
    ? payload.tool_calls
    : [];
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
      <ToolRequests calls={topLevelToolCalls} />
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
