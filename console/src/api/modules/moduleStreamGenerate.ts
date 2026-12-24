/**
 * 报告模块在线流式生成 API
 *
 * 背景：点击「经营方案」触发重试接口 /cust-business/cust/generate-html 时，
 * 若该方案尚未生成，返回体中会携带 moduleResultList（待在线生成的模块清单）。
 * 对 needRerun=true 的模块，调用 aplus 网关的工作流流式接口
 * （responseMode=streaming，SSE 返回），将流式内容逐段回填到报告
 * iframe 中 data-target-id=moduleId 的占位节点。
 *
 * 请求地址统一走相对路径前缀 /api/module-stream（与 /api/hq-market 等接口一致），
 * 本地联调由 vite.config.ts 的 dev proxy 转发到 aplus 网关测试环境，
 * 生产环境由部署网关（nginx 等）配置转发。
 *
 * API-Key 不在代码中硬编码，统一从运行时配置 window.__env__.moduleStreamApiKey 读取
 * （本地写入 console/dist/env-grey-control.js，线上由部署配置文件写入对应环境 key）。
 * 环境标签（tag=dev/prd）依据当前站点域名自动判断，含 uat/dev/test/st 或 localhost 用测试环境，默认生产。
 */

// ==================== 类型定义 ====================

/** generate-html 返回的待生成模块项 */
export interface ModuleResultItem {
  /** 模块 id，与报告 HTML 中占位节点的 data-target-id 对应 */
  moduleId: string;
  /** 模块类型：model / lightApp / mixApp */
  moduleType?: string | null;
  /** 是否命中缓存（命中则无需在线生成） */
  hitCache?: boolean;
  /** 是否需要重新生成（true 才调用流式接口） */
  needRerun?: boolean;
  /** 在线生成接口的入参（透传给网关工作流 inputParams） */
  params?: Record<string, unknown> | null;
}

/** 流式接口请求体（inputParams 为 generate-html 返回的 params） */
export interface ModuleStreamRequest {
  inputParams: Record<string, unknown>;
  openId?: string;
  responseMode?: "streaming";
}

/** 流式接口 SSE 事件中解析出的增量内容 */
export interface ModuleStreamChunk {
  /** 本段增量文本（已合并 answer 数组中所有 text 项的 content） */
  delta: string;
  /** operate 类型：append=追加；其他（replace/finish 等）仅透传 */
  operate: string;
}

export interface StreamModuleGenerateOptions {
  /** 每收到一段增量内容回调（已按 SSE 事件粒度合并） */
  onChunk?: (chunk: ModuleStreamChunk) => void;
  /** 中断信号（组件卸载 / 切换报告时终止流） */
  signal?: AbortSignal;
}

// ==================== 环境配置 ====================

interface ModuleStreamGatewayConfig {
  /** 请求地址前缀（相对路径，由 vite dev proxy / 部署网关转发） */
  basePath: string;
  /** 环境标签：dev=测试，prd=生产 */
  tag: "dev" | "prd";
  apiKey: string;
}

/**
 * 相对路径前缀：与 /api/hq-market 等接口保持一致。
 * 本地由 vite.config.ts 的 dev proxy 转发到 aplus 网关测试环境，
 * 生产由部署网关（nginx 等）转发，前端不再写死网关域名。
 */
const MODULE_STREAM_BASE_PATH = "/api/module-stream";

/**
 *  !!!!!!!!!需手动替换id
 *  */
/** 模块在线流式生成工作流接口路径（app id 固定，tag 由环境决定） */
const WORKFLOW_PATH =
  "/openapi/runtime/app/xxyy/tag/{tag}/workflow/run/WWFT";

/**
 *  !!!!!!!!!需手动替换id
 *  */
/** 单模块 HTML 上报（持久化）工作流接口路径（app id 固定，tag 由环境决定） */
const MODULE_HTML_REPORT_PATH =
  "/openapi/runtime/app/xxyy/tag/{tag}/workflow/run/WWFYW";

const UAT_CONFIG: ModuleStreamGatewayConfig = {
  basePath: MODULE_STREAM_BASE_PATH,
  tag: "dev",
  // API-Key 不在代码中硬编码，统一从运行时配置 window.__env__.moduleStreamApiKey 读取
  apiKey: "",
};

const PRD_CONFIG: ModuleStreamGatewayConfig = {
  basePath: MODULE_STREAM_BASE_PATH,
  tag: "prd",
  // API-Key 不在代码中硬编码，统一从运行时配置 window.__env__.moduleStreamApiKey 读取
  apiKey: "",
};

// 运行时配置：在既有 window.__env__ 类型基础上扩展读取，不覆盖全局声明
interface ModuleStreamRuntimeEnv {
  baseUrl?: string;
  /** 模块流式生成请求前缀覆盖（相对路径或完整地址，一般无需配置） */
  moduleStreamBaseUrl?: string;
  /** 模块流式生成网关 API-Key 覆盖 */
  moduleStreamApiKey?: string;
}
/**
 * 获取网关配置。
 * 优先级：运行时 API-Key 覆盖 > 依据 API baseUrl 判断环境（含 uat/dev 用测试配置）> 生产。
 * 请求地址始终使用相对路径前缀，不再依赖写死的网关域名。
 */
export function getModuleStreamGatewayConfig(): ModuleStreamGatewayConfig {
  const runtime = (typeof window !== "undefined"
    ? (window as unknown as { __env__?: ModuleStreamRuntimeEnv }).__env__
    : undefined);
  const apiBase = window.location.origin;
  const isUat = /dev|test|st/i.test(apiBase) || /localhost/.test(apiBase);
  const base = isUat ? UAT_CONFIG : PRD_CONFIG;
  return {
    basePath: runtime?.moduleStreamBaseUrl || base.basePath,
    tag: base.tag,
    apiKey: runtime?.moduleStreamApiKey || base.apiKey,
  };
}

// ==================== SSE 解析 ====================

/**
 * 从 SSE 事件 JSON 中提取增量内容。
 * 结构：data.output.msg.operate + data.output.msg.answer[].data.content（type=text）。
 * 返回 null 表示该事件不携带文本增量。
 */
function extractChunkFromEvent(eventJson: unknown): ModuleStreamChunk | null {
  try {
    const obj = eventJson as {
      data?: {
        output?: {
          msg?: {
            operate?: string;
            answer?: Array<{
              type?: string;
              data?: { content?: string };
            }>;
          };
        };
      };
    };
    const msg = obj?.data?.output?.msg;
    if (!msg || !Array.isArray(msg.answer)) {
      return null;
    }
    const delta = msg.answer
      .filter((item) => item?.type === "text" && item.data?.content)
      .map((item) => item.data!.content as string)
      .join("");
    return { delta, operate: msg.operate || "append" };
  } catch {
    return null;
  }
}

/**
 * 解析 SSE 原始文本流，逐事件回调。
 * 兼容两种格式：
 *  1. `data: {json}`（data 与内容同行）
 *  2. `data:` 换行后接 `{json}`（说明文档示例格式）
 */
function parseSseText(
  text: string,
  onEvent: (json: unknown) => void,
): void {
  const lines = text.split(/\r?\n/);
  let pendingData = false;
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      pendingData = false;
      continue;
    }
    if (line === "data:") {
      pendingData = true;
      continue;
    }
    if (line.startsWith("data:")) {
      const payload = line.slice(5).trim();
      if (payload) {
        try {
          onEvent(JSON.parse(payload));
        } catch {
          /* 忽略无法解析的事件 */
        }
      }
      continue;
    }
    if (pendingData && line.startsWith("{")) {
      pendingData = false;
      try {
        onEvent(JSON.parse(line));
      } catch {
        /* 忽略无法解析的事件 */
      }
    }
  }
}

// ==================== 流式生成接口 ====================

/**
 * 调用模块在线流式生成接口。
 *
 * @param inputParams generate-html 返回的模块 params（原样放入 inputParams）
 * @param options onChunk 增量回调 / signal 中断信号
 * @returns 全量生成内容（所有 append 增量按序拼接）
 */
export async function streamModuleGenerate(
  inputParams: Record<string, unknown>,
  options: StreamModuleGenerateOptions = {},
): Promise<string> {
  const config = getModuleStreamGatewayConfig();
  // 相对路径前缀 + 工作流路径（tag 由环境决定），由 dev proxy / 部署网关转发
  const url = `${config.basePath}${WORKFLOW_PATH.replace("{tag}", config.tag)}`;
  /**
   * !!!!! 需手动替换openId
   */
  const body: ModuleStreamRequest = {
    inputParams,
    openId: "BBFFXX",
    responseMode: "streaming",
  };

  const response = await fetch(url, {
    method: "POST",
    headers: {
      "API-Key": config.apiKey,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    signal: options.signal,
  });

  if (!response.ok || !response.body) {
    throw new Error(`模块流式生成接口请求失败：HTTP ${response.status}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let full = "";

  // eslint-disable-next-line no-constant-condition
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    // SSE 事件以空行分隔，按事件粒度切分处理，剩余不完整部分留在 buffer
    const events = buffer.split(/\r?\n\r?\n/);
    buffer = events.pop() ?? "";
    for (const eventText of events) {
      parseSseText(eventText, (json) => {
        const chunk = extractChunkFromEvent(json);
        if (chunk && chunk.delta) {
          if (chunk.operate === "append" || chunk.operate === "replace") {
            if (chunk.operate === "replace") {
              full = chunk.delta;
            } else {
              full += chunk.delta;
            }
            options.onChunk?.(chunk);
          }
        }
      });
    }
  }

  // 处理尾部残留
  if (buffer.trim()) {
    parseSseText(buffer, (json) => {
      const chunk = extractChunkFromEvent(json);
      if (chunk && chunk.delta && chunk.operate === "append") {
        full += chunk.delta;
        options.onChunk?.(chunk);
      }
    });
  }

  return full;
}

// ==================== 单模块 HTML 上报（持久化） ====================

/** 单模块 HTML 上报接口返回体 */
export interface ModuleHtmlReportResponse {
  returnCode?: string | null;
  errorMsg?: string | null;
  data?: unknown;
}

/**
 * 单模块 HTML 上报（持久化保存）。
 *
 * 流式生成并回填到报告 iframe 后调用，将渲染后的模块 HTML 文本回传后端保存。
 * inputParams 复用模块在线流式生成接口的 params，并新增 htmlRes 字段承载
 * 流式生成的 HTML 文本（同时覆盖 inputParams 顶层的 resultId / htmlRes）。
 *
 * @param params 模块在线流式生成接口的 params（generate-html 返回的模块 params）
 * @param htmlRes 流式生成并渲染后的模块 HTML 文本
 * @returns 接口返回体；网络异常时抛出错误
 */
export async function reportModuleHtml(
  params: Record<string, unknown>,
  htmlRes: string,
  resultId: string | undefined
): Promise<ModuleHtmlReportResponse> {
  const config = getModuleStreamGatewayConfig();
  const url = `${config.basePath}${MODULE_HTML_REPORT_PATH.replace(
    "{tag}",
    config.tag,
  )}`;

  const inputParams: Record<string, unknown> = {
    ...params,
    // 顶层 resultId / htmlRes 与 params 内层保持一致，便于后端读取
    resultId,
    htmlRes,
    params: {
      ...((params.params as Record<string, unknown> | undefined) ?? {}),
      resultId,
    },
  };
  /**
   * !!!!! 需手动替换openId
   */
  const body = {
    inputParams,
    openId: "8F8F8",
    responseMode: "streaming",
  };

  const response = await fetch(url, {
    method: "POST",
    headers: {
      "API-Key": config.apiKey,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });

  if (!response.ok) {
    throw new Error(`单模块 HTML 上报接口请求失败：HTTP ${response.status}`);
  }

  // 接口按 JSON 返回；流式模式下也可能为 SSE，尽量兼容解析
  const text = await response.text();
  const trimmed = text.trim();
  if (!trimmed) {
    return { returnCode: "SUC0000", errorMsg: null, data: null };
  }
  try {
    return JSON.parse(trimmed) as ModuleHtmlReportResponse;
  } catch {
    // 非纯 JSON（如 SSE 包裹），尝试从 data: 行中提取首个 JSON
    const match = trimmed.match(/\{[\s\S]*\}/);
    if (match) {
      try {
        return JSON.parse(match[0]) as ModuleHtmlReportResponse;
      } catch {
        /* 忽略解析失败 */
      }
    }
    return { returnCode: null, errorMsg: null, data: trimmed };
  }
}
