/**
 * 注：批注功能SnapToolBar未同步
 *
 */
import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useSearchParams } from "react-router-dom";
import { Spin, Card, Tabs, Modal, Button } from "antd";
import { SparkDownloadLine } from "@agentscope-ai/icons";
import { IconButton } from "@agentscope-ai/design";
import { htmlPreviewEventsApi } from "@/api/modules/htmlPreviewEvents";
import type { HtmlPreviewTemplateType } from "@/api/types/htmlPreviewEvents";
import { useHtmlPreviewTracking } from "@/components/agentscope-chat/HtmlPreviewTrackingContext";
import { useDynamicRender } from "@/components/agentscope-chat/DynamicRenderContext";
import { useIframeHtmlPreviewTracking } from "@/components/agentscope-chat/FilePreviewModal/useHtmlPreviewTracking";
import type { NestedHtmlPreviewRequest } from "@/components/agentscope-chat/FilePreviewModal/htmlPreviewClickTracking";
import FilePreviewModal from "@/components/agentscope-chat/FilePreviewModal";
import styles from "./index.module.less";
import SnapHtmlPreview from "./SnapHtmlPreview";

import { useIframeStore } from "@/stores/iframeStore";
import {
  sendReportMessageToParent,
  registerReportRequestHandler,
  unregisterReportRequestHandler,
} from "@/utils/iframeMessage";
import { useReportViewData } from "./hooks/useReportViewData";
import { useCronReportRead } from "@/components/agentscope-chat/FilePreviewModal/useCronReportRead";
import {
  dynamicRenderApi,
  type ClawFilePlanItem,
} from "@/api/modules/dynamicRender";
import { FilePreviewPresentationProvider } from "@/components/agentscope-chat/FilePreviewPresentationContext";
import { useReportAnnotation } from "./annotation/useReportAnnotation";
import {
  AnnotationToolbar,
  AnnotationList,
} from "./annotation/AnnotationPanel";
import { parseReportModules } from "./annotation/reportModules";
import annotationStyles from "./annotation/annotation.module.less";
// import { SnapToolBar } from "./snap-editor/SnapToolBar";
import SelectionAskAssistant from "@/components/agentscope-chat/SelectionAskAssistant";


function ReportViewPage() {
  const [searchParams] = useSearchParams();


  const urlFileName = searchParams.get("fileName") || "";
  const templateId = searchParams.get("templateId");
  const resultId = searchParams.get("resultId");
  // 客户UID：若存在该参数，表明当前页面展示客户的所有个人报告模板，需调用接口查询报告列表，并默认展示与templateId对应的模板，若templateId不存在则默认展示第一个模板
  const custUid = searchParams.get("custUid") || "";
  const custName = searchParams.get("custName") || "";
  const idKey = searchParams.get("idKey");
  const sapId = searchParams.get("sapId");
  const bbkOrgId = searchParams.get("bbkOrgId");
  const actvId = searchParams.get("actvId") || "";
  const actvTyp = searchParams.get("actvTyp") || "";
  const headBbk = searchParams.get("headBbk");


  const iframeState = useIframeStore((state) => state);
  // pageSource / platformSource 统一从 iframeState 获取。
  // 说明：main.tsx 在 root.render 之前已通过 handleUrlOriginParam ->
  // applyEntrySource(..., "url") 将 URL 来源写入并锁定到 iframeState，
  // 其余来源由 postMessage 消息链路写入，因此组件挂载时 iframeState 已就绪，
  // 无需再从 searchParams 解析，也不会出现 URL 覆盖已有值的情况。
  const { source, userId, bbk, pageSource, platformSource } = iframeState;


  const [nestedPreview, setNestedPreview] =
    useState<NestedHtmlPreviewRequest | null>(null);


  // 客户多模板状态
  const [clawFilePlanList, setClawFilePlanList] = useState<ClawFilePlanItem[]>(
    []
  );
  const [activeTemplate, setActiveTemplate] = useState<ClawFilePlanItem | null>(
    null
  );
  const [clawPlanLoading, setClawPlanLoading] = useState(false);
  const [clawPlanFailed, setClawPlanFailed] = useState(false);


  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const personEventsFlagRef = useRef<boolean>(false);
  // 刷新计数：点击工具栏「刷新」按钮时递增，触发报告重新加载
  const [refreshKey, setRefreshKey] = useState(0);
  // 刷新过渡态：点击刷新后延迟 1.5s 执行实际刷新，期间展示加载过渡
  const [isRefreshing, setIsRefreshing] = useState(false);
  // 「AI调试」可视化编辑模式开关：仅 RM + SKILL_CONFIG 报告有效，默认只读预览
  const [snapEditMode, setSnapEditMode] = useState(false);
  // 刷新定时器：避免并发刷新触发多个延迟任务
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const trackingContext = useHtmlPreviewTracking();
  const { templateList, isTemplateListLoaded } = useDynamicRender();


  // 计算有效的 templateId 和 resultId（当 custUid 存在时使用 activeTemplate 的值）
  // 若 clawPlanFailed 为 true（接口失败或返回空），则回退到原始 searchParams 中的 templateId/resultId
  const effectiveTemplateId = custUid
    ? activeTemplate?.templateId ?? (clawPlanFailed ? templateId : null)
    : templateId;
  const effectiveResultId = custUid
    ? activeTemplate?.resultId ?? (clawPlanFailed ? resultId : null)
    : resultId;


  // 是否展示空状态：custUid 存在且接口失败/返回空，且 searchParams 中没有 templateId 和 resultId
  const showClawPlanEmpty =
    custUid && clawPlanFailed && !templateId && !resultId;
  // 支持AI调试
  const AiEditable = pageSource === "RM" && platformSource === "SKILL_CONFIG";


  const {
    phase,
    error,
    renderedHtmlContent,
    rawRecordData,
    resolvedFileName,
    retry,
  } = useReportViewData({
    resultId: effectiveResultId,
    templateId: String(effectiveTemplateId),
    templateName: "",
    idKey,
    userId,
    bbk,
  });


  // 当 custUid 存在时，获取客户的所有报告模板列表
  const fetchClawFilePlan = useCallback(async () => {
    if (!custUid) {
      setClawFilePlanList([]);
      setActiveTemplate(null);
      setClawPlanFailed(false);
      setClawPlanLoading(false);
      return;
    }
    setClawPlanLoading(true);
    try {
      const res = await dynamicRenderApi.getAllClawFilePlan({
        sapId: sapId || userId || "",
        bbkOrgId: bbkOrgId || bbk || "",
        custUid,
        pageSource: pageSource || "default",
        platformSource: platformSource || "default",
        actvId: actvId || "",
        actvTyp: actvTyp || "",
        headBbk: headBbk === "true",
      });
      // 过滤掉指定 skillId 的数据（insurance-merge-755）
      const filteredData = (res.data ?? []).filter(
        (item) => item.skillId !== "insurance-merge-755"
      );
      if (filteredData.length) {
        const planList = [...filteredData].sort(
          (a, b) => a.sortOrder - b.sortOrder
        );
        let initial = planList[0];
        if (templateId) {
          const _curTemplateId = parseInt(templateId, 10);
          const currentExit = filteredData.find(
            (item) => item.templateId === _curTemplateId
          );
          if (!currentExit) {
            planList.unshift({
              templateId: _curTemplateId,
              skillName: '客户个人方案',
              resultId,
              skillId: _curTemplateId + "",
              sortOrder: 0,
              failed: true,
            });
          }
        }
        planList.forEach((item, index) => {
          item.key = item.templateId + item.resultId + index;
        });
        if (templateId) {
          initial = planList.find((item) => item.templateId === parseInt(templateId, 10));
        }
        setActiveTemplate(initial);
        setClawFilePlanList(planList);
        setClawPlanFailed(false);
      } else {
        setClawFilePlanList([]);
        setActiveTemplate(null);
        setClawPlanFailed(true);
      }
    } catch (err) {
      console.error("获取客户报告模板列表失败:", err);
      setClawFilePlanList([]);
      setActiveTemplate(null);
      setClawPlanFailed(true);
    } finally {
      setClawPlanLoading(false);
    }
  }, [
    custUid,
    templateId,
    userId,
    bbk,
    sapId,
    bbkOrgId,
    pageSource,
    platformSource,
    actvId,
    actvTyp,
    headBbk,
  ]);


  useEffect(() => {
    fetchClawFilePlan();
  }, [fetchClawFilePlan]);


  // 获取当前模板配置
  const templateInfo = useMemo(() => {
    if (
      !isTemplateListLoaded ||
      !effectiveTemplateId ||
      !templateList.current?.length
    ) {
      return null;
    }
    const templateIdNum = Number(effectiveTemplateId);
    return templateList.current.find(
      (item) => item.templateId === templateIdNum
    );
  }, [effectiveTemplateId, isTemplateListLoaded]);


  const fileName = useMemo(() => {
    const effectiveFileName =
      urlFileName || templateInfo?.templateName || resolvedFileName;
    if (effectiveFileName && !effectiveFileName.includes(".")) {
      return effectiveFileName + ".html";
    }
    return effectiveFileName;
  }, [templateInfo]);


  const templateType = useMemo<HtmlPreviewTemplateType>(() => {
    if (templateInfo) {
      return templateInfo?.templateFlag === "main" ? "main" : "sub";
    } else {
      return custUid ? "sub" : "main";
    }
  }, [templateInfo, custUid]);


  useEffect(() => {
    if (
      templateInfo?.templateFlag === "person-event" &&
      rawRecordData?.custUid &&
      rawRecordData?.custName &&
      !personEventsFlagRef.current
    ) {
      personEventsFlagRef.current = true;
      const payload = {
        file_url: fileName || "",
        file_name: fileName || "",
        button_id: "plan",
        button_name: "查看方案",
        button_text: "📋 查看方案",
        button_type: "plan",
        customer_id: rawRecordData?.custUid ?? null,
        customer_name: rawRecordData?.custName ?? null,
        customer_info: {
          customer_id: rawRecordData?.custUid || "",
          name: rawRecordData?.custName || "",
        },
        clicked_at: new Date().toISOString(),
        source_id: source,
        event_type: "button_click" as const,
        template_id: templateInfo?.templateId ?? null,
        result_id: effectiveResultId,
        template_type: "sub" as const,
        page_source: pageSource || "default",
        platform_source: platformSource || "default",
      };
      htmlPreviewEventsApi.recordClick(payload);
    }
  }, [
    rawRecordData,
    templateInfo,
    htmlPreviewEventsApi,
    effectiveResultId,
    pageSource,
    platformSource,
  ]);


  // ============================================================
  // 补充信息功能（子模版且客户经理为总行、上分、深分 时启用）
  // ============================================================
  const annotationEnabled = useMemo(() => {
    console.log('annotationEnabled', templateType, bbk, AiEditable, bbkOrgId, iframeState);
    if (
      templateType === "sub" &&
      (bbk === "100" || bbk === "121" || bbk === "755" || bbk === 'V00') && !AiEditable
    ) {
      return true;
    }
    return false;
  }, [templateType, bbk, AiEditable]);


  // 解析报告导航菜单，作为补充信息卡片模块选择器的选项
  const reportModuleOptions = useMemo(
    () => parseReportModules(renderedHtmlContent),
    [renderedHtmlContent]
  );


  const {
    annotationMode,
    annotations,
    saving,
    toggleAnnotationMode,
    addAnnotation,
    updateAnnotationModule,
    confirmAnnotation,
    cancelAnnotation,
    removeAnnotation,
    editAnnotation,
    saveAnnotations,
    resetAnnotations,
    clearAnnotations,
  } = useReportAnnotation({
    enabled: annotationEnabled,
    resultId: effectiveResultId,
    custUid: custUid || rawRecordData?.custUid || "",
    userId: userId || sapId || "",
    bbkOrgId: bbk || bbkOrgId || "",
    moduleOptions: reportModuleOptions,
  });


  // 刷新核心：立即重新加载报告数据（刷新后无需重新绑定元素交互，新的专家教导模式不含元素选中）
  const performRefresh = useCallback(() => {
    retry();
    setRefreshKey((k) => k + 1);
  }, [retry]);


  // 工具栏「刷新」：立即执行刷新，无需延迟
  const handleRefresh = useCallback(() => {
    performRefresh();
  }, [performRefresh]);


  // 卸载时清理待执行的刷新定时器，避免卸载后仍触发更新
  useEffect(() => {
    return () => {
      if (refreshTimerRef.current) {
        clearTimeout(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
    };
  }, []);


  // 保存意见成功后，延迟 1.5s（期间展示刷新过渡）再执行刷新，避免白屏
  const handleSaveAnnotations = useCallback(async () => {
    if (saving) return;
    const ok = await saveAnnotations();
    if (ok) {
      clearAnnotations();
      // 已在刷新过渡态或已有待执行的刷新任务时，忽略重复触发
      if (isRefreshing) return;
      if (refreshTimerRef.current) {
        clearTimeout(refreshTimerRef.current);
      }
      setIsRefreshing(true);
      refreshTimerRef.current = setTimeout(() => {
        performRefresh();
        refreshTimerRef.current = null;
        setIsRefreshing(false);
      }, 1500);
    }
  }, [saving, saveAnnotations, clearAnnotations, isRefreshing, performRefresh]);


  // 是否存在未应用的意见数据（补充信息卡片列表非空）
  const hasPendingAnnotation = annotations.length > 0;


  // 切换报告确认弹窗：持有待切换的 Tab key，null 表示关闭
  const [switchModal, setSwitchModal] = useState<{ key: string } | null>(null);


  // 「回到查看模式」确认弹窗：存在未应用的意见数据时提示是否重新生成报告
  const [viewModeModal, setViewModeModal] = useState(false);


  // URL 标识 needReportHtml=Y 触发原始 HTML 主动透传；需在重置处使用故上提声明
  const needReportHtml = searchParams.get("needReportHtml");


  // 重置「AI调试」可视化编辑模式相关配置（切报告/标签页时调用）
  const resetSnapDebug = useCallback(() => {
    setSnapEditMode(false);
    // 内容透传的一次性去重标记需在切报告时复位，避免新报告 HTML 无法透传给父页面
    if (needReportHtml === "Y") {
      reportHandledRef.current = false;
    }
  }, [needReportHtml]);


  // 切换报告 Tab：若存在未应用的意见数据，先弹出确认弹窗，再根据用户选择执行
  const handleTabChange = useCallback(
    (key: string) => {
      const next = clawFilePlanList.find((item) => item.key === key);
      if (!next) return;
      // 切换报告：先重置 AI 调试相关配置，避免跨报告残留
      resetSnapDebug();
      if (!hasPendingAnnotation) {
        // 无未应用意见：无论当前是否处于意见模式，都回到默认查看模式再切换
        resetAnnotations();
        setActiveTemplate(next);
        return;
      }
      // 存在未应用意见：仅记录目标 Tab 并弹窗确认，暂不切换
      setSwitchModal({ key });
    },
    [clawFilePlanList, hasPendingAnnotation, resetAnnotations, resetSnapDebug]
  );


  // 确认重新生成：基于当前报告调用保存/重做接口，成功后再切换
  const handleModalRegenerate = useCallback(async () => {
    if (saving) return;
    if (!switchModal) return;
    const next = clawFilePlanList.find((item) => item.key === switchModal.key);
    const ok = await saveAnnotations();
    setSwitchModal(null);
    if (ok && next) {
      // 成功：刷新清理意见列表与选中元素信息，再切换到目标报告
      handleRefresh();
      // 实际切换报告：重置 AI 调试相关配置，避免跨报告残留
      resetSnapDebug();
      setActiveTemplate(next);
    }
  }, [
    switchModal,
    clawFilePlanList,
    saving,
    saveAnnotations,
    handleRefresh,
    resetSnapDebug,
  ]);


  // 确认直接切换：重置意见工具栏为初始态并清空意见列表，再切换目标报告
  const handleModalSwitchDirect = useCallback(() => {
    if (!switchModal) return;
    const next = clawFilePlanList.find((item) => item.key === switchModal.key);
    resetAnnotations();
    // 实际切换报告：重置 AI 调试相关配置，避免跨报告残留
    resetSnapDebug();
    setSwitchModal(null);
    if (next) setActiveTemplate(next);
  }, [switchModal, clawFilePlanList, resetAnnotations, resetSnapDebug]);


  // 报告内容是否未完全加载完成：加载中/轮询/渲染中等阶段不允许进入编辑，
  // 避免对不完整的报告内容（如模块在线生成中的占位内容）做补充信息或 AI 调试
  const editDisabled = phase !== "ready";


  // 「回到查看模式」逻辑：无未应用意见直接切换；有未应用意见则弹窗确认
  const handleToggleMode = useCallback(() => {
    // 报告内容未真正加载完成前，禁止进入补充信息编辑模式
    if (editDisabled) {
      return;
    }
    if (!annotationMode) {
      // 当前不在意见模式 → 正常进入意见模式
      toggleAnnotationMode();
      return;
    }
    // 当前在意见模式
    if (!hasPendingAnnotation) {
      // 意见列表为空 → 直接退出到查看模式（保持现有行为）
      toggleAnnotationMode();
      return;
    }
    // 意见列表有数据 → 弹窗提示
    setViewModeModal(true);
  }, [annotationMode, hasPendingAnnotation, toggleAnnotationMode, editDisabled]);


  // 不重新生成：清空意见列表与选中元素，并回到查看模式
  const handleViewModeClear = useCallback(() => {
    resetAnnotations();
    setViewModeModal(false);
  }, [resetAnnotations]);


  // 依据意见重新生成：成功则刷新并回到查看模式；失败则保留意见并关闭弹窗
  const handleViewModeRegenerate = useCallback(async () => {
    if (saving) return;
    const ok = await saveAnnotations();
    if (ok) {
      handleRefresh();
      resetAnnotations();
    }
    setViewModeModal(false);
  }, [saving, saveAnnotations, handleRefresh, resetAnnotations]);


  const isLoading =
    phase === "resolving_id_key" ||
    phase === "waiting_template_list" ||
    phase === "loading_data" ||
    phase === "polling" ||
    phase === "rendering";


  const isPolling = phase === "polling";


  // 「AI调试」可视化编辑模式下，下载时必须拿到编辑器内最新编辑后的内容（而非页面加载时的
  // renderedHtmlContent 旧内容）。仅在 RM + SKILL_CONFIG 编辑模式且外层 snap 编辑器 iframe
  // 就绪时，向其拉取一次最新 HTML；否则（非编辑模式 / 拉取异常）直接回落 renderedHtmlContent。
  const pullLatestEditorHtml = useCallback(async (): Promise<string | null> => {
    if (
      pageSource !== "RM" ||
      platformSource !== "SKILL_CONFIG" ||
      !snapEditMode
    )
      return null;
    const frameWin = iframeRef.current?.contentWindow;
    if (!frameWin) return null;
    return new Promise<string | null>((resolve) => {
      const requestId = `${Date.now()}_${Math.random().toString(36).slice(2)}`;
      const onResult = (e: MessageEvent) => {
        const d = e.data || {};
        if (
          d.type === "SNAP_EDITOR_GET_HTML_RESULT" &&
          d.requestId === requestId
        ) {
          clearTimeout(timer);
          window.removeEventListener("message", onResult);
          resolve(typeof d.html === "string" && d.html ? d.html : null);
        }
      };
      const timer = setTimeout(() => {
        window.removeEventListener("message", onResult);
        resolve(null);
      }, 5000);
      window.addEventListener("message", onResult);
      try {
        frameWin.postMessage(
          { type: "SNAP_EDITOR_GET_HTML_REQUEST", requestId },
          window.location.origin
        );
      } catch {
        clearTimeout(timer);
        window.removeEventListener("message", onResult);
        resolve(null);
      }
    }).catch(() => null);
  }, [pageSource, platformSource, snapEditMode]);


  const handleDownload = useCallback(async (): Promise<void> => {
    const html = (await pullLatestEditorHtml()) ?? renderedHtmlContent;
    if (!html) return;
    try {
      const blob = new Blob([html], { type: "text/html" });
      const blobUrlStr = URL.createObjectURL(blob);


      const link = document.createElement("a");
      link.href = blobUrlStr;
      link.download = fileName.endsWith(".html")
        ? fileName
        : `${fileName}.html`;
      link.target = "_blank";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);


      setTimeout(() => URL.revokeObjectURL(blobUrlStr), 100);
    } catch (err) {
      console.error("动态渲染下载失败:", err);
    }
  }, [fileName, renderedHtmlContent, pullLatestEditorHtml]);


  // ============================================================
  // 报告内容向父页面透传/下载（三套兼容方案）
  //   方案1（needReportHtml=Y）：父页面需要整份渲染后的原始 HTML。该标识通过 URL 查询
  //      参数下发，renderedHtmlContent 生成后由 ReportView 主动通过 postMessage
  //      透传 REPORT_HTML 消息给父页面。
  //   方案2（REPORT_URL_REQUEST）：父页面仅触发下载动作，通过 postMessage 发送
  //      REPORT_URL_REQUEST，ReportView 生成短时效 blob URL 并以 REPORT_URL 回传父页面。
  //   方案3（REPORT_DOWNLOAD_REQUEST）：父页面仅触发下载动作，通过 postMessage 发送
  //      REPORT_DOWNLOAD_REQUEST，由 ReportView 侧复用 handleDownload 自行下载，
  //      不向父页面外发任何报告内容。
  //   加载完成通知（REPORT_READY）：renderedHtmlContent 通过 srcDoc 注入的 iframe
  //      onLoad 触发后，ReportView 主动向父页面发送 REPORT_READY，告知报告内容已
  //      render 完成。父页面可据此感知就绪态后再触发下载/隐藏加载态。
  // 安全提示：报告内容属敏感数据，透传时机/对象由父页面配合管控（见
  //      docs/report-parent-integration-guide.md）；ReportView 侧仅负责执行透传/下载，
  //      不额外做来源白名单限制。
  // ============================================================
  // ---------- 方案1：URL 标识 needReportHtml=Y 触发的原始 HTML 主动透传 ----------
  // 透传去重标记：renderedHtmlContent 稳定后仅执行一次，避免重复 postMessage
  const reportHandledRef = useRef<boolean>(false);


  useEffect(() => {
    // 明确关闭该能力时直接跳过
    if (needReportHtml !== "Y") return;
    // 仅在报告内容生成成功才尝试透传
    if (!renderedHtmlContent || reportHandledRef.current) return;


    const fileNameWithName = fileName.endsWith(".html")
      ? fileName
      : `${fileName}.html`;


    const ok = sendReportMessageToParent({
      type: "REPORT_HTML",
      data: {
        html: renderedHtmlContent,
        fileName: fileNameWithName,
        resultId: effectiveResultId,
        templateId: effectiveTemplateId ? String(effectiveTemplateId) : null,
        timestamp: Date.now(),
      },
    });
    if (ok) {
      reportHandledRef.current = true;
    }
  }, [
    renderedHtmlContent,
    fileName,
    needReportHtml,
    effectiveResultId,
    effectiveTemplateId,
  ]);


  // 用于保存方案2/方案3处理器的最新闭包值，避免注册的 handler 捕获过期状态。
  // onUrlRequest / onDownloadRequest 由父页面 REQUEST 消息触发，需读取渲染后最新的
  // renderedHtmlContent / fileName / effectiveResultId。
  const reportRequestCbRef = useRef<{
    sendUrl: () => Promise<void>;
    download: () => Promise<void>;
  }>({
    sendUrl: async () => { },
    download: async () => { },
  });
  reportRequestCbRef.current = {
    sendUrl: async () => {
      const html = (await pullLatestEditorHtml()) ?? renderedHtmlContent;
      if (!html) return;
      try {
        const blob = new Blob([html], { type: "text/html" });
        const blobUrlStr = URL.createObjectURL(blob);
        const fileNameWithName = fileName.endsWith(".html")
          ? fileName
          : `${fileName}.html`;
        const ok = sendReportMessageToParent({
          type: "REPORT_URL",
          data: {
            url: blobUrlStr,
            fileName: fileNameWithName,
            resultId: effectiveResultId,
            timestamp: Date.now(),
          },
        });
        if (!ok) {
          // 未授权则回收临时 URL，避免泄漏
          setTimeout(() => URL.revokeObjectURL(blobUrlStr), 0);
        }
      } catch (err) {
        console.error("透传短时效下载 URL 失败:", err);
      }
    },
    download: async () => {
      await handleDownload();
    },
  };


  // 挂载时注册父页面下载请求处理器，卸载时注销。
  // onUrlRequest/onDownloadRequest 仅注册一次，内部经 reportRequestCbRef 读取最新闭包值，
  // 因此不受本例 effect 空依赖的影响。
  useEffect(() => {
    registerReportRequestHandler({
      onUrlRequest: () => {
        void reportRequestCbRef.current.sendUrl();
      },
      onDownloadRequest: () => {
        void reportRequestCbRef.current.download();
      },
    });
    return () => unregisterReportRequestHandler();
  }, []);


  const [loadedReport, setLoadedReport] = useState<string | null>(null);
  const reportKey = JSON.stringify([
    effectiveTemplateId,
    effectiveResultId,
    rawRecordData?.CRON_JOB_ID,
    rawRecordData?.TRACE_ID,
  ]);
  useCronReportRead({
    open: Boolean(renderedHtmlContent) && loadedReport === reportKey,
    taskId: rawRecordData?.CRON_JOB_ID as string | undefined,
    contentKey: reportKey,
    knownTaskId: trackingContext.cronTaskId,
    knownOrigin: trackingContext.cronTaskOrigin,
  });

  const handleIframeLoad = useCallback(() => {
    reattachTrackersRef.current?.();


    setLoadedReport(reportKey);


    // 通知父页面：renderedHtmlContent 已在 iframe 中加载完成。
    // 仅当报告内容就绪且处于 iframe 子环境时发送，规避独立标签页访问。
    if (renderedHtmlContent) {
      const ok = sendReportMessageToParent({
        type: "REPORT_READY",
        data: {
          resultId: effectiveResultId,
          templateId: effectiveTemplateId ? String(effectiveTemplateId) : null,
          timestamp: Date.now(),
        },
      });
      if (!ok) {
        console.warn(
          "[ReportView] 报告加载完成通知发送失败（可能非 iframe 环境）"
        );
      }
    }
  }, [
    reportKey,
    renderedHtmlContent,
    effectiveResultId,
    effectiveTemplateId,
  ]);


  const metaData = useMemo(
    () => ({
      cronTaskId:
        trackingContext.cronTaskId || (rawRecordData?.CRON_JOB_ID as string),
      cronTaskName: trackingContext.cronTaskName,
      fileUrl: fileName || "",
      fileName: fileName || null,
      listKey: null,
      listName: templateInfo?.templateName ?? null,
      defaultCustomerInfo: custUid
        ? { customer_id: custUid, customer_name: custName }
        : null,
      traceId: rawRecordData?.TRACE_ID,
      templateId: effectiveTemplateId ? String(effectiveTemplateId) : null,
      resultId: effectiveResultId,
      templateType,
      pageSource,
      platformSource,
    }),
    [
      trackingContext,
      rawRecordData,
      fileName,
      effectiveTemplateId,
      custUid,
      custName,
      pageSource,
      platformSource,
      templateType,
    ]
  );


  const { cleanup: cleanupTrackers, reattach: reattachTrackers } =
    useIframeHtmlPreviewTracking(
      iframeRef,
      {
        metaData,
        load: htmlPreviewEventsApi.recordClick,
        click: {
          reporter: htmlPreviewEventsApi.recordClick,
          onOpenNestedPreview: setNestedPreview,
          getTemplateName: (templateIdNum: number) => {
            return templateList.current.find(
              (t) => t.templateId === templateIdNum
            )?.templateName;
          },
          triggerHtmlGeneration: htmlPreviewEventsApi.generateHtml,
        },
        exposure: { reporter: htmlPreviewEventsApi.recordClick },
      },
      []
    );
  const reattachTrackersRef = useRef(reattachTrackers);
  reattachTrackersRef.current = reattachTrackers;


  const renderPreviewContent = useMemo(() => {
    // 刷新过渡态：保存成功后 1.5s 延迟期间展示加载过渡
    if (isRefreshing) {
      return (
        <div className={styles.loadingWrapper}>
          <Spin tip="正在刷新报告..." size="large" />
        </div>
      );
    }
    if (isLoading) {
      const tip = isPolling
        ? "文件正在生成中，内容准备完成后，页面会自动展示最新预览"
        : phase === "rendering"
          ? "正在渲染报告..."
          : "加载中...";
      return (
        <div className={styles.loadingWrapper}>
          <Spin tip={tip} size="large" />
        </div>
      );
    }
    if (error) {
      return (
        <div className={styles.errorWrapper}>
          <div className={styles.errorText}>{error}</div>
          <IconButton icon={<SparkDownloadLine />} onClick={handleDownload}>
            下载文件查看
          </IconButton>
        </div>
      );
    }
    if (renderedHtmlContent) {
      // 「AI调试」可视化编辑模式：仅当用户手动开启编辑模式时，用内置 HTML 编辑器
      // iframe 替代只读预览；默认保持只读预览
      if (AiEditable && snapEditMode) {
        return (
          <SnapHtmlPreview
            key={`${effectiveResultId ?? ""}-${refreshKey}`}
            ref={iframeRef}
            docHtml={renderedHtmlContent}
            title={fileName || "报告编辑"}
            onLoad={handleIframeLoad}
            rawRecordData={rawRecordData}
            resultId={effectiveResultId}
          />
        );
      }
      return (
        <div className={styles.htmlPreviewWrapper}>
          <iframe
            key={refreshKey}
            ref={iframeRef}
            srcDoc={renderedHtmlContent}
            className={styles.previewIframe}
            title="File Preview"
            onLoad={handleIframeLoad}
          />
          {/* 划词问问小助：templateType 为 sub、平台为 WP、页面非 WP_GL6，且不处于补充信息 / AI 调试模式时启用 */}
          <SelectionAskAssistant
            iframeRef={iframeRef}
            enabled={
              templateType === "sub" &&
              platformSource === "WP" &&
              pageSource !== "WP_GL6" &&
              !(annotationEnabled && annotationMode) &&
              !(AiEditable && snapEditMode)
            }
            resetKey={refreshKey}
          />
        </div>
      );
    }
    return null;
  }, [
    isRefreshing,
    isLoading,
    isPolling,
    phase,
    error,
    renderedHtmlContent,
    fileName,
    handleDownload,
    handleIframeLoad,
    retry,
    refreshKey,
    AiEditable,
    snapEditMode,
    templateType,
    annotationEnabled,
    annotationMode,
  ]);


  useEffect(() => {
    cleanupTrackers();
  }, []);


  const inModalAlone = useMemo(() => {
    // 卡片组件弹窗且不存在报告列表，补充信息工具条需要留足右侧边距
    if (!(custUid && !clawPlanLoading && clawFilePlanList.length > 0) && annotationEnabled && (pageSource === "WP_GL6" || pageSource === "WP_KHA")) {
      return true;
    }
    return false;
  }, [annotationEnabled, clawFilePlanList, clawPlanLoading]);


  return (
    <FilePreviewPresentationProvider value="modal">
      <div className={styles.reportContainer}>
        <Card
          styles={{
            body: { padding: 0, height: "100%", overflow: "hidden" },
          }}
          style={{ height: "100%" }}
        >
          {custUid && clawPlanLoading && (
            <div className={styles.tabsLoadingWrapper}>
              <Spin size="small" />
            </div>
          )}
          {custUid && !clawPlanLoading && clawFilePlanList.length > 0 && (
            <div className={styles.tabsWrapper}>
              <Tabs
                activeKey={activeTemplate?.key}
                onChange={handleTabChange}
                items={clawFilePlanList.map((item) => ({
                  key: item.key,
                  label: item.skillName,
                }))}
                size="small"
              />
            </div>
          )}
          <div
            style={
              custUid && clawFilePlanList.length > 0
                ? { height: "calc(100% - 48px)" }
                : { height: "100%" }
            }
          >
            {showClawPlanEmpty && (
              <div className={styles.emptyWrapper}>
                <div className={styles.emptyIcon}>
                  <svg
                    className={styles.emptyIconSvg}
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                    <polyline points="7 10 12 15 17 10" />
                    <line x1="12" y1="15" x2="12" y2="3" />
                  </svg>
                </div>
                <div className={styles.emptyTitle}>未查询到个人报告数据</div>
                <div className={styles.emptyDesc}>
                  当前客户暂无可用报告模板，请确认客户信息后重试
                </div>
              </div>
            )}
            {activeTemplate?.failed && !showClawPlanEmpty && (
              <div className={styles.emptyWrapper}>
                <div className={styles.emptyIcon}>
                  <svg
                    className={styles.emptyIconSvg}
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                    <polyline points="7 10 12 15 17 10" />
                    <line x1="12" y1="15" x2="12" y2="3" />
                  </svg>
                </div>
                <div className={styles.emptyTitle}>报告文件生成失败</div>
              </div>
            )}
            {!activeTemplate?.failed && !showClawPlanEmpty && (
              <div
                style={{
                  display: "flex",
                  flexDirection: "column",
                  height: "100%",
                  overflow: "hidden",
                }}
              >
                {/* ！！！！此功能未同步 */}
                {/* 「AI调试」可视化编辑模式开关：仅 RM + SKILL_CONFIG 报告展示，
                    默认只读预览，用户手动切换进入/退出编辑模式 */}
                {/* {AiEditable && (
                  <SnapToolBar
                    snapEditMode={snapEditMode}
                    editDisabled={editDisabled}
                    onToggleMode={() => {
                      // 报告内容未真正加载完成前，禁止进入 AI 调试编辑模式
                      if (editDisabled) {
                        return;
                      }
                      // 从 AI 调试模式回到查看模式时，自动触发刷新重新渲染报告内容
                      if (snapEditMode) {
                        setSnapEditMode(false);
                        handleRefresh();
                      } else {
                        setSnapEditMode(true);
                      }
                    }}
                    onRefresh={handleRefresh}
                    onSaveTemplate={() => {
                      // 「保存模版」：向编辑器 iframe 发送统一保存请求，
                      // 由编辑器构造 payload 并复用 SNAP_AI_APPLY 保存链路。
                      // 返回 Promise：监听编辑器 iframe 回发的保存结果
                      // （SNAP_AI_APPLIED 成功 / SNAP_AI_SAVE_ERROR 失败）后结束，
                      // 使「保存模版」按钮 loading 与真实保存结果同步。
                      return new Promise<void>((resolve, reject) => {
                        const frameWin = iframeRef.current?.contentWindow;
                        if (!frameWin) {
                          reject(new Error("找不到编辑器，无法保存"));
                          return;
                        }
                        const timer = window.setTimeout(() => {
                          window.removeEventListener(
                            "message",
                            onSaveResult,
                          );
                          reject(new Error("保存超时"));
                        }, 15000);
                        // 监听编辑器回发的保存结果，resolve/reject 结束 loading
                        const onSaveResult = (e: MessageEvent) => {
                          if (e.source !== frameWin) {
                            return;
                          }
                          const type = (e.data || {}).type;
                          if (type === "SNAP_AI_APPLIED") {
                            window.clearTimeout(timer);
                            window.removeEventListener(
                              "message",
                              onSaveResult,
                            );
                            resolve();
                          } else if (type === "SNAP_AI_SAVE_ERROR") {
                            window.clearTimeout(timer);
                            window.removeEventListener(
                              "message",
                              onSaveResult,
                            );
                            reject(
                              new Error(
                                (e.data && e.data.message) || "保存失败",
                              ),
                            );
                          }
                        };
                        window.addEventListener("message", onSaveResult);
                        frameWin.postMessage(
                          { type: "SNAP_AI_SAVE_REQUEST" },
                          window.location.origin,
                        );
                      });
                    }}
                  />
                )} */}
                {/* 补充信息工具栏：annotationEnabled === 'true' 时展示 */}
                {annotationEnabled && (
                  <AnnotationToolbar
                    annotationMode={annotationMode}
                    saving={saving}
                    editDisabled={editDisabled}
                    onToggleMode={handleToggleMode}
                    onRefresh={handleRefresh}
                    onSave={() => void handleSaveAnnotations()}
                    inModalAlone={inModalAlone}
                  />
                )}
                {annotationEnabled && annotationMode ? (
                  <div className={annotationStyles.annotationLayout}>
                    <div className={annotationStyles.annotationPreviewArea}>
                      {renderPreviewContent}
                    </div>
                    <AnnotationList
                      annotations={annotations}
                      moduleOptions={reportModuleOptions}
                      onModuleChange={updateAnnotationModule}
                      onAddAnnotation={addAnnotation}
                      onConfirm={confirmAnnotation}
                      onCancel={cancelAnnotation}
                      onRemove={removeAnnotation}
                      onEdit={editAnnotation}
                    />
                  </div>
                ) : (
                  renderPreviewContent
                )}
              </div>
            )}
          </div>
        </Card>


        {nestedPreview && (
          <FilePreviewModal
            open
            onClose={() => setNestedPreview(null)}
            fileUrl={nestedPreview.fileUrl}
            fileName={nestedPreview.fileName}
            enableClickTracking
            enableListSnapshotTracking={false}
            trackingListKey={nestedPreview.listKey}
            trackingListName={nestedPreview.listName}
            defaultCustomerInfo={nestedPreview.customerInfo}
            custUid={nestedPreview.custUid}
            moduleResultList={nestedPreview.moduleResultList}
            rootResultId={effectiveResultId}
            rootTemplateId={
              templateInfo?.templateId
                ? String(templateInfo.templateId)
                : undefined
            }
            urlParams={{ sapId, bbkOrgId }}
          />
        )}


        <Modal
          open={!!switchModal}
          title="提示"
          maskClosable={false}
          onCancel={() => setSwitchModal(null)}
          footer={[
            <Button key="switch" onClick={handleModalSwitchDirect}>
              直接切换报告
            </Button>,
            <Button
              key="regen"
              type="primary"
              onClick={handleModalRegenerate}
              loading={saving}
              disabled={saving}
            >
              重新生成报告
            </Button>,
          ]}
        >
          当前报告存在未应用的补充信息，是否根据补充信息重新生成报告？若不重新生成，将清空补充信息列表并切换报告。
        </Modal>


        <Modal
          open={viewModeModal}
          title="提示"
          maskClosable={false}
          onCancel={() => setViewModeModal(false)}
          footer={[
            <Button key="clear" onClick={handleViewModeClear}>
              回到查看模式
            </Button>,
            <Button
              key="regen"
              type="primary"
              onClick={handleViewModeRegenerate}
              loading={saving}
              disabled={saving}
            >
              重新生成报告
            </Button>,
          ]}
        >
          当前报告存在未应用的补充信息数据，是否根据补充信息重新生成报告？若不重新生成，将清空补充信息列表并回到查看模式。
        </Modal>
      </div>
    </FilePreviewPresentationProvider>
  );
}

export default ReportViewPage;
