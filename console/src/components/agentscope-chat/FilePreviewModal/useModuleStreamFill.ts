import { useCallback, useEffect, useRef, useState } from "react";
import {
  reportModuleHtml,
  streamModuleGenerate,
  type ModuleResultItem,
} from "@/api/modules/moduleStreamGenerate";

/**
 * 报告模块在线流式生成回填 Hook
 *
 * 使用场景：嵌套预览（经营方案报告）打开时携带 moduleResultList，
 * 其中 needRerun=true 的模块尚未生成，报告 HTML 中对应
 * data-target-id=moduleId 的节点内为「生成中」占位提示。
 *
 * 工作方式（iframe 加载完成后由调用方触发 startFill）：
 *  1. 在 iframe contentDocument 中按 data-target-id 定位占位节点；
 *  2. 并行调用 aplus 网关流式接口（每个模块一个请求）；
 *  3. 首个增量到达时替换占位内容，后续增量追加（rAF 节流合并，避免高频 reflow）；
 *  4. 全部通过 contentDocument 局部更新 DOM，不触碰 React state / srcDoc，
 *     因此不会导致 iframe 重建或整页重渲染。
 *
 * 卸载 / 重复触发时通过 AbortController 中断未完成的流。
 */

/** 单个模块占位节点内可编辑内容的选择器（与补充信息模块解析保持一致） */
const MODULE_CONTENT_SELECTOR = ".js-view-edit";

/** 首帧 content 命中该文本时视为模型报错，需重新发起流式生成 */
const MODEL_ERROR_KEYWORD = "模型错误";

/** 模型报错时的最大重试次数（不含首次请求） */
const MODEL_ERROR_MAX_RETRY = 3;

/** 回填节点的核心逻辑：首个增量替换占位，后续增量追加 */
function applyModuleDelta(
  node: Element,
  fullContent: string,
): void {
  const contentNode =
    node.querySelector(MODULE_CONTENT_SELECTOR) || node;
  contentNode.innerHTML = fullContent;
}

export function useModuleStreamFill(options: {
  iframeRef: React.RefObject<HTMLIFrameElement | null>;
  /** 待在线生成的模块清单（needRerun=true 的模块才会触发生成） */
  moduleResultList?: ModuleResultItem[] | null;
}) {
  const { iframeRef, moduleResultList } = options;

  // 当前批次的 AbortController（重复触发 / 卸载时中断）
  const abortRef = useRef<AbortController | null>(null);

  // 待生成模块清单快照：iframe load 时读取，避免闭包过期
  const moduleListRef = useRef<ModuleResultItem[] | null>(null);
  moduleListRef.current = moduleResultList ?? null;

  // 是否已对当前报告内容执行过回填（避免 iframe 重复 load 时重复请求）
  const filledRef = useRef(false);

  // 模块流式生成进行中：存在未完成的模块流时为 true。
  // 期间报告内容尚未真正加载完成，调用方应禁止进入补充信息 / AI 调试等编辑模式
  const [isFilling, setIsFilling] = useState(false);

  // 卸载 / 清单变化时中断进行中的流并重置标记。
  // 注意：依赖使用「清单内容签名」而非数组引用，避免父组件重渲染产生新数组引用时
  // 误中断正在进行的流式生成（否则 isFilling 与实际生成状态会不一致）。
  const moduleListSignature = (moduleResultList || [])
    .map((item) => `${item.moduleId}:${item.needRerun ? 1 : 0}`)
    .join("|");
  useEffect(() => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    filledRef.current = false;
    // 清单变化后旧流已中断，同步解除「生成中」状态，避免关闭确认等逻辑读取到过期状态
    setIsFilling(false);
  }, [moduleListSignature]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  /**
   * 启动模块流式生成回填。应在报告 iframe onLoad 后调用。
   * 无待生成模块或已执行过时为幂等空操作。
   */
  const startFill = useCallback((resultId) => {
    const modules = (moduleListRef.current || []).filter(
      (item) => item.needRerun && item.moduleId && item.params,
    );
    if (!modules.length || filledRef.current || !resultId) {
      return;
    }

    const doc = iframeRef.current?.contentDocument;
    if (!doc) {
      return;
    }

    // 仅当报告中确实存在对应占位节点时才发起请求
    const targets = modules
      .map((module) => ({
        module,
        node: doc.querySelector(
          `[data-target-id="${module.moduleId}"]`,
        ),
      }))
      .filter(
        (item): item is { module: ModuleResultItem; node: Element } =>
          item.node !== null,
      );
    if (!targets.length) {
      return;
    }

    filledRef.current = true;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setIsFilling(true);

    // 所有模块流结束后（成功/失败/中断）统一解除"生成中"状态
    let pendingCount = targets.length;
    const settleOne = () => {
      pendingCount -= 1;
      if (pendingCount <= 0) {
        setIsFilling(false);
      }
    };

    // 各模块并行流式生成；单模块失败仅提示，不影响其他模块
    targets.forEach(({ module, node }) => {
      // rAF 节流：合并高频增量，避免每次 chunk 都触发 reflow
      let rafId: number | null = null;
      // 本次（含重试）累积的全量内容，供 onChunk 与兜底回填共用
      let full = "";
      const flush = () => {
        rafId = null;
        applyModuleDelta(node, full);
      };
      const scheduleFlush = () => {
        if (rafId === null) {
          rafId = window.requestAnimationFrame(flush);
        }
      };
      const cancelRaf = () => {
        if (rafId !== null) {
          window.cancelAnimationFrame(rafId);
          rafId = null;
        }
      };

      /**
       * 执行一次流式生成。
       * 首帧 content 命中「模型错误」时视为模型报错，需重新发起请求：
       *  - 重试次数未超过 MODEL_ERROR_MAX_RETRY 时，清空占位并递归重试；
       *  - 达到最大重试次数后，直接将报错 content 展示到占位节点。
       * @param attempt 当前是第几次请求（首次为 0）
       */
      const runStream = (attempt: number) => {
        // 每次请求前重置本次累积内容与节流状态
        full = "";
        cancelRaf();
        // 标记首帧是否已判定（只需检测首帧 content）
        let firstFrameChecked = false;

        streamModuleGenerate(module.params as Record<string, unknown>, {
          signal: controller.signal,
          onChunk: (chunk) => {
            if (chunk.operate === "replace") {
              full = chunk.delta;
            } else {
              full += chunk.delta;
            }

            // 首帧检测：content 含「模型错误」说明模型报错
            if (!firstFrameChecked) {
              firstFrameChecked = true;
              if (full.includes(MODEL_ERROR_KEYWORD)) {
                if (attempt < MODEL_ERROR_MAX_RETRY) {
                  // 未达上限：中断当前流并重新发起请求
                  console.warn(
                    `[ModuleStream] 模块 ${module.moduleId} 首帧命中「${MODEL_ERROR_KEYWORD}」，第 ${attempt + 1
                    } 次重试`,
                  );
                  cancelRaf();
                  runStream(attempt + 1);
                  return;
                }
                // 达到上限：直接展示报错内容，不再重试
                console.warn(
                  `[ModuleStream] 模块 ${module.moduleId} 重试 ${MODEL_ERROR_MAX_RETRY} 次后仍报错，${full}`,
                );
                cancelRaf();
                // applyModuleDelta(node, full);
                return;
              }
            }
            scheduleFlush();
          },
        })
          .then((content) => {
            cancelRaf();
            // 首帧已命中模型错误并触发重试 / 展示：本次结果不再处理
            if (firstFrameChecked && full.includes(MODEL_ERROR_KEYWORD)) {
              // 达到上限的场景已在 onChunk 中展示错误内容，此处结束该模块
              if (attempt >= MODEL_ERROR_MAX_RETRY) {
                settleOne();
              }
              return;
            }
            // 流结束后用最终全量内容兜底回填（防止 rAF 被中断导致内容缺失）
            if (content) {
              applyModuleDelta(node, content);
            }
            // 渲染完成后将模块 HTML 回传后端持久化保存（失败不影响页面展示）
            if (content) {
              reportModuleHtml(
                module.params as Record<string, unknown>,
                content,
                resultId,
              )
                .then((res) => {
                  if (res?.returnCode && res.returnCode !== "SUC0000") {
                    console.warn(
                      `[ModuleStream] 模块 ${module.moduleId} HTML 上报失败:`,
                      res.errorMsg || res.returnCode,
                    );
                  }
                })
                .catch((error) => {
                  console.warn(
                    `[ModuleStream] 模块 ${module.moduleId} HTML 上报异常:`,
                    error,
                  );
                });
            }
            settleOne();
          })
          .catch((error) => {
            cancelRaf();
            if ((error as Error)?.name === "AbortError") {
              // 主动中断（重试 / 卸载 / 清单变化）不结算，交由后续流程处理
              return;
            }
            console.warn(
              `[ModuleStream] 模块 ${module.moduleId} 在线生成失败:`,
              error,
            );
            // const contentNode =
            //   node.querySelector(MODULE_CONTENT_SELECTOR) || node;
            // contentNode.innerHTML =
            //   '<div style="padding:12px;color:#999;font-size:13px;">内容生成失败，请刷新重试。</div>';
            settleOne();
          });
      };

      runStream(0);
    });
  }, [iframeRef]);

  return { startFill, isFilling };
}
