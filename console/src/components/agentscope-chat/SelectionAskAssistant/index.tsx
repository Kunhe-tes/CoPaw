
/**
 * !!!!省略
 */
export interface SelectionAskAssistantProps {
  /** 报告 iframe 引用 */
  iframeRef: React.RefObject<HTMLIFrameElement | null>;
  /** 是否启用划词问问小助功能 */
  enabled: boolean;
  /** 切换标签/报告时用于重建监听的 key */
  resetKey?: string | number;
}

function SelectionAskAssistant(props: SelectionAskAssistantProps) {
  return (
      <div>SelectionAskAssistant</div>
  )
}

export default SelectionAskAssistant
