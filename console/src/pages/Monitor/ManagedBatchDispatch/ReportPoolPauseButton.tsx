import { useCallback, useState } from "react";
import { Button, Popconfirm, message } from "antd";
import { managedBatchBoard } from "@/api/modules/managedBatchBoard";
import { useBoardResource } from "./useBoardResource";

/**
 * 个人报告池技能维度暂停按钮：
 * 不传 skillId 时作用于当前渠道全部技能；传入 skillId 时只作用于该技能。
 */
export default function ReportPoolPauseButton({
  source,
  skillId,
  scopeLabel,
  onChanged,
}: {
  source: string;
  skillId?: string;
  scopeLabel?: string;
  onChanged?: () => void;
}) {
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);
  const load = useCallback(
    (signal: AbortSignal) => {
      void revision;
      return managedBatchBoard.reportPoolPauseStatus(source, skillId, signal);
    },
    [source, skillId, revision],
  );
  const resource = useBoardResource(load);
  const status = resource.value;
  const allPaused = Boolean(status?.all_paused);
  const skillPaused = Boolean(status?.skill_paused);
  const paused = skillId ? allPaused || skillPaused : allPaused;
  const globalBlocked = Boolean(skillId && allPaused);
  const disabled = resource.loading || saving || !status || globalBlocked;
  const label = skillId
    ? paused
      ? "恢复该技能"
      : "暂停该技能"
    : paused
    ? "恢复所有个人报告"
    : "一键暂停";
  const pauseTitle = skillId
    ? `暂停技能${scopeLabel ? `「${scopeLabel}」` : ""}下的所有个人报告？`
    : "一键暂停所有个人报告？";
  const title = globalBlocked
    ? "个人报告池已全部暂停，请先恢复所有个人报告"
    : resource.error
    ? `暂停状态加载失败：${resource.error}`
    : undefined;
  const change = async (next: boolean) => {
    if (disabled) return;
    setSaving(true);
    try {
      await managedBatchBoard.setReportPoolPaused(source, {
        sourceId: source,
        paused: next,
        ...(skillId ? { skillId } : {}),
      });
      setRevision((value) => value + 1);
      onChanged?.();
    } catch {
      message.error(
        skillId
          ? "技能个人报告暂停状态更新失败，请重试"
          : "个人报告池暂停状态更新失败，请重试",
      );
    } finally {
      setSaving(false);
    }
  };
  if (!paused) {
    return (
      <Popconfirm
        title={pauseTitle}
        description="暂停期间不会派发新的个人报告；正在执行中的报告继续完成。"
        okText="确认暂停"
        cancelText="取消"
        okButtonProps={{ danger: true }}
        disabled={disabled}
        onConfirm={() => change(true)}
      >
        <Button
          size={skillId ? "middle" : "small"}
          danger
          loading={resource.loading || saving}
          disabled={disabled}
          title={title}
        >
          {label}
        </Button>
      </Popconfirm>
    );
  }
  return (
    <Button
      size={skillId ? "middle" : "small"}
      loading={saving}
      disabled={disabled}
      title={title}
      onClick={() => void change(false)}
    >
      {label}
    </Button>
  );
}
