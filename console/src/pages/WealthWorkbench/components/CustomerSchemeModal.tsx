import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Button, Empty, Modal, Result, Spin, Tabs } from "antd";
import { DynamicRenderProvider } from "@/components/agentscope-chat/DynamicRenderContext";
import { useModuleStreamFill } from "@/components/agentscope-chat/FilePreviewModal/useModuleStreamFill";
import { htmlPreviewEventsApi } from "@/api/modules/htmlPreviewEvents";
import type { Customer, CustomerSkillResult } from "../types";
import { getSchemeTemplateId } from "../schemeTemplate";
import { type SchemeSession, useSchemeReport } from "./useSchemeReport";
import styles from "./CustomerSchemeModal.module.less";

interface Props {
  customer: Pick<Customer, "custUid" | "name" | "skillList">;
  initialSkillId?: string;
  onClose: () => void;
}

interface ReportProps {
  session: SchemeSession;
  resultId: string;
  templateId: number;
  onViewed: () => void;
  onBusy: (busy: boolean) => void;
  onRetry: (resetTemplate: boolean) => void;
}

function SchemeReport({
  session,
  resultId,
  templateId,
  onViewed,
  onBusy,
  onRetry,
}: ReportProps) {
  const { state, generate } = useSchemeReport(resultId, templateId, session);
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const modules = state.phase === "report" ? state.modules : undefined;
  const { startFill, isFilling } = useModuleStreamFill({
    iframeRef,
    moduleResultList: modules,
  });
  const placeholders = useRef<{ node: Element; original: ChildNode | null }[]>(
    [],
  );
  const [readyToFill, setReadyToFill] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [fillError, setFillError] = useState(false);
  const busy =
    state.phase === "generating" ||
    isFilling ||
    (!!modules?.length && !loaded && !fillError);

  // iframe 可能在公共 Hook 重置模块状态前就触发 load，等重置完成再启动回填。
  useEffect(() => {
    if (!readyToFill) return;
    startFill(resultId);
    setLoaded(true);
  }, [readyToFill, resultId, startFill]);

  useLayoutEffect(() => {
    onBusy(busy);
    return () => onBusy(false);
  }, [busy, onBusy]);

  useLayoutEffect(() => {
    if (!loaded || isFilling || fillError) return;
    // 公共 Hook 在失败时也会结束 filling，未替换的占位内容不能计作成功查看。
    if (
      placeholders.current.some(
        ({ node, original }) =>
          !node.innerHTML.trim() || node.firstChild === original,
      )
    ) {
      setFillError(true);
      return;
    }
    onViewed();
  }, [loaded, isFilling, fillError, onViewed]);

  if (state.phase === "empty") {
    return (
      <Empty description="当前技能暂无经营方案">
        <Button type="primary" onClick={generate}>
          生成方案
        </Button>
      </Empty>
    );
  }
  if (state.phase === "pending") {
    return (
      <Result
        status="info"
        title="方案正在后台生成"
        subTitle="请稍后重新查询"
        extra={<Button onClick={() => onRetry(false)}>重新查询</Button>}
      />
    );
  }
  if (state.phase === "error" || fillError) {
    return (
      <Result
        status="warning"
        title={state.phase === "error" ? state.message : "报告模块加载失败"}
        extra={
          <Button
            onClick={() =>
              onRetry(state.phase === "error" && !!state.resetTemplate)
            }
          >
            重新查询
          </Button>
        }
      />
    );
  }
  if (state.phase !== "report") {
    return (
      <div className={styles.loading}>
        <Spin />
        {busy ? "正在生成方案…" : "正在查询方案…"}
      </div>
    );
  }

  function onLoad() {
    const doc = iframeRef.current?.contentDocument;
    // 部分浏览器会在 srcDoc 写入前先触发一次空白页 load。
    if (
      !doc ||
      loaded ||
      readyToFill ||
      (doc.URL === "about:blank" && !doc.body?.hasChildNodes())
    )
      return;
    const pending = modules?.filter((item) => item.needRerun) ?? [];
    for (const item of pending) {
      const target = Array.from(doc.querySelectorAll("[data-target-id]")).find(
        (node) => node.getAttribute("data-target-id") === String(item.moduleId),
      );
      if (!item.params || !item.moduleId || !target) {
        setFillError(true);
        return;
      }
      const node = target.querySelector(".js-view-edit") ?? target;
      placeholders.current.push({ node, original: node.firstChild });
    }
    if (pending.length) setReadyToFill(true);
    else setLoaded(true);
  }
  return (
    <iframe
      ref={iframeRef}
      className={styles.report}
      title="经营方案内容"
      srcDoc={state.html}
      onLoad={onLoad}
    />
  );
}

export default function CustomerSchemeModal({
  customer,
  initialSkillId,
  onClose,
}: Props) {
  const [session] = useState<SchemeSession>(() => ({ pending: new Map() }));
  const tabs = new Map<string, CustomerSkillResult>();
  for (const skill of customer.skillList ?? []) {
    const id = typeof skill.resultId === "string" ? skill.resultId.trim() : "";
    const key = JSON.stringify([skill.skillId, id]);
    if (!tabs.has(key)) tabs.set(key, { ...skill, resultId: id });
  }
  const entries = Array.from(tabs);
  const [activeKey, setActiveKey] = useState<string>();
  const selected =
    entries.find(([key]) => key === activeKey) ??
    entries.find(([, skill]) => skill.skillId === initialSkillId) ??
    entries[0];
  const active = selected?.[1];
  const resultId = active?.resultId ?? "";
  const templateId = getSchemeTemplateId();
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<{ next?: string }>();
  const [templateVersion, setTemplateVersion] = useState(0);
  const [retry, setRetry] = useState(0);
  const viewed = useRef(new Set<string>());

  function leave(next?: string) {
    if (next) setActiveKey(next);
    else onClose();
  }
  function requestLeave(next?: string) {
    if (busy) setConfirm({ next });
    else leave(next);
  }

  function recordView(skill: CustomerSkillResult) {
    session.pending.delete(resultId);
    const key = JSON.stringify([skill.skillId, resultId]);
    if (viewed.current.has(key)) return;
    viewed.current.add(key);
    void htmlPreviewEventsApi.recordClick({
      button_id: "plan",
      button_name: "查看方案",
      button_type: "plan",
      button_text: "📋 查看方案",
      event_type: "button_click",
      customer_id: customer.custUid,
      customer_name: customer.name,
      customer_info: { customer_id: customer.custUid, name: customer.name },
      cron_task_id: skill.jobId,
      trace_id: skill.traceId,
      file_name: skill.filename,
      template_type: "sub",
      template_id: templateId,
      result_id: resultId,
      page_source: "WP_AGENT_WORKSPACE_TASK_LIST",
      platform_source: "WP",
      clicked_at: new Date().toISOString(),
    });
  }

  return (
    <>
      <Modal
        open
        centered
        width="min(1368px, 95vw)"
        title="客户经营方案"
        className={styles.modal}
        footer={null}
        onCancel={() => requestLeave()}
      >
        <div className={styles.panel}>
          {active && (
            <Tabs
              activeKey={selected[0]}
              onChange={requestLeave}
              items={entries.map(([key, skill]) => ({
                key,
                label: skill.skillName || skill.skillId,
              }))}
            />
          )}
          <DynamicRenderProvider key={templateVersion}>
            <div className={styles.content}>
              {!active || !resultId || /^(null|undefined)$/i.test(resultId) ? (
                <Empty
                  description={active ? "当前技能缺少报告编号" : "暂无经营方案"}
                />
              ) : (
                <SchemeReport
                  key={JSON.stringify([selected[0], retry])}
                  session={session}
                  resultId={resultId}
                  templateId={templateId}
                  onBusy={setBusy}
                  onViewed={() => recordView(active)}
                  onRetry={(resetTemplate) => {
                    if (resetTemplate) {
                      session.templateReady = undefined;
                      setTemplateVersion((n) => n + 1);
                    }
                    setRetry((n) => n + 1);
                  }}
                />
              )}
            </div>
          </DynamicRenderProvider>
        </div>
      </Modal>
      <Modal
        open={!!confirm}
        centered
        title="中断方案生成？"
        okText={confirm?.next ? "中断并切换" : "中断并关闭"}
        cancelText="继续生成"
        onCancel={() => setConfirm(undefined)}
        onOk={() => {
          setConfirm(undefined);
          session.pending.delete(resultId);
          leave(confirm?.next);
        }}
      >
        当前方案正在生成，离开后将中断在线生成。
      </Modal>
    </>
  );
}
