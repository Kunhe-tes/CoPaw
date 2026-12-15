/**
 * 智能财富工作台 —— 静态配置
 * 规划、账户、分发用户池、今日客户名单与触达历史均已走真实接口；
 * 本文件仅保留产品大类的静态映射（接口未提供大类清单，前端写死）。
 */

import type { IconName } from "../components/Icon";

interface SceneCategory {
  label: string;
  code: string;
  icon: IconName;
  taskIcon?: IconName;
}

/** 产品大类：中文名 ↔ 英文 code，用于场景接口的 category 字段 */
export const SCENE_CATEGORIES: readonly SceneCategory[] = [
  { label: "保险", code: "insurance", icon: "shield" },
  { label: "贷款", code: "loan", icon: "bank" },
  { label: "存款", code: "deposit", icon: "safe" },
  { label: "理财", code: "finance", icon: "chart", taskIcon: "money" },
  { label: "基金", code: "fund", icon: "pie" },
  { label: "代发", code: "payroll", icon: "money", taskIcon: "user" },
  { label: "客群", code: "customer_segment", icon: "users" },
  { label: "个贷", code: "personal_loan", icon: "bank" },
  { label: "资配", code: "asset_allocation", icon: "pie" },
  { label: "其他", code: "other", icon: "layer" },
];

export function sceneCategoryByCode(code: string) {
  return SCENE_CATEGORIES.find((category) => category.code === code);
}

export function taskCategoryIcon(label: string): IconName {
  const category = SCENE_CATEGORIES.find((item) => item.label === label);
  return category?.taskIcon ?? category?.icon ?? "layer";
}
