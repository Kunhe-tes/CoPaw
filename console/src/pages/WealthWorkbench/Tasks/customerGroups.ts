import type { Customer, CustomerField } from "../types";

interface CustomerGroup {
  key: string;
  fields: CustomerField[];
  customers: Customer[];
}

/** 使用结构化组合键，避免字段值包含分隔符时误合并。保留接口首次出现顺序。 */
export function buildCustomerGroups(
  customers: Customer[],
  business: boolean,
): CustomerGroup[] {
  const groups = new Map<string, CustomerGroup>();
  for (const customer of customers) {
    const fields = business ? customer.groupFields ?? [] : [];
    const key = JSON.stringify(
      fields.map((field) => [field.name, field.value]),
    );
    let group = groups.get(key);
    if (!group) {
      group = { key, fields, customers: [] };
      groups.set(key, group);
    }
    group.customers.push(customer);
  }
  return [...groups.values()];
}

/** 只排序分组生成的行数组，保留名单缓存和组间顺序。 */
export function sortCustomersByAum(
  customers: Customer[],
  prioritizeUntouched: boolean,
) {
  const amounts = new Map<Customer, number>();
  for (const customer of customers) {
    const raw = customer.dynamicFields
      ?.find((field) => field.name === "AUM")
      ?.value.trim();
    if (!raw) continue;
    const amount = Number(raw);
    if (Number.isFinite(amount)) amounts.set(customer, amount);
  }
  if (!amounts.size && !prioritizeUntouched) return;
  customers.sort((a, b) => {
    const left = amounts.get(a) ?? -Infinity;
    const right = amounts.get(b) ?? -Infinity;
    if (left !== right) return right - left;
    if (!prioritizeUntouched) return 0;
    return Number(a.touched === 1) - Number(b.touched === 1);
  });
}
