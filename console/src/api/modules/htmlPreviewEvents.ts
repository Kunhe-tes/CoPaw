import { DEFAULT_SOURCE_ID } from "../../constants/identity";
import { getIframeContext } from "../../stores/iframeStore";
import { getUserId } from "../../utils/identity";
import { buildAuthHeaders } from "../authHeaders";
import { getApiUrl } from "../config";
import { request } from "../request";
import type { ModuleResultItem } from "./moduleStreamGenerate";
import type {
  HtmlPreviewCustomerClickResponse,
  HtmlPreviewClickEventListResponse,
  HtmlTrackerPayloadType,
  HtmlPreviewClickSubmitResponse,
  HtmlPreviewClickSummaryResponse,
  HtmlPreviewCustomerClickSummaryResponse,
  HtmlPreviewListSnapshotPayload,
  HtmlPreviewListSnapshotResponse,
  HtmlPreviewListSummaryResponse,
  HtmlPreviewEventType,
  HtmlPreviewTemplateType,
} from "../types/htmlPreviewEvents";


function withClickRuntimeContext(
  payload: HtmlTrackerPayloadType,
): HtmlTrackerPayloadType {
  const iframeContext = getIframeContext();
  return {
    ...payload,
    source_id: payload.source_id || iframeContext.source || DEFAULT_SOURCE_ID,
    user_id: payload.user_id || getUserId(),
    user_name: payload.user_name || iframeContext.userName || null,
    bbk_id: payload.bbk_id || iframeContext.bbk || null,
  };
}


function withListSnapshotRuntimeContext(
  payload: HtmlPreviewListSnapshotPayload,
): HtmlPreviewListSnapshotPayload {
  const iframeContext = getIframeContext();
  return {
    ...payload,
    source_id: payload.source_id || iframeContext.source || DEFAULT_SOURCE_ID,
    bbk_id: payload.bbk_id || iframeContext.bbk || null,
  };
}


export const htmlPreviewEventsApi = {
  recordClick: async (
    payload: HtmlTrackerPayloadType,
  ): Promise<HtmlPreviewClickSubmitResponse> => {
    try {
      const response = await fetch(getApiUrl("/html-preview/events"), {
        method: "POST",
        headers: {
          ...buildAuthHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify(withClickRuntimeContext(payload)),
        keepalive: true,
      });
      return { success: response.ok };
    } catch (error) {
      console.warn("Failed to record HTML preview click:", error);
      return { success: false };
    }
  },
  recordListSnapshot: async (
    payload: HtmlPreviewListSnapshotPayload,
  ): Promise<HtmlPreviewListSnapshotResponse> => {
    try {
      const response = await fetch(getApiUrl("/html-preview/list-snapshot"), {
        method: "POST",
        headers: {
          ...buildAuthHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify(withListSnapshotRuntimeContext(payload)),
      });
      if (!response.ok) {
        return { success: false, customer_count: 0 };
      }
      return (await response.json()) as HtmlPreviewListSnapshotResponse;
    } catch (error) {
      console.warn("Failed to record HTML preview list snapshot:", error);
      return { success: false, customer_count: 0 };
    }
  },
  /**
   * 触发嵌套预览报告的动态生成（/cust-business/cust/generate-html）。
   * 返回 needsGeneration=true 表示该经营方案尚未生成、需后台重新生成（data.templateId 存在有效值），
   * 调用方应提示用户稍后查看，不再打开嵌套预览；其余情况继续打开嵌套预览。
   */
  generateHtml: async (payload: {
    resultId: string;
  }, hideLoading: (show: boolean) => void): Promise<{
    needsGeneration: boolean;
    /** 待在线生成的模块清单（needRerun=true 的模块需前端调用流式接口生成） */
    moduleResultList?: ModuleResultItem[];
  } | null> => {
    try {
      const response = await fetch(
        getApiUrl("/cust-business/cust/generate-html"),
        {
          method: "POST",
          headers: {
            // ...buildAuthHeaders(),
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ resultId: payload.resultId }),
        },
      );
      hideLoading(false);
      if (!response.ok) {
        return null;
      }
      const result = (await response.json()) as {
        data?: {
          templateId?: string | null;
          moduleResultList?: ModuleResultItem[] | null;
        } | null;
      };
      return {
        needsGeneration: Boolean(result?.data?.templateId),
        moduleResultList: result?.data?.moduleResultList ?? undefined,
      };
    } catch (error) {
      hideLoading(false);
      console.warn("Failed to trigger HTML generation:", error);
      return null;
    }
  },
  getEvents: (params?: {
    startTime?: string | null;
    endTime?: string | null;
    bbkIds?: string | null;
    cronTaskId?: string | null;
    fileUrl?: string | null;
    listKey?: string | null;
    eventType?: HtmlPreviewEventType | "all" | null;
    templateType?: HtmlPreviewTemplateType | null;
    templateId?: number | null;
    resultId?: string | null;
    eventTargetId?: string | null;
    traceId?: string | null;
    limit?: number;
    offset?: number;
  }) => {
    const search = buildSearchParams(params);
    const query = search.toString();
    return request<HtmlPreviewClickEventListResponse>(
      `/html-preview/events${query ? `?${query}` : ""}`,
    );
  },
  getSummary: (params?: {
    startTime?: string | null;
    endTime?: string | null;
    bbkIds?: string | null;
    cronTaskId?: string | null;
    fileUrl?: string | null;
    listKey?: string | null;
    limit?: number;
  }) => {
    const search = buildSearchParams(params);
    const query = search.toString();
    return request<HtmlPreviewClickSummaryResponse>(
      `/html-preview/events/summary${query ? `?${query}` : ""}`,
    );
  },
  getCustomerSummary: (params?: {
    startTime?: string | null;
    endTime?: string | null;
    bbkIds?: string | null;
    cronTaskId?: string | null;
    fileUrl?: string | null;
    listKey?: string | null;
    limit?: number;
  }) => {
    const search = buildSearchParams(params);
    const query = search.toString();
    return request<HtmlPreviewCustomerClickSummaryResponse>(
      `/html-preview/events/customer-summary${query ? `?${query}` : ""}`,
    );
  },
  getLists: (params?: {
    startTime?: string | null;
    endTime?: string | null;
    bbkIds?: string | null;
    page?: number;
    pageSize?: number;
    limit?: number;
  }) => {
    const search = buildSearchParams(params);
    if (params?.page) {
      search.set("page", String(params.page));
    }
    if (params?.pageSize) {
      search.set("page_size", String(params.pageSize));
    }
    const query = search.toString();
    return request<HtmlPreviewListSummaryResponse>(
      `/html-preview/lists${query ? `?${query}` : ""}`,
    );
  },
  getCustomerClicks: (params?: {
    startTime?: string | null;
    endTime?: string | null;
    bbkIds?: string | null;
    cronTaskId?: string | null;
    fileUrl?: string | null;
    listKey?: string | null;
    includeUnclicked?: boolean;
    limit?: number;
  }) => {
    const search = buildSearchParams(params);
    if (params?.includeUnclicked !== undefined) {
      search.set("include_unclicked", String(params.includeUnclicked));
    }
    const query = search.toString();
    return request<HtmlPreviewCustomerClickResponse>(
      `/html-preview/customer-clicks${query ? `?${query}` : ""}`,
    );
  },
};


function buildSearchParams(params?: {
  startTime?: string | null;
  endTime?: string | null;
  bbkIds?: string | null;
  cronTaskId?: string | null;
  fileUrl?: string | null;
  listKey?: string | null;
  eventType?: HtmlPreviewEventType | "all" | null;
  templateType?: HtmlPreviewTemplateType | null;
  templateId?: number | null;
  resultId?: string | null;
  eventTargetId?: string | null;
  traceId?: string | null;
  limit?: number;
  offset?: number;
}) {
  const search = new URLSearchParams();
  if (params?.startTime) {
    search.set("start_time", params.startTime);
  }
  if (params?.endTime) {
    search.set("end_time", params.endTime);
  }
  if (params?.bbkIds) {
    search.set("bbk_ids", params.bbkIds);
  }
  if (params?.cronTaskId) {
    search.set("cron_task_id", params.cronTaskId);
  }
  if (params?.fileUrl) {
    search.set("file_url", params.fileUrl);
  }
  if (params?.listKey) {
    search.set("list_key", params.listKey);
  }
  if (params?.eventType) {
    search.set("event_type", params.eventType);
  }
  if (params?.templateType) {
    search.set("template_type", params.templateType);
  }
  if (params?.templateId) {
    search.set("template_id", String(params.templateId));
  }
  if (params?.resultId) {
    search.set("result_id", params.resultId);
  }
  if (params?.eventTargetId) {
    search.set("event_target_id", params.eventTargetId);
  }
  if (params?.traceId) {
    search.set("trace_id", params.traceId);
  }
  if (params?.limit) {
    search.set("limit", String(params.limit));
  }
  if (params?.offset !== undefined) {
    search.set("offset", String(params.offset));
  }
  return search;
}
