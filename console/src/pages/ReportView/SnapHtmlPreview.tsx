import React, {
  forwardRef,
  useEffect,
  useMemo,
  useRef,
  type MutableRefObject,
  type Ref,
} from "react";
import { buildSnapEditorHtml } from "./snap-editor/snapHtmlEditor";
import {
  buildSnapAiInput,
  fetchSnapAiHtml,
  saveAnswerRecord,
} from "../../api/modules/snapAi";
import styles from "./index.module.less";


/**
 * 从报告 HTML 中提取所有 <style> 标签，按其在整个文档中的出现顺序拼接为字符串
 * （形如 "<style>...</style><style>...</style>"），作为 AI 调试的全局样式上下文。
 */
function extractGlobalStyles(html: string): string {
  if (!html) return "";
  const stylesTags: string[] = [];
  const re = /<style[^>]*>[\s\S]*?<\/style>/gi;
  let m: RegExpExecArray | null;
  while ((m = re.exec(html)) !== null) {
    stylesTags.push(m[0]);
  }
  return stylesTags.join("\n");
}


export interface SnapHtmlPreviewProps {
  /** 待编辑的报告 HTML 内容（作为编辑器初始文档载入） */
  docHtml: string;
  /** 编辑器顶栏展示的标题，默认「报告编辑」 */
  title?: string;
  /** iframe onLoad 回调（复用父级 handleIframeLoad） */
  onLoad?: () => void;
  /**
   * AI 调试「确认替换」后需要更新并保存的应答记录数据（result 接口返回的 `a` 对象）。
   * 其可编辑区（.js-view-edit）对应字段在确认替换时会被更新，序列化后作为
   * save 接口的 answer 入参。字段名并不固定（如 nav_data / business_html_data），
   * 由模板占位符决定，并可通过各字段的原始渲染值内容反向匹配到对应可编辑区。
   */
  rawRecordData?: Record<string, unknown> | null;
  /** 应答记录唯一标识（resultId），作为 save 接口的 idKey 入参 */
  resultId?: string | null;
  /** 可选：替换成功并保存后回调，便于父级刷新本地状态 */
  onApplySuccess?: () => void;
}

/** 报告「可编辑区」默认（兜底）对应字段，见 temp.html 中 <div class="js-view-edit">{{{business_html_data}}}</div> */
const EDITABLE_FIELD = "business_html_data";

/**
 * 归一化 HTML 文本以进行内容匹配（去除所有空白字符）。
 *
 * 渲染后的可编辑区内容与 rawRecordData 中对应字段的值来自同一来源，但可能因
 * 序列化 / 缩进 / 实体编码差异存在细微空白差异。此处剥离全部空白使匹配更宽松，
 * 从而可靠地找到「某个容器内容到底对应哪个业务字段」。
 */
function normalizeForMatch(input: string): string {
  return String(input ?? "").replace(/\s+/g, "");
}

/**
 * 提取报告模板中所有「可编辑区」(.js-view-edit) 对应的业务字段名列表。
 *
 * 背景：模板（temp.html）中可存在多个 <div class="js-view-edit">{{{字段名}}}</div>
 * 可编辑区，字段名随模板占位符而定且并不固定（例如 nav_data / business_html_data）。
 * 传给本组件的 docHtml 是 Handlebars 渲染后的输出——占位符已被替换为真实内容，
 * 因此无法再从 .js-view-edit 容器内直接读到字段名，只能通过「内容反向匹配」确定：
 * 渲染后的每个 .js-view-edit 容器内容，恰好等于 rawRecordData 中对应字段的值，
 * 故将容器内容与 rawRecordData 各字段值做归一化比对即可还原字段名。
 *
 * 返回顺序与 .js-view-edit 在 docHtml 中出现的 DOM 顺序一致，正好与编辑器上报的
 * containers（同样按 DOM 顺序序列化）按索引一一对应。
 *
 * @param html 渲染后的报告 HTML
 * @param record 应答记录数据（result 接口返回的 `a` 对象），其字段值即各可编辑区原始内容
 * @returns 按文档顺序排列的可编辑区字段名数组（可能为空）
 */
function extractEditableFields(
  html: string,
  record?: Record<string, unknown> | null,
): string[] {
  const fields: string[] = [];
  if (!html) return fields;
  // 匹配 <div class="js-view-edit"> ... </div>（class 属性顺序 / 多余空白均兼容）
  const containerRe =
    /<div[^>]*\bclass="[^"]*\bjs-view-edit\b[^"]*"[^>]*>([\s\S]*?)<\/div>/gi;

  // 预计算 rawRecordData 中「字符串字段」的归一化映射：归一化值 -> 字段名
  // （同一字段名保留第一个命中；字段值相同的多个字段名由后到先覆盖，确保任一匹配都返回既有字段）
  const normToField = new Map<string, string>();
  if (record && typeof record === "object") {
    for (const [key, value] of Object.entries(record)) {
      if (typeof value === "string" && value.trim()) {
        normToField.set(normalizeForMatch(value), key);
      }
    }
  }

  let cm: RegExpExecArray | null;
  while ((cm = containerRe.exec(html)) !== null) {
    const inner = cm[1] ?? "";
    // 优先用内容反向匹配还原字段名；未匹配到时回退默认字段
    const matched = normToField.get(normalizeForMatch(inner));
    fields.push(matched || EDITABLE_FIELD);
  }
  return fields;
}

/**
 * 随手改 HTML 编辑器预览
 */
const SnapHtmlPreview = forwardRef<HTMLIFrameElement, SnapHtmlPreviewProps>(
  function SnapHtmlPreview(
    {
      docHtml,
      title,
      onLoad,
      rawRecordData,
      resultId,
      onApplySuccess,
    }: SnapHtmlPreviewProps,
    ref: Ref<HTMLIFrameElement>,
  ) {
    /** 供 message 回调访问最新 props，避免监听器反复重建 */
    const propsRef = useRef({ rawRecordData, resultId, onApplySuccess });
    propsRef.current = { rawRecordData, resultId, onApplySuccess };

    /** 仅当 docHtml 变化时重新打包编辑器页面 */
    const srcDoc = useMemo(
      () => buildSnapEditorHtml(docHtml, title),
      [docHtml, title],
    );

    /**
     * 按文档顺序缓存「可编辑区字段名列表」，供确认替换时索引映射使用。
     * 依赖 docHtml 与 rawRecordData：用渲染后的 docHtml 中各可编辑区原始内容，
     * 反向匹配 rawRecordData 的字符串字段值以还原字段名。
     */
    const editableFields = useMemo(
      () => extractEditableFields(docHtml, rawRecordData),
      [docHtml, rawRecordData],
    );

    /** 记录最新 iframe DOM 节点，供 message 回调发给子帧 */
    const frameRef = useRef<HTMLIFrameElement | null>(null);

    /**
     * 处理编辑器 iframe 上报的 AI 调试请求：
     * 调用后端 AI 改写接口，收集流式结果，再回传给编辑器。
     */
    useEffect(() => {
      const onMessage = (e: MessageEvent) => {
        // 只处理来自本组件 iframe 的上报，避免外部消息干扰
        if (
          e.source !== frameRef.current?.contentWindow ||
          !e.data
        ) {
          return;
        }
        const iframe = frameRef.current;
        // 该 iframe 使用 srcDoc + allow-same-origin，其文档与父页面同源，
        // 因此将 targetOrigin 限定为父页面自身来源，避免将消息发送给任意来源。
        const targetOrigin = window.location.origin;
        const send = (payload: Record<string, unknown>) => {
          iframe?.contentWindow?.postMessage(payload, targetOrigin);
        };

        // ---- AI 调试「确认替换」：更新业务字段并调用保存接口 ----
        if (e.data.type === "SNAP_AI_APPLY") {
          const { containers } = e.data.payload || {};
          const containersList = Array.isArray(containers)
            ? (containers as { html?: unknown }[])
            : [];
          const cur = propsRef.current;
          const record = cur.rawRecordData;
          const idKey = cur.resultId;

          if (record && typeof record === "object") {
            // 模板中可存在多个可编辑区（.js-view-edit），字段名由模板占位符决定且并不固定
            // （例如 nav_data / business_html_data）。编辑器上报的 containers 按文档顺序
            // 对应各可编辑区，此处按索引将每个容器内容写回 rawRecordData 的对应字段：
            //   - editableFields[index] 存在则使用该字段名（与 containers 索引一一对应）；
            //   - 未解析到 / 索引越界则回退到默认字段 business_html_data 兜底。
            containersList.forEach((container, index) => {
              const fieldName = editableFields[index] || EDITABLE_FIELD;
              record[fieldName] = String(container?.html ?? "");
            });
          }

          if (!idKey || !record) {
            send({
              type: "SNAP_AI_SAVE_ERROR",
              message: "缺少 resultId 或应答记录数据，无法保存",
            });
            return;
          }

          const answer = JSON.stringify(record);
          saveAnswerRecord({ idKey, answer })
            .then((ok) => {
              console.log("[SnapHtmlPreview] saveAnswerRecord result:", ok);
              if (ok) {
                cur.onApplySuccess?.();
                send({ type: "SNAP_AI_APPLIED", message: "替换已保存" });
              } else {
                send({ type: "SNAP_AI_SAVE_ERROR", message: "保存接口调用失败" });
              }
            })
            .catch((err: Error) => {
              send({
                type: "SNAP_AI_SAVE_ERROR",
                message: err?.message || "保存失败",
              });
            });
          return;
        }

        // ---- AI 调试请求：调用 AI 改写接口生成新块 ----
        if (e.data.type !== "SNAP_AI_REQUEST") {
          return;
        }

        const { blockHtml, prompt } = e.data.payload || {};
        if (!blockHtml || !prompt) {
          send({ type: "SNAP_AI_ERROR", message: "请求参数缺失" });
          return;
        }

        const aiInput = buildSnapAiInput(
          String(prompt),
          String(blockHtml),
          extractGlobalStyles(docHtml),
        );

        fetchSnapAiHtml(aiInput)
          .then((html) => {
            if (html) {
              send({ type: "SNAP_AI_RESULT", payload: { html } });
            } else {
              // AI 返回空内容，视为删除当前选中的报告块
              send({ type: "SNAP_AI_RESULT", payload: { html: "", deleted: true } });
            }
          })
          .catch((err: Error) => {
            send({
              type: "SNAP_AI_ERROR",
              message: err?.message || "AI 调试失败",
            });
          });
      };

      window.addEventListener("message", onMessage);

      return () => window.removeEventListener("message", onMessage);
    }, [docHtml, editableFields]);
    return (
      <div className={styles.htmlPreviewWrapper}>
        <iframe
          ref={(node) => {
            frameRef.current = node;
            if (typeof ref === "function") {
              ref(node);
            } else if (ref) {
              (ref as MutableRefObject<HTMLIFrameElement | null>).current = node;
            }
          }}
          srcDoc={srcDoc}
          className={styles.previewIframe}
          title="HTML 编辑器"
          sandbox="allow-scripts allow-same-origin"
          onLoad={onLoad}
        />
      </div>
    );
  },
);

export default SnapHtmlPreview;
