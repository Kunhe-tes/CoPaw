import { type ModuleResultItem } from "@/api/modules/moduleStreamGenerate"


export function useModuleStreamFill(options: {
  iframeRef: React.RefObject<HTMLIFrameElement | null>;
  /** 待在线生成的模块清单（needRerun=true 的模块才会触发生成） */
  moduleResultList?: ModuleResultItem[] | null;
}) {
  const startFill = (resultId) => {
    console.log('resultId',resultId)
  }
  const isFilling = false
  return { startFill, isFilling }
}
