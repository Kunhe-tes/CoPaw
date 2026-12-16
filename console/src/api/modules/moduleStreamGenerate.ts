// !!!! 未同步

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
