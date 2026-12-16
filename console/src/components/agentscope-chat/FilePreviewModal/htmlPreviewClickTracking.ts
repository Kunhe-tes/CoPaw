import { message } from "antd";
import type {
  HtmlTrackerPayloadType,
  HtmlPreviewTemplateType,
  HtmlPreviewListSnapshotPayload,
} from "@/api/types/htmlPreviewEvents";
import type { ModuleResultItem } from "@/api/modules/moduleStreamGenerate";

export interface HtmlPreviewClickMetadata {
  cronTaskId?: string | null;
  cronTaskName?: string | null;
  fileUrl: string;
  fileName?: string | null;
  listKey?: string | null;
  listName?: string | null;
  defaultCustomerInfo?: Record<string, string> | null;
  traceId?: string;
  templateId?: string | null;
  resultId?: string | null;
  rootTemplateId?: string | null;
  rootResultId?: string | null;
  templateType?: HtmlPreviewTemplateType | null;
  pageSource?: string;
  platformSource?: string;
}

export type HtmlPreviewClickReporter = (
  payload: HtmlTrackerPayloadType,
) => Promise<unknown> | unknown;

export type HtmlPreviewListSnapshotReporter = (
  payload: HtmlPreviewListSnapshotPayload,
) => Promise<unknown> | unknown;

export interface NestedHtmlPreviewRequest {
  fileUrl: string;
  fileName: string;
  listKey: string;
  listName: string;
  customerInfo: Record<string, string> | null;
  custUid: string;
  /** 待在线生成的模块清单（needRerun=true 的模块需前端调用流式接口生成并回填占位节点） */
  moduleResultList?: ModuleResultItem[] | null;
}

const CLICKABLE_SELECTOR = "button,a,[role='button'],[data-track-id]";
const NESTED_PREVIEW_SELECTOR = "a[data-preview-modal='true']";
const CUSTOMER_DATA_PREFIX = "customer";
const CUSTOMER_INFO_DATA_KEY = "customerInfo";

// 从 URL 中提取 resultId 和 templateId 的正则表达式
const RESULT_ID_REGEX = /[?&]resultId=([^&]+)/i;
const TEMPLATE_ID_REGEX = /[?&]templateId=([^&]+)/i;

function extractResultIdFromUrl(url: string): string | null {
  const match = url.match(RESULT_ID_REGEX);
  return match ? match[1] : null;
}

function extractTemplateIdFromUrl(url: string): string | null {
  const match = url.match(TEMPLATE_ID_REGEX);
  return match ? match[1] : null;
}
const CUSTOMER_NAME_HEADER_PATTERN = /^(客户姓名|客户名称|姓名)$/;
const CUSTOMER_INFO_ALLOWED_KEYS = new Set([
  "customer_id",
  "customer_name",
  "name",
  "客户姓名",
  "客户名称",
  "姓名",
]);

function normalizeText(value: string | null | undefined, maxLength: number) {
  const normalized = value?.replace(/\s+/g, " ").trim() || "";
  return normalized ? normalized.slice(0, maxLength) : null;
}

function normalizeKey(value: string) {
  return value
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .replace(/[\s-]+/g, "_")
    .toLowerCase();
}

function normalizeCustomerDatasetKey(key: string) {
  const rawKey = key.replace(CUSTOMER_DATA_PREFIX, "") || key;
  const normalizedKey = normalizeKey(rawKey);
  return normalizedKey === "id" ? "customer_id" : normalizedKey;
}

function getElementName(element: HTMLElement, buttonText: string | null) {
  return normalizeText(
    element.dataset.trackName ||
    element.getAttribute("aria-label") ||
    element.getAttribute("title") ||
    element.getAttribute("name") ||
    buttonText,
    255,
  );
}

function getClassFallbackId(
  element: HTMLElement,
  buttonText: string | null,
) {
  if (buttonText?.includes("查看方案")) {
    return "plan";
  }
  if (element.classList.contains("phone")) {
    return "phone";
  }
  if (element.classList.contains("link-btn")) {
    return "insight";
  }
  return null;
}

function getButtonType(
  element: HTMLElement,
  buttonId: string | null,
  buttonName: string | null,
  buttonText: string | null,
) {
  const normalizedId = (buttonId || "").toLowerCase();
  if (
    normalizedId.includes("plan") ||
    buttonName?.includes("查看方案") ||
    buttonText?.includes("查看方案")
  ) {
    return "plan";
  }
  if (
    element.classList.contains("phone") ||
    normalizedId.includes("phone") ||
    buttonName?.includes("电访") ||
    buttonName?.includes("电话访问") ||
    buttonText?.includes("电访") ||
    buttonText?.includes("电话访问")
  ) {
    return "phone";
  }
  if (
    element.classList.contains("link-btn") ||
    normalizedId.includes("insight") ||
    buttonName?.includes("洞察") ||
    buttonText?.includes("洞察")
  ) {
    return "insight";
  }
  return "other";
}

function parseCustomerInfoJson(value: string | undefined) {
  if (!value) {
    return null;
  }
  try {
    const parsed = JSON.parse(value) as Record<string, unknown>;
    return Object.fromEntries(
      Object.entries(parsed)
        .map(([key, item]) => [
          normalizeKey(key),
          item == null ? null : normalizeText(String(item), 512),
        ])
        .filter(
          (entry): entry is [string, string] =>
            Boolean(entry[1]) && CUSTOMER_INFO_ALLOWED_KEYS.has(entry[0]),
        ),
    );
  } catch {
    return null;
  }
}

function getStructuredCustomerInfo(element: HTMLElement) {
  const candidate = element.closest<HTMLElement>(
    `[data-customer-info],tr,[data-customer-name]`,
  );
  if (!candidate) {
    return null;
  }

  const jsonInfo = parseCustomerInfoJson(candidate.dataset[CUSTOMER_INFO_DATA_KEY]);
  if (jsonInfo && Object.keys(jsonInfo).length > 0) {
    return jsonInfo;
  }

  const entries = Object.entries(candidate.dataset)
    .filter(
      ([key, value]) =>
        key !== CUSTOMER_INFO_DATA_KEY &&
        key.startsWith(CUSTOMER_DATA_PREFIX) &&
        CUSTOMER_INFO_ALLOWED_KEYS.has(normalizeCustomerDatasetKey(key)) &&
        Boolean(normalizeText(value, 512)),
    )
    .map(([key, value]) => [
      normalizeCustomerDatasetKey(key),
      normalizeText(value, 512),
    ])
    .filter((entry): entry is [string, string] => Boolean(entry[1]));

  return entries.length > 0 ? Object.fromEntries(entries) : null;
}

function getTableHeaders(row: HTMLTableRowElement) {
  const table = row.closest("table");
  const headerCells = table
    ? Array.from(table.querySelectorAll("thead th"))
    : [];
  const fallbackHeaderCells =
    headerCells.length > 0
      ? headerCells
      : Array.from(table?.querySelectorAll("tr:first-child th") || []);

  return fallbackHeaderCells.map((cell, index) => {
    const text = normalizeText(cell.textContent, 64);
    return text || `column_${index + 1}`;
  });
}

function getFallbackCustomerInfoFromRow(element: HTMLElement) {
  const row = element.closest("tr");
  if (!row || row.tagName !== "TR") {
    return null;
  }

  const headers = getTableHeaders(row);
  const cells = Array.from(row.children).filter((cell) =>
    ["TD", "TH"].includes(cell.tagName),
  );
  const entries = cells
    .map((cell, index) => {
      const header = headers[index] || `column_${index + 1}`;
      if (!CUSTOMER_NAME_HEADER_PATTERN.test(header)) {
        return null;
      }
      const value = normalizeText(cell.textContent, 512);
      return value ? [header, value] : null;
    })
    .filter((entry): entry is [string, string] => Boolean(entry));

  return entries.length > 0 ? Object.fromEntries(entries) : null;
}

function getCustomerInfo(element: HTMLElement) {
  return (
    getStructuredCustomerInfo(element) ||
    getFallbackCustomerInfoFromRow(element)
  );
}

function getListKey(metadata: HtmlPreviewClickMetadata) {
  return metadata.listKey || metadata.fileUrl;
}

function getListName(metadata: HtmlPreviewClickMetadata) {
  return metadata.listName || metadata.fileName || metadata.fileUrl;
}

function getCustomerIdentity(customerInfo: Record<string, string> | null) {
  const info = customerInfo || {};
  return {
    customerId: info.customer_id || null,
    customerName:
      info.name ||
      info.customer_name ||
      info["客户姓名"] ||
      info["客户名称"] ||
      info["姓名"] ||
      null,
  };
}

function getFileNameFromUrl(url: string) {
  try {
    const urlObj = new URL(url, window.location.origin);
    const fileName = urlObj.pathname.split("/").pop();
    if (!fileName) {
      return "preview.html";
    }
    try {
      return decodeURIComponent(fileName);
    } catch {
      return fileName;
    }
  } catch {
    return url.split(/[?#]/)[0].split("/").pop() || "preview.html";
  }
}

// 检测链接是否为动态渲染链接（包含 resultId 和 templateId）
function isDynamicRenderLink(link: HTMLAnchorElement): boolean {
  const href = link.getAttribute("href") || link.href;
  return !!(extractResultIdFromUrl(href) && extractTemplateIdFromUrl(href));
}

function resolveNestedPreviewUrl(
  link: HTMLAnchorElement,
  metadata: HtmlPreviewClickMetadata,
) {
  const rawHref = link.getAttribute("href") || link.href;
  try {
    return new URL(rawHref, metadata.fileUrl).toString();
  } catch {
    return link.href || rawHref;
  }
}

export function buildHtmlPreviewClickPayload(
  element: HTMLElement,
  metadata: HtmlPreviewClickMetadata,
  clickedAt: Date = new Date(),
): HtmlTrackerPayloadType | null {
  const buttonText = normalizeText(element.textContent, 512);
  const buttonId = normalizeText(
    element.dataset.trackId ||
    element.id ||
    element.getAttribute("name") ||
    getClassFallbackId(element, buttonText) ||
    buttonText,
    255,
  );
  const buttonName = getElementName(element, buttonText);
  const customerInfo =
    getCustomerInfo(element) || metadata.defaultCustomerInfo || null;
  const customerIdentity = getCustomerIdentity(customerInfo);

  if (!buttonId && !buttonName && !buttonText) {
    return null;
  }
  const template_type: HtmlPreviewTemplateType = metadata.rootTemplateId
    ? "sub"
    : "main";
  return {
    cron_task_id: metadata.cronTaskId || null,
    cron_task_name: metadata.cronTaskName || null,
    file_url: metadata.fileUrl,
    file_name: metadata.fileName || null,
    list_key: getListKey(metadata),
    list_name: getListName(metadata),
    button_id: buttonId,
    button_name: buttonName,
    button_text: buttonText,
    button_type: getButtonType(element, buttonId, buttonName, buttonText),
    customer_id: customerIdentity.customerId,
    customer_name: customerIdentity.customerName,
    customer_info: customerInfo,
    clicked_at: clickedAt.toISOString(),
    trace_id: metadata.traceId || null,
    template_id: metadata.templateId ? parseInt(metadata.templateId, 10) : null,
    result_id: metadata.resultId || null,
    event_type: "button_click",
    template_type: metadata.templateType || template_type,
    page_source: metadata.pageSource || 'default',
    platform_source: metadata.platformSource || 'default'
  };
}

export function buildHtmlPreviewListSnapshotPayload(
  doc: Document,
  metadata: HtmlPreviewClickMetadata,
  snapshotAt: Date = new Date(),
): HtmlPreviewListSnapshotPayload | null {
  const HTMLElementCtor = doc.defaultView?.HTMLElement || HTMLElement;

  const rows = Array.from(doc.querySelectorAll("tr"));
  const customers = rows
    .map((row) => {
      if (!(row instanceof HTMLElementCtor)) {
        return null;
      }
      if (
        row.closest("thead") ||
        (row.querySelector("th") && !row.querySelector("td"))
      ) {
        return null;
      }
      const customerInfo = getCustomerInfo(row);
      const { customerId, customerName } = getCustomerIdentity(customerInfo);
      if (!customerId && !customerName) {
        return null;
      }
      return {
        customer_id: customerId,
        customer_name: customerName || "未知客户",
        extra_info: customerInfo,
      };
    })
    .filter(
      (
        item,
      ): item is {
        customer_id: string | null;
        customer_name: string;
        extra_info: Record<string, string> | null;
      } => Boolean(item),
    );

  if (customers.length === 0) {
    return null;
  }

  return {
    cron_task_id: metadata.cronTaskId || null,
    cron_task_name: metadata.cronTaskName || null,
    list_key: getListKey(metadata),
    list_name: getListName(metadata),
    file_url: metadata.fileUrl,
    file_name: metadata.fileName || null,
    customers,
    snapshot_at: snapshotAt.toISOString(),
  };
}

export interface HtmlPreviewGenerateHtmlParams {
  resultId: string;
  forceRerun?: boolean;
}

/** generate-html 触发生成的返回：needsGeneration + 待在线生成的模块清单 */
export interface HtmlPreviewGenerateHtmlResult {
  needsGeneration: boolean;
  moduleResultList?: ModuleResultItem[] | null;
}

export function attachHtmlPreviewClickTracker(params: {
  iframe: HTMLIFrameElement;
  metadata: HtmlPreviewClickMetadata;
  reporter: HtmlPreviewClickReporter;
  listSnapshotReporter?: HtmlPreviewListSnapshotReporter;
  onOpenNestedPreview?: (preview: NestedHtmlPreviewRequest) => void;
  getTemplateName?: (templateId: number) => string | undefined;
  /** 动态渲染链接：打开嵌套预览前触发生成报告接口；
   * 返回 needsGeneration=true 表示报告需后台重新生成，应提示用户且不打开嵌套预览；
   * moduleResultList 为待在线生成的模块清单（needRerun=true 的模块需流式生成并回填） */
  triggerHtmlGeneration?: (
    payload: HtmlPreviewGenerateHtmlParams,
    hideLoading: () => void
  ) => Promise<HtmlPreviewGenerateHtmlResult | null>;
}): () => void {
  const doc = params.iframe.contentDocument;
  const view = doc?.defaultView;
  if (!doc || !view) {
    return () => { };
  }

  // 屏蔽「随手改」SnapEdit 可视化编辑器页面（snap-editor/snapHtmlEditor.ts 生成，含 #shell/#blockBar 外壳）的点击埋点
  if (
    doc.querySelector("#blockBar") ||
    doc.querySelector("#shell") ||
    doc.querySelector("#aiPanel")
  ) {
    return () => { };
  }

  if (params.listSnapshotReporter) {
    const snapshotPayload = buildHtmlPreviewListSnapshotPayload(
      doc,
      params.metadata,
    );
    if (snapshotPayload) {
      try {
        void Promise.resolve(
          params.listSnapshotReporter(snapshotPayload),
        ).catch((error) => {
          console.warn("Failed to record HTML preview list snapshot:", error);
        });
      } catch (error) {
        console.warn("Failed to record HTML preview list snapshot:", error);
      }
    }
  }

  // 从点击事件中解析出可点击元素；导航栏（.nav-item）点击返回 null
  const resolveClickedElement = (
    event: MouseEvent,
  ): HTMLElement | null => {
    const target = event.target;
    if (!(target instanceof view.Element)) {
      return null;
    }
    const element = target.closest(CLICKABLE_SELECTOR);
    if (!(element instanceof view.HTMLElement)) {
      return null;
    }
    // 导航栏点击事件不记录
    if (element.closest(".nav-item")) {
      return null;
    }
    return element;
  };

  // 上报点击埋点（异步，不阻断后续流程）
  const reportClickEvent = (element: HTMLElement) => {
    const payload = buildHtmlPreviewClickPayload(element, params.metadata);
    if (!payload) {
      return null;
    }
    try {
      void Promise.resolve(params.reporter(payload)).catch((error) => {
        console.warn("Failed to record HTML preview click:", error);
      });
    } catch (error) {
      console.warn("Failed to record HTML preview click:", error);
    }
    return payload;
  };

  // 解析嵌套预览链接目标信息（URL、文件名、客户信息、resultId）
  const resolveNestedPreviewTarget = (
    element: HTMLElement,
    nestedPreviewLink: Element | null,
  ): {
    url: string;
    fileName: string;
    customerInfo: Record<string, string> | null;
    resultId: string | null;
  } | null => {
    const anchor = element.closest("a");
    if (anchor && isDynamicRenderLink(anchor)) {
      // 动态渲染链接：从 href 中提取 URL 并获取模板名称
      const href = anchor.getAttribute("href") || anchor.href;
      const templateId = extractTemplateIdFromUrl(href);
      const fileName =
        href.split("?")[0]?.split("/").pop() || "preview.html";
      let resultId: string | null = null;
      try {
        const urlObj = new URL(href);
        resultId =
          anchor.getAttribute("data-result-id") ||
          urlObj.searchParams.get("resultId") ||
          null;
      } catch {
        resultId = extractResultIdFromUrl(href);
      }
      // 如果提供了 getTemplateName 回调，使用它获取模板名称
      const previewFileName =
        (templateId &&
          params.getTemplateName &&
          params.getTemplateName(parseInt(templateId, 10))) ||
        fileName;
      return {
        url: href,
        fileName: previewFileName,
        customerInfo: getCustomerInfo(element),
        resultId,
      };
    }

    if (
      nestedPreviewLink instanceof view.HTMLAnchorElement &&
      nestedPreviewLink.href
    ) {
      // data-preview-modal 属性链接
      const url = resolveNestedPreviewUrl(
        nestedPreviewLink,
        params.metadata,
      );
      return {
        url,
        fileName: getFileNameFromUrl(url),
        customerInfo: null,
        resultId: null,
      };
    }

    return null;
  };


  // 打开嵌套预览
  const openNestedPreview = (
    target: {
      url: string;
      fileName: string;
      customerInfo: Record<string, string> | null;
      resultId: string | null;
    },
    payload: HtmlTrackerPayloadType,
    moduleResultList?: ModuleResultItem[] | null,
  ) => {
    params.onOpenNestedPreview?.({
      fileUrl: target.url,
      fileName: target.fileName,
      listKey: payload.list_key || getListKey(params.metadata),
      listName: payload.list_name || getListName(params.metadata),
      customerInfo: payload.customer_info || null,
      custUid: target.customerInfo?.customer_id || null,
      moduleResultList: moduleResultList ?? null,
    });
  };

  // 正在等待 generate-html 接口返回的元素集合，用于防止重复点击
  const pendingGenerationElements = new Set<HTMLElement>();

  // 给元素设置/移除 loading 态样式（降低透明度 + 禁用指针样式）
  const setLoadingState = (element: HTMLElement, loading: boolean) => {
    if (loading) {
      pendingGenerationElements.add(element);
      element.dataset.generating = "true";
      element.style.opacity = "0.6";
      element.style.pointerEvents = "none";
    } else {
      pendingGenerationElements.delete(element);
      delete element.dataset.generating;
      element.style.removeProperty("opacity");
      element.style.removeProperty("pointer-events");
    }
  };

  // 携带待生成模块清单时，延后打开嵌套预览的等待时长（毫秒）：
  // 给报告 HTML 预留加载/首屏渲染时间，避免嵌套预览打开后模块占位节点尚未就绪
  const MODULE_STREAM_PREVIEW_DELAY = 2000;

  // 动态渲染链接：先调用 /cust-business/cust/generate-html 检查/触发生成，
  // 请求期间给点击元素加 loading 态并防止重复点击，并展示外层全局 loading（antd message）；
  // 若接口返回 data.templateId 有效值（needsGeneration=true），说明该经营方案
  // 尚未生成、需后台重新生成，仅弹出提示且不打开嵌套预览；其余情况打开嵌套预览
  const openNestedPreviewAfterGeneration = (
    clickedElement: HTMLElement,
    target: {
      url: string;
      fileName: string;
      customerInfo: Record<string, string> | null;
      resultId: string | null;
    },
    payload: HtmlTrackerPayloadType,
  ) => {
    if (!params.triggerHtmlGeneration || !target.resultId) {
      openNestedPreview(target, payload);
      return;
    }

    // 请求期间禁用点击元素并防止重复点击
    setLoadingState(clickedElement, true);
    // 展示外层全局 loading（antd message），接口返回后关闭。
    // 注意：message.loading 返回的是 MessageType（可调用函数 + PromiseLike），
    // 关闭消息需直接调用该返回值（closeLoading()），不能当作 (show: boolean) => void 使用，
    // 否则会误调用 message 实例本身并触发 "Cannot read properties of null (reading 'message')"。
    const closeLoading = message.loading("正在为您生成报告，请稍候…", 0);
    const hideLoading = () => {
      closeLoading();
    };
    // 是否已安排「延后打开嵌套预览」：为 true 时 loading 态交由延后的
    // setTimeout 解除，finally 中不再提前解除，以保持延后期间的加载状态
    let delayedOpenScheduled = false;
    void params
      .triggerHtmlGeneration({ resultId: target.resultId }, hideLoading)
      .then((result) => {
        if (result?.needsGeneration) {
          // 携带待生成模块清单时，延后打开嵌套预览并在线流式生成模块内容；
          // 延后期间继续保持点击元素 loading 态，避免用户重复点击
          if (result.moduleResultList?.length) {
            delayedOpenScheduled = true;
            window.setTimeout(() => {
              openNestedPreview(target, payload, result.moduleResultList);
              // 嵌套预览已打开，解除点击元素 loading 态
              setLoadingState(clickedElement, false);
            }, MODULE_STREAM_PREVIEW_DELAY);
            return;
          }
          message.info("正在为您生成报告，预计3-5分钟完成。请稍后返回查看！");
          return;
        }
        openNestedPreview(target, payload);
      })
      .catch((error) => {
        console.warn("Failed to generate HTML preview:", error);
        openNestedPreview(target, payload);
      })
      .finally(() => {
        // 已安排延后打开时，loading 态由延后的 setTimeout 负责解除，
        // 此处不解除，以保持延后期间的加载状态
        if (!delayedOpenScheduled) {
          setLoadingState(clickedElement, false);
        }
      });
  };

  const handleClick = (event: MouseEvent) => {
    const element = resolveClickedElement(event);
    if (!element) {
      return;
    }

    // generate-html 请求进行中：阻止重复点击
    if (pendingGenerationElements.has(element)) {
      event.preventDefault();
      return;
    }

    const payload = reportClickEvent(element);
    if (!payload) {
      return;
    }

    // 处理嵌套预览 - 支持两种方式：
    // 1. 带 data-preview-modal="true" 属性的链接
    // 2. URL 中包含 resultId 和 templateId 的动态渲染链接
    if (!params.onOpenNestedPreview) {
      return;
    }

    const nestedPreviewLink = element.closest(NESTED_PREVIEW_SELECTOR);
    const target = resolveNestedPreviewTarget(element, nestedPreviewLink);
    if (!target) {
      return;
    }

    event.preventDefault();
    if (target.resultId) {
      openNestedPreviewAfterGeneration(element, target, payload);
    } else {
      openNestedPreview(target, payload);
    }
  };

  doc.addEventListener("click", handleClick, true);

  return () => doc.removeEventListener("click", handleClick, true);
}

// === Exposure Tracking (曝光埋点) ===

const VISIBLE_MONITOR_SELECTOR = '.js-view-monitor';
const EXPOSURE_THRESHOLD = 0.5;
const VIEWPORT_COVERAGE_THRESHOLD = 0.8;
const EXPOSURE_DURATION_MS = 2000;

export interface ExposureTrackerParams {
  iframe: HTMLIFrameElement;
  metadata: HtmlPreviewClickMetadata;
  reporter?: (payload: HtmlTrackerPayloadType) => void;
}
export interface HtmlPreviewExposureMetadata extends HtmlPreviewClickMetadata {
  sectionId?: string;
  sectionName?: string;
}
export function buildHtmlPreviewExposurePayload(
  metadata: HtmlPreviewExposureMetadata,
  clickedAt: Date = new Date(),
): HtmlTrackerPayloadType | null {
  // const buttonText = normalizeText(metadata.sectionName, 512);
  const customerInfo = metadata.defaultCustomerInfo || null;
  const customerIdentity = getCustomerIdentity(customerInfo);

  if (!metadata.sectionName) {
    return null;
  }
  const template_type: HtmlPreviewTemplateType = metadata.rootTemplateId
    ? "sub"
    : "main";
  return {
    cron_task_id: metadata.cronTaskId || null,
    cron_task_name: metadata.cronTaskName || null,
    file_url: metadata.fileUrl,
    file_name: metadata.fileName || null,
    list_key: getListKey(metadata),
    list_name: getListName(metadata),
    customer_id: customerIdentity.customerId,
    customer_name: customerIdentity.customerName,
    customer_info: customerInfo,
    clicked_at: clickedAt.toISOString(),
    trace_id: metadata.traceId || null,
    event_type: 'module_exposure',
    template_id: metadata.templateId ? parseInt(metadata.templateId, 10) : null,
    result_id: metadata.resultId || null,
    event_target_id: metadata.sectionId || null,
    event_target_name: metadata.sectionName || null,
    template_type: metadata.templateType || template_type,
    page_source: metadata.pageSource || 'default',
    platform_source: metadata.platformSource || 'default'
  };
}

export function attachHtmlPreviewExposureTracker(
  params: ExposureTrackerParams
): () => void {
  const { iframe, metadata, reporter } = params;
  const doc = iframe.contentDocument;
  if (!doc) return () => { };
  const elements = doc.querySelectorAll(VISIBLE_MONITOR_SELECTOR);
  if (!elements.length) {
    return () => { };
  }

  const elementStates = new Map<Element, {
    timer: ReturnType<typeof setTimeout> | null;
    reported: boolean;
  }>();

  const moduleExposureMap = new Map<string, boolean>();

  const viewportHeight = (doc.defaultView?.innerHeight || window.innerHeight);

  const isEffectivelyExposed = (entry: IntersectionObserverEntry): boolean => {
    if (!entry.isIntersecting) return false;
    if (entry.intersectionRatio >= EXPOSURE_THRESHOLD) return true;
    const visibleHeight = entry.intersectionRect.height;
    return visibleHeight / viewportHeight >= VIEWPORT_COVERAGE_THRESHOLD;
  };

  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        const el = entry.target as HTMLElement;
        const state = elementStates.get(el);
        const logData = parseDataLog(el);
        if (!state || (logData?.sectionId && moduleExposureMap.get(logData.sectionId)) || !logData.sectionId) return;

        if (isEffectivelyExposed(entry)) {
          if (!state.reported) {
            if (state.timer) {
              clearTimeout(state.timer);
            }
            state.timer = setTimeout(() => {
              const payload: HtmlTrackerPayloadType = buildHtmlPreviewExposurePayload({ ...metadata, ...logData });
              reporter?.(payload);
              moduleExposureMap.set(logData.sectionId, true);
              state.reported = true;
              state.timer = null;
            }, EXPOSURE_DURATION_MS);
          }
        } else if (!entry.isIntersecting) {
          if (state.timer) {
            clearTimeout(state.timer);
            state.timer = null;
          }
        }
      });
    },
    { threshold: [0, 0.1, 0.2, 0.3, 0.4, EXPOSURE_THRESHOLD] }
  );

  if (elements.length > 0) {
    elements.forEach((el) => {
      elementStates.set(el, { timer: null, reported: false });
      observer.observe(el);
    });
  }

  return () => {
    console.log('[Exposure] Stop tracking');
    observer.disconnect();
    if (elementStates) {
      elementStates.forEach((state) => {
        if (state.timer) clearTimeout(state.timer);
      });
    }
    elementStates.clear();
    moduleExposureMap.clear();
  };
}

function parseDataLog(el: Element): Record<string, string> {
  const sectionId = el.getAttribute('data-target-id');
  const sectionName = el.getAttribute('data-target-name');
  if (!sectionId || !sectionName) return {};
  try {
    return { sectionId, sectionName };
  } catch {
    return {};
  }
}
export function buildHtmlPreviewLoadPayload(
  metadata: HtmlPreviewExposureMetadata,
  clickedAt: Date = new Date(),
): HtmlTrackerPayloadType | null {
  const customerInfo = metadata.defaultCustomerInfo || null;
  const customerIdentity = getCustomerIdentity(customerInfo);
  const template_type: HtmlPreviewTemplateType = metadata.rootTemplateId
    ? "sub"
    : "main";

  return {
    cron_task_id: metadata.cronTaskId || null,
    cron_task_name: metadata.cronTaskName || null,
    file_url: metadata.fileUrl,
    file_name: metadata.fileName || null,
    list_key: getListKey(metadata),
    list_name: getListName(metadata),
    customer_id: customerIdentity.customerId,
    customer_name: customerIdentity.customerName,
    customer_info: customerInfo,
    clicked_at: clickedAt.toISOString(),
    trace_id: metadata.traceId || null,
    event_type: 'preview_view',
    template_id: metadata.templateId ? parseInt(metadata.templateId, 10) : null,
    result_id: metadata.resultId || null,
    template_type: metadata.templateType || template_type,
    page_source: metadata.pageSource || 'default',
    platform_source: metadata.platformSource || 'default'
  };
}

export function attachHtmlPreviewLoadTracker(
  params: ExposureTrackerParams
) {
  const { iframe, metadata, reporter } = params;
  const doc = iframe.contentDocument;
  if (!doc) return;

  const payload: HtmlTrackerPayloadType = buildHtmlPreviewLoadPayload(metadata);
  reporter?.(payload);
}
