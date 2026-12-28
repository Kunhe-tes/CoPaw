import { useEffect, useState } from "react";
import {
  dynamicRenderApi,
  type TemplateInfo,
} from "@/api/modules/dynamicRender";
import { htmlPreviewEventsApi } from "@/api/modules/htmlPreviewEvents";
import type { ModuleResultItem } from "@/api/modules/moduleStreamGenerate";
import { useDynamicRender } from "@/components/agentscope-chat/DynamicRenderContext";

// 只在一次弹窗内共享，切换技能不会重复初始化或丢失等待中的骨架。
export interface SchemeSession {
  templateReady?: Promise<void>;
  pending: Map<string, ModuleResultItem[]>;
}

type State =
  | { phase: "loading" | "empty" | "generating" | "pending" }
  | { phase: "error"; message: string; resetTemplate?: boolean }
  | { phase: "report"; html: string; modules: ModuleResultItem[] };

// 仅在用户触发生成后等待骨架。首次查看 data 为 null 时不轮询。
const SKELETON_DELAY = 2000;
const MAX_CHECKS = 6;

export function useSchemeReport(
  resultId: string,
  templateId: number,
  session: SchemeSession,
) {
  const { initialize, templateList, renderTemplate } = useDynamicRender();
  const [state, setState] = useState<State>({ phase: "loading" });
  const [generate, setGenerate] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    async function query(modules: ModuleResultItem[], attempt: number) {
      const response = await dynamicRenderApi.getRecordData(
        resultId,
        String(templateId),
      );
      if (cancelled) return;
      const { code, data } = response;
      if (data === null && (code === "" || String(code) === "200")) {
        if (!generate && !modules.length) {
          setState({ phase: "empty" });
        } else if (generate && attempt < MAX_CHECKS) {
          schedule(modules, attempt + 1);
        } else {
          setState({ phase: "pending" });
        }
        return;
      }
      if (String(code) !== "200" || !data || typeof data !== "object") {
        throw new Error("查询方案失败");
      }
      // 公共 initialize 在加载中再次调用会立即返回，切换后的报告需等待同一个 Promise。
      session.templateReady ??= initialize({ skipPreload: true });
      await session.templateReady;
      if (cancelled) return;
      // 模板缺失时直接允许重试，避免渲染器一直等待。
      if (
        !templateList.current.some(
          (t: TemplateInfo) => t.templateId === templateId,
        )
      ) {
        setState({
          phase: "error",
          message: "报告模板不可用，请稍后重试",
          resetTemplate: true,
        });
        return;
      }
      const html = await renderTemplate(templateId, data);
      if (cancelled) return;
      if (!html) {
        setState({
          phase: "error",
          message: "报告渲染失败，请重试",
          resetTemplate: true,
        });
        return;
      }
      setState({ phase: "report", html, modules });
    }

    function fail() {
      if (!cancelled)
        setState({ phase: "error", message: "方案加载失败，请重试" });
    }

    function schedule(modules: ModuleResultItem[], attempt: number) {
      timer = window.setTimeout(() => {
        void query(modules, attempt).catch(fail);
      }, SKELETON_DELAY);
    }

    async function start() {
      if (cancelled || !resultId) return;
      if (!generate) return query(session.pending.get(resultId) ?? [], 1);
      const result = await htmlPreviewEventsApi.generateHtml(
        { resultId },
        () => {},
      );
      if (cancelled) return;
      if (!result) {
        setState({ phase: "error", message: "生成方案失败，请重新查询" });
      } else if (!result.needsGeneration) {
        // 查询和点击之间方案可能已生成。
        await query([], MAX_CHECKS);
      } else if (!result.moduleResultList?.length) {
        setState({ phase: "pending" });
      } else {
        session.pending.set(resultId, result.moduleResultList);
        schedule(result.moduleResultList, 1);
      }
    }

    void Promise.resolve().then(start).catch(fail);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [
    session,
    resultId,
    templateId,
    generate,
    initialize,
    templateList,
    renderTemplate,
  ]);

  return {
    state,
    generate: () => {
      if (state.phase !== "empty") return;
      setState({ phase: "generating" });
      setGenerate(true);
    },
  };
}
