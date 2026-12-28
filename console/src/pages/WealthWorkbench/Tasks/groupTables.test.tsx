import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Customer } from "../types";
import { dynamicRenderApi } from "@/api/modules/dynamicRender";
import { htmlPreviewEventsApi } from "@/api/modules/htmlPreviewEvents";
import * as wealthApi from "../api";
import * as insuranceApi from "./InsuranceTracking/api";
import { useIframeStore } from "@/stores/iframeStore";
import Tasks from "./index";
import styles from "../index.module.less";

const state = vi.hoisted(() => ({
  customers: [] as Customer[],
  customersLoading: false,
  todayCounts: {
    targetCusCount: 42,
    todayTouchCount: 5,
    sevenDayTouchCount: 10,
    unTouchedCount: 37,
  },
  customerCounts: {
    targetCusCount: 42,
    todayTouchCount: 5,
    sevenDayTouchCount: 10,
    unTouchedCount: 37,
  },
  pendingCustomers: [] as Customer[],
  customerListsLoading: false,
  doneCustomers: [] as Customer[],
  plans: [
    {
      id: "plan",
      name: "经营规划",
      source: "我的关注",
      publishStatus: "published",
      start: "2020-01-01",
      end: "2030-12-31",
      items: [
        {
          id: "skill",
          sceneName: "资产到期经营",
          categoryLabel: "理财",
          start: "2020-01-01",
          end: "2030-12-31",
          schedule: { type: "daily" },
        },
      ],
    },
  ],
  plansLoaded: true,
  refreshTodayCustomers: vi.fn().mockResolvedValue(undefined),
  loadTodayCustomers: vi.fn().mockResolvedValue(undefined),
  loadCustomerLists: vi.fn().mockResolvedValue(undefined),
  openDialog: vi.fn(),
  removeCustomer: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("../store", () => ({
  useCanAccess: () => true,
  useWealthStore: (selector: (value: typeof state) => unknown) =>
    selector(state),
}));

const initialPlans = structuredClone(state.plans);

afterEach(cleanup);
beforeEach(() => {
  vi.clearAllMocks();
  state.plans = structuredClone(initialPlans);
  state.pendingCustomers = [];
  state.doneCustomers = [];
  state.customers = ["48", "48", "50"].map((age, index) => ({
    id: `c${index}`,
    custUid: `c${index}`,
    skillId: "skill",
    name: `客户${index}`,
    label: "",
    reason: "经营机会",
    category: "理财",
    task: "资产到期经营",
    done: false,
    channel: "",
    time: "",
    note: "",
    groupFields: [
      { name: "age", label: "年龄", value: age },
      { name: "risk", label: "风险等级", value: "稳健型" },
    ],
  }));
});

describe("经营分类独立表格", () => {
  it.each(["business", "customer", "pending", "done"] as const)(
    "%s 名单展示最近接触时间，缺失时保留占位",
    (view) => {
      state.customers[0].time = "2026-10-23 09:30:00";
      state.customers.forEach((customer) => {
        customer.groupFields = [];
      });
      state.pendingCustomers = state.doneCustomers = state.customers;
      render(
        <MemoryRouter>
          <Tasks
            page={view === "business" || view === "customer" ? "today" : view}
          />
        </MemoryRouter>,
      );
      if (view === "customer") {
        fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
      }
      const table = screen.getByRole("table");
      const headers = within(table).getAllByRole("columnheader");
      const columnIndex = headers.findIndex(
        (header) => header.textContent === "最近接触时间",
      );
      expect(columnIndex).toBeGreaterThan(-1);
      const rows = within(table).getAllByRole("row");
      const timeCell = within(rows[1]).getAllByRole("cell")[columnIndex];
      expect(timeCell).toHaveTextContent("2026-10-23 09:30:00");
      expect(timeCell).toHaveAttribute("title", "2026-10-23 09:30:00");
      expect(
        within(rows[2]).getAllByRole("cell")[columnIndex],
      ).toHaveTextContent("—");
    },
  );

  it.each(["today", "pending", "done"] as const)(
    "%s 经营场景筛选匹配任一场景，可叠加标签并清除，汇总保持不变",
    (page) => {
      const customer = state.customers[0];
      state.customers = [
        {
          ...customer,
          id: "a",
          name: "多场景客户",
          skillNames: ["场景甲", "场景乙"],
          label: "行长指派",
        },
        {
          ...customer,
          id: "b",
          name: "单场景客户",
          skillNames: ["场景甲"],
          label: "我的关注",
        },
        { ...customer, id: "c", name: "其他场景客户", skillNames: ["场景丙"] },
        { ...customer, id: "d", name: "缺少场景客户", skillNames: undefined },
      ].map((item) => ({ ...item, groupFields: [], done: page === "done" }));
      state.pendingCustomers = state.doneCustomers = state.customers;
      render(
        <MemoryRouter>
          <Tasks page={page} />
        </MemoryRouter>,
      );
      if (page === "today") {
        expect(
          screen.queryByRole("button", { name: "筛选经营场景" }),
        ).not.toBeInTheDocument();
        fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
      }
      fireEvent.click(screen.getByRole("button", { name: "筛选经营场景" }));
      const menu = screen.getByRole("menu", { name: "筛选经营场景" });
      expect(within(menu).getAllByText("场景甲")).toHaveLength(1);
      fireEvent.click(within(menu).getByText("场景乙"));
      expect(screen.getByText("多场景客户")).toBeInTheDocument();
      expect(screen.queryByText("单场景客户")).not.toBeInTheDocument();
      expect(screen.queryByText("其他场景客户")).not.toBeInTheDocument();
      expect(screen.queryByText("缺少场景客户")).not.toBeInTheDocument();
      expect(screen.getByText(/目标客户/)).toHaveTextContent("目标客户 42 人");
      fireEvent.click(screen.getByRole("button", { name: "筛选重点标签" }));
      fireEvent.click(
        within(screen.getByRole("dialog", { name: "筛选重点标签" })).getByRole(
          "button",
          { name: /^我的关注/ },
        ),
      );
      expect(screen.getByText("暂无符合条件的客户")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "清除重点标签筛选" }));
      expect(screen.getByText("多场景客户")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "清除经营场景筛选" }));
      expect(screen.getByText("单场景客户")).toBeInTheDocument();
      expect(screen.getByText("缺少场景客户")).toBeInTheDocument();
    },
  );

  it("同分类同名场景按 ID 独立选中、查询和筛选，改名保留选择，移除后回退", () => {
    const first = state.plans[0].items[0];
    state.plans[0].items.push({ ...first, id: "skill-2" });
    const customer = state.customers[0];
    state.customers = [
      { ...customer, id: "first", name: "首个场景客户" },
      { ...customer, id: "second", skillId: "skill-2", name: "第二场景客户" },
    ];
    const renderTasks = () => (
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>
    );
    const { rerender } = render(renderTasks());
    const buttons = screen.getAllByRole("button", {
      name: "我的关注资产到期经营",
    });
    expect(buttons[0]).toHaveClass(styles.active);
    expect(buttons[1]).not.toHaveClass(styles.active);
    expect(screen.getByText("首个场景客户")).toBeInTheDocument();
    expect(screen.queryByText("第二场景客户")).not.toBeInTheDocument();
    fireEvent.click(buttons[1]);
    expect(buttons[0]).not.toHaveClass(styles.active);
    expect(buttons[1]).toHaveClass(styles.active);
    expect(state.loadTodayCustomers).toHaveBeenLastCalledWith(
      "business",
      "skill-2",
    );
    expect(screen.getByText("第二场景客户")).toBeInTheDocument();
    expect(screen.queryByText("首个场景客户")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "刷新工作任务" }));
    expect(state.refreshTodayCustomers).toHaveBeenLastCalledWith(
      "business",
      "skill-2",
    );
    state.plans = [
      {
        ...state.plans[0],
        items: [
          first,
          {
            ...first,
            id: "skill-2",
            sceneName: "重命名场景",
            categoryLabel: "基金",
          },
        ],
      },
    ];
    rerender(renderTasks());
    expect(
      screen.getByRole("button", { name: "我的关注重命名场景" }),
    ).toHaveClass(styles.active);
    expect(screen.getByText("当前任务：重命名场景")).toBeInTheDocument();
    expect(screen.getByText("第二场景客户")).toBeInTheDocument();
    state.plans = [{ ...state.plans[0], items: [first] }];
    rerender(renderTasks());
    expect(
      screen.getByRole("button", { name: "我的关注资产到期经营" }),
    ).toHaveClass(styles.active);
    expect(state.loadTodayCustomers).toHaveBeenLastCalledWith(
      "business",
      "skill",
    );
    expect(screen.getByText("首个场景客户")).toBeInTheDocument();
    expect(screen.queryByText("第二场景客户")).not.toBeInTheDocument();
  });

  it("客户经营清单组内按 AUM 数值降序，同额沿用触达顺序，缺失和非法值排最后", () => {
    const template = state.customers[0];
    state.customers = [
      { name: "缺失", value: undefined },
      { name: "小额", value: "99.9" },
      { name: "大额已触达", value: "736136.17", touched: 1 },
      { name: "无效", value: "未提供" },
      { name: "零值", value: "0" },
      { name: "大额未触达", value: "736136.17" },
      { name: "另一组", value: "900000" },
    ].map(({ name, value, touched }) => ({
      ...template,
      id: name,
      name,
      touched: touched ?? 0,
      groupFields: name === "另一组" ? [] : template.groupFields,
      dynamicFields:
        value === undefined
          ? [{ name: "other", label: "AUM", value: "999999" }]
          : [{ name: "AUM", label: "资产", value }],
    }));
    const original = state.customers.map((customer) => customer.name);
    render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    const names = (table: HTMLElement) =>
      within(table)
        .getAllByRole("row")
        .slice(1)
        .map((row) => within(row).getAllByRole("cell")[0].textContent);
    expect(screen.getAllByRole("table").map(names)).toEqual([
      ["大额未触达", "大额已触达", "小额", "零值", "缺失", "无效"],
      ["另一组"],
    ]);
    expect(state.customers.map((customer) => customer.name)).toEqual(original);
    fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
    expect(names(screen.getByRole("table"))).toEqual([
      "另一组",
      "大额未触达",
      "大额已触达",
      "小额",
      "零值",
      "缺失",
      "无效",
    ]);
  });

  it.each(["pending", "done"] as const)(
    "%s 按 AUM 降序，同额及没有 AUM 时保持接口顺序",
    (page) => {
      const customers = state.customers.map((customer, index) => ({
        ...customer,
        done: page === "done",
        touched: index === 1 ? 1 : 0,
      }));
      state.pendingCustomers = state.doneCustomers = customers;
      const table = () => (
        <MemoryRouter>
          <Tasks page={page} />
        </MemoryRouter>
      );
      const { rerender } = render(table());
      const names = () =>
        screen
          .getAllByRole("row")
          .slice(1)
          .map((row) => within(row).getAllByRole("cell")[0].textContent);
      expect(names()).toEqual(["客户0", "客户1", "客户2"]);
      state.pendingCustomers = state.doneCustomers = customers.map(
        (customer, index) => ({
          ...customer,
          dynamicFields: [
            { name: "AUM", label: "资产", value: index === 0 ? "9" : "100.50" },
          ],
        }),
      );
      rerender(table());
      expect(names()).toEqual(["客户1", "客户2", "客户0"]);
    },
  );

  it("今日任务各分类内待处理优先，同状态保持原顺序，不改变分类和缓存顺序", () => {
    const template = state.customers[0];
    state.customers = [
      { name: "A1", age: "48", touched: 1 },
      { name: "B1", age: "50", touched: 1 },
      { name: "A2", age: "48", touched: 0 },
      { name: "A3", age: "48", touched: 3 },
      { name: "B2", age: "50", touched: 0 },
      { name: "A4", age: "48", touched: 0 },
    ].map(({ name, age, touched }) => ({
      ...template,
      id: name,
      name,
      touched,
      groupFields: [{ name: "age", label: "年龄", value: age }],
    }));
    render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    const names = (table: HTMLElement) =>
      within(table)
        .getAllByRole("row")
        .slice(1)
        .map((row) => within(row).getAllByRole("cell")[0].textContent);
    expect(screen.getAllByRole("table").map(names)).toEqual([
      ["A2", "A3", "A4", "A1"],
      ["B2", "B1"],
    ]);
    fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
    expect(names(screen.getByRole("table"))).toEqual([
      "A2",
      "A3",
      "B2",
      "A4",
      "A1",
      "B1",
    ]);
    expect(state.customers.map((customer) => customer.name)).toEqual([
      "A1",
      "B1",
      "A2",
      "A3",
      "B2",
      "A4",
    ]);
  });

  it("已完成列表与记录弹窗将强接触展示为已接触，其他方式保持原值", () => {
    state.doneCustomers = state.customers.map((customer, index) => ({
      ...customer,
      done: true,
      channel: ["强接触", "电话", "企微"][index],
    }));
    render(
      <MemoryRouter>
        <Tasks page="done" />
      </MemoryRouter>,
    );
    const cells = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[4]);
    expect(cells[0]).toHaveTextContent("已接触");
    expect(cells[0]).not.toHaveTextContent("强接触");
    expect(cells[1]).toHaveTextContent("电话");
    expect(cells[2]).toHaveTextContent("企微");
    fireEvent.click(
      within(cells[0].closest("tr")!).getByRole("button", { name: "查看记录" }),
    );
    const calls = state.openDialog.mock.calls;
    const dialog = calls[calls.length - 1]?.[0];
    expect(dialog.title).toBe("客户触达记录");
    const { container } = render(dialog.body);
    expect(
      within(container).getByText("触达方式").parentElement,
    ).toHaveTextContent("已接触");
    expect(container).not.toHaveTextContent("强接触");
    expect(state.doneCustomers[0].channel).toBe("强接触");
  });

  it("已完成展示后端四项统计，搜索不改变统计口径", () => {
    state.doneCustomers = state.customers.map((customer) => ({
      ...customer,
      touched: 1,
      done: true,
    }));
    state.customers = [];
    render(
      <MemoryRouter>
        <Tasks page="done" />
      </MemoryRouter>,
    );
    expect(screen.queryByText(/累计已完成|今日已完成/)).not.toBeInTheDocument();
    expect(screen.getByText(/七日内已触达/)).toHaveTextContent(
      "七日内已触达 10 人",
    );
    expect(screen.getByText(/目标客户/)).toHaveTextContent("目标客户 42 人");
    expect(screen.getByText(/今日已触达/)).toHaveTextContent("今日已触达 5 人");
    expect(screen.getByText(/^待处理/)).toHaveTextContent("待处理 37 人");
    fireEvent.change(
      screen.getByRole("textbox", { name: "搜索客户或经营机会" }),
      { target: { value: "客户1" } },
    );
    expect(screen.getByText(/七日内已触达/)).toHaveTextContent(
      "七日内已触达 10 人",
    );
    expect(screen.getByText(/目标客户/)).toHaveTextContent("目标客户 42 人");
    expect(screen.getByText(/今日已触达/)).toHaveTextContent("今日已触达 5 人");
    expect(screen.getByText(/^待处理/)).toHaveTextContent("待处理 37 人");
  });

  it.each(["business", "customer"] as const)(
    "%s 接触状态筛选联动名单且保留后端统计，支持清除，非 1 均为未接触",
    (view) => {
      const template = state.customers[0];
      state.customers = [0, 1, 3, null].map((touched, index) => ({
        ...template,
        id: `status-${index}`,
        name: `状态客户${index}`,
        touched,
        label: index % 2 === 0 ? "行长指派" : "我的关注",
        groupFields: [],
      }));
      render(
        <MemoryRouter>
          <Tasks page="today" />
        </MemoryRouter>,
      );
      if (view === "customer")
        fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
      fireEvent.click(screen.getByRole("button", { name: "筛选接触状态" }));
      const dialog = screen.getByRole("dialog", { name: "筛选接触状态" });
      expect(
        within(dialog).getByRole("button", { name: /^全部状态/ }),
      ).toHaveTextContent("4");
      expect(
        within(dialog).getByRole("button", { name: /^未接触/ }),
      ).toHaveTextContent("3");
      expect(
        within(dialog).queryByRole("button", { name: /^未知/ }),
      ).toBeNull();
      fireEvent.click(within(dialog).getByRole("button", { name: /^已接触/ }));
      expect(screen.getAllByRole("row")).toHaveLength(2);
      expect(screen.getByText(/七日内已触达/)).toHaveTextContent(
        "七日内已触达 10 人",
      );
      expect(screen.getByText(/目标客户/)).toHaveTextContent("目标客户 42 人");
      expect(screen.getByText(/今日已触达/)).toHaveTextContent(
        "今日已触达 5 人",
      );
      expect(screen.getByText(/^待处理/)).toHaveTextContent("待处理 37 人");
      fireEvent.click(screen.getByRole("button", { name: "清除接触状态筛选" }));
      expect(screen.getAllByRole("row")).toHaveLength(5);
      fireEvent.click(screen.getByRole("button", { name: "筛选接触状态" }));
      fireEvent.click(
        within(screen.getByRole("dialog", { name: "筛选接触状态" })).getByRole(
          "button",
          { name: /^未接触/ },
        ),
      );
      expect(screen.getAllByRole("cell", { name: "未接触" })).toHaveLength(3);
      expect(screen.getAllByRole("row")).toHaveLength(4);
      expect(screen.getByText(/^待处理/)).toHaveTextContent("待处理 37 人");
      if (view === "customer") {
        fireEvent.click(screen.getByRole("button", { name: "筛选重点标签" }));
        fireEvent.click(
          within(
            screen.getByRole("dialog", { name: "筛选重点标签" }),
          ).getByRole("button", { name: /^行长指派/ }),
        );
        expect(screen.getAllByRole("row")).toHaveLength(3);
        expect(screen.getByText("状态客户0")).toBeInTheDocument();
        expect(screen.getByText("状态客户2")).toBeInTheDocument();
        fireEvent.click(
          screen.getByRole("button", { name: /筛选接触状态，当前/ }),
        );
        const choices = screen.getByRole("dialog", { name: "筛选接触状态" });
        expect(
          within(choices).getByRole("button", { name: /^全部状态/ }),
        ).toHaveTextContent("2");
        expect(
          within(choices).getByRole("button", { name: /^已接触/ }),
        ).toHaveTextContent("0");
      }
    },
  );

  it("接触状态筛选无结果时展示筛选空态，切换视角仍保留筛选", () => {
    state.customers = state.customers.map((customer) => ({
      ...customer,
      touched: 0,
      groupFields: [],
    }));
    render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("button", { name: "筛选接触状态" }));
    expect(
      within(screen.getByRole("dialog")).queryByRole("button", {
        name: /^未知/,
      }),
    ).not.toBeInTheDocument();
    fireEvent.click(
      within(screen.getByRole("dialog", { name: "筛选接触状态" })).getByRole(
        "button",
        { name: /^已接触/ },
      ),
    );
    expect(screen.getByText("暂无符合条件的客户")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
    expect(
      screen.getByRole("button", { name: "筛选接触状态，当前：已接触" }),
    ).toBeInTheDocument();
    expect(screen.getByText("暂无符合条件的客户")).toBeInTheDocument();
  });

  it.each(["today", "pending", "done"] as const)(
    "%s 的经营场景默认两项，支持展开收起与查看完整名称",
    async (page) => {
      const fullName = "高净值客户理财到期资金承接与长期资产配置".repeat(4);
      state.customers[0].skillNames = [
        fullName,
        "信贷需求挖掘",
        "家庭保险保障",
        "存款资金承接",
      ];
      state.pendingCustomers = state.customers;
      state.doneCustomers = state.customers;
      render(
        <MemoryRouter>
          <Tasks page={page} />
        </MemoryRouter>,
      );
      if (page === "today")
        fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
      const preview = screen.getByText(fullName);
      const cell = preview.closest("td")!;
      expect(within(cell).getAllByRole("listitem")).toHaveLength(2);
      expect(within(cell).queryByText("家庭保险保障")).not.toBeInTheDocument();
      const toggle = within(cell).getByRole("button", {
        name: "展开剩余 2 项",
      });
      expect(toggle).toHaveAttribute("aria-expanded", "false");
      fireEvent.click(toggle);
      expect(within(cell).getAllByRole("listitem")).toHaveLength(4);
      expect(within(cell).getByText("家庭保险保障")).toBeInTheDocument();
      expect(toggle).toHaveAttribute("aria-expanded", "true");
      fireEvent.click(within(cell).getByRole("button", { name: "收起" }));
      expect(within(cell).getAllByRole("listitem")).toHaveLength(2);
      expect(preview).toHaveAttribute("tabindex", "0");
      fireEvent.mouseEnter(preview);
      expect(await screen.findByRole("tooltip")).toHaveTextContent(fullName);
      fireEvent.mouseLeave(preview);
      fireEvent.focus(preview);
      expect(await screen.findByRole("tooltip")).toHaveTextContent(fullName);
    },
  );

  it.each(["business", "customer", "pending"] as const)(
    "%s 经营方案列紧邻执行列，表头与操作单元格一致",
    (view) => {
      state.pendingCustomers = state.customers;
      render(
        <MemoryRouter>
          <Tasks page={view === "pending" ? "pending" : "today"} />
        </MemoryRouter>,
      );
      if (view === "customer") {
        fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
      }
      for (const table of screen.getAllByRole("table")) {
        const headers = within(table).getAllByRole("columnheader");
        const schemeIndex = headers.findIndex(
          (header) => header.textContent === "经营方案",
        );
        expect(schemeIndex).toBeGreaterThan(-1);
        expect(headers[schemeIndex + 1]).toHaveTextContent("执行");
        for (const row of within(table).getAllByRole("row").slice(1)) {
          const cells = within(row).getAllByRole("cell");
          expect(
            within(cells[schemeIndex]).getByRole("button", {
              name: "查看经营方案",
            }),
          ).toBeInTheDocument();
          expect(
            within(cells[schemeIndex + 1]).getByRole("button", {
              name: "电访",
            }),
          ).toBeInTheDocument();
        }
      }
    },
  );

  it("今日任务客户视角在标签之后展示接口技能名称，缺失时保留占位", () => {
    state.customers[0].skillNames = ["接口技能一", "接口技能二"];
    const { rerender } = render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    expect(
      screen.queryByRole("columnheader", { name: "经营场景" }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
    const table = screen.getByRole("table");
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((th) => th.textContent),
    ).toEqual([
      "客户姓名",
      "重点标签",
      "经营场景",
      "经营机会",
      "客户指标",
      "接触状态",
      "最近接触时间",
      "经营方案",
      "执行",
    ]);
    const rows = within(table).getAllByRole("row");
    expect(within(rows[1]).getAllByRole("cell")[2]).toHaveTextContent(
      /接口技能一.*接口技能二/,
    );
    expect(within(rows[2]).getAllByRole("cell")[2]).toHaveTextContent("--");
    state.customers = [];
    rerender(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    expect(
      screen.getByText("暂无符合条件的客户").closest("td"),
    ).toHaveAttribute("colspan", "9");
  });

  it.each(["business", "customer"] as const)(
    "今日任务 %s 按 touched 展示接触状态，人数使用后端统计",
    (view) => {
      const statuses = [0, 1, 3, 2, -1, null, undefined];
      const template = state.customers[0];
      state.customers = statuses.map((touched, index) => ({
        ...template,
        id: `cust-${index}`,
        touched,
        // 故意与 touched 相反，验证接触状态展示以接口原值为准。
        done: touched !== 1,
        groupFields: [],
      }));
      const { rerender } = render(
        <MemoryRouter>
          <Tasks page="today" />
        </MemoryRouter>,
      );
      if (view === "customer") {
        fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
      }
      const headers = screen.getAllByRole("columnheader");
      const statusColumn = headers.findIndex(
        (th) => th.textContent === "接触状态",
      );
      expect(statusColumn).toBeGreaterThan(-1);
      const cells = screen
        .getAllByRole("row")
        .slice(1)
        .map((row) => within(row).getAllByRole("cell")[statusColumn]);
      expect(cells.map((cell) => cell.textContent)).toEqual([
        "未接触",
        "未接触",
        "未接触",
        "未接触",
        "未接触",
        "未接触",
        "已接触",
      ]);
      cells.forEach((cell, index) => {
        expect(cell.firstElementChild).toHaveClass(
          index === 6 ? styles.green : styles.emptyTag,
        );
      });
      expect(screen.getByText(/七日内已触达/)).toHaveTextContent(
        "七日内已触达 10 人",
      );
      expect(screen.getByText(/目标客户/)).toHaveTextContent("目标客户 42 人");
      expect(screen.getByText(/今日已触达/)).toHaveTextContent(
        "今日已触达 5 人",
      );
      expect(screen.getByText(/^待处理/)).toHaveTextContent("待处理 37 人");
      state.customers = [];
      rerender(
        <MemoryRouter>
          <Tasks page="today" />
        </MemoryRouter>,
      );
      expect(screen.getByRole("cell")).toHaveAttribute(
        "colspan",
        String(headers.length),
      );
    },
  );

  it.each(["pending", "done"] as const)(
    "%s 在标签之后展示接口技能名称，并保持空态列数一致",
    (page) => {
      const customers = state.customers.map((customer, index) => ({
        ...customer,
        skillNames: index === 0 ? ["接口技能一", "接口技能二"] : [],
        done: page === "done",
      }));
      state.pendingCustomers = customers;
      state.doneCustomers = customers;
      const { rerender } = render(
        <MemoryRouter>
          <Tasks page={page} />
        </MemoryRouter>,
      );
      const table = screen.getByRole("table");
      const headers = within(table).getAllByRole("columnheader");
      expect(headers.slice(0, 4).map((th) => th.textContent)).toEqual([
        "客户姓名",
        "重点标签",
        "经营场景",
        page === "done" ? "客户指标" : "经营机会",
      ]);
      expect(headers).toHaveLength(8);
      if (page === "done") {
        expect(headers.map((th) => th.textContent)).toEqual([
          "客户姓名",
          "重点标签",
          "经营场景",
          "客户指标",
          "触达方式",
          "最近接触时间",
          "完成时间",
          "经营结果",
        ]);
        expect(
          within(table).queryByRole("columnheader", { name: "经营任务" }),
        ).not.toBeInTheDocument();
      }
      const rows = within(table).getAllByRole("row");
      expect(within(rows[1]).getAllByRole("cell")[2]).toHaveTextContent(
        /接口技能一.*接口技能二/,
      );
      expect(within(rows[2]).getAllByRole("cell")[2]).toHaveTextContent("--");
      state.pendingCustomers = [];
      state.doneCustomers = [];
      rerender(
        <MemoryRouter>
          <Tasks page={page} />
        </MemoryRouter>,
      );
      expect(screen.getByRole("cell")).toHaveAttribute("colspan", "8");
    },
  );

  it("长技能名称的提示同时保留完整名称和来源规划，兼容键盘聚焦", async () => {
    const scene = state.plans[0].items[0];
    const originalName = scene.sceneName;
    const fullName = "高价值动账客户经营".repeat(8);
    scene.sceneName = fullName;
    try {
      render(
        <MemoryRouter>
          <Tasks page="today" />
        </MemoryRouter>,
      );
      const button = screen.getByRole("button", { name: new RegExp(fullName) });
      expect(button).not.toHaveAttribute("title");
      fireEvent.mouseEnter(button);
      const tooltip = await screen.findByRole("tooltip");
      expect(tooltip).toHaveTextContent(`技能名称：${fullName}`);
      expect(tooltip).toHaveTextContent("来源规划：经营规划");
      fireEvent.mouseLeave(button);
      fireEvent.focus(button);
      expect(await screen.findByRole("tooltip")).toHaveTextContent(fullName);
    } finally {
      scene.sceneName = originalName;
    }
  });

  it("每个分类有独立表头，分类栏位于表格外并显示人数", () => {
    render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    const tables = screen.getAllByRole("table");
    expect(tables).toHaveLength(2);
    expect(
      within(tables[0]).getByRole("columnheader", { name: "客户姓名" }),
    ).toBeInTheDocument();
    expect(
      within(tables[1]).getByRole("columnheader", { name: "客户姓名" }),
    ).toBeInTheDocument();
    const heading = screen.getByRole("button", {
      name: "年龄：48 / 风险等级：稳健型，2 人",
    });
    expect(heading).toHaveTextContent("年龄：48 / 风险等级：稳健型");
    expect(heading.closest("table")).toBeNull();
    expect(within(tables[0]).getByText("客户0")).toBeInTheDocument();
    expect(within(tables[0]).queryByText("客户2")).not.toBeInTheDocument();
    expect(within(tables[1]).getByText("客户2")).toBeInTheDocument();
    fireEvent.click(heading);
    expect(screen.getAllByRole("table")).toHaveLength(1);
    expect(heading).toHaveAttribute("aria-expanded", "false");
    expect(
      document.getElementById(heading.getAttribute("aria-controls")!),
    ).toHaveAttribute("hidden");
    fireEvent.click(heading);
    expect(screen.getAllByRole("table")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
    expect(screen.getAllByRole("table")).toHaveLength(1);
    expect(
      screen.queryByRole("button", {
        name: "年龄：48 / 风险等级：稳健型，2 人",
      }),
    ).not.toBeInTheDocument();
  });

  it("空分类配置保持一张表格，空名单也保留表头与空态", () => {
    state.customers = state.customers.map((customer) => ({
      ...customer,
      groupFields: [],
    }));
    const { rerender } = render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    expect(screen.getAllByRole("table")).toHaveLength(1);
    expect(
      screen.queryByRole("heading", { level: 3, name: /年龄/ }),
    ).not.toBeInTheDocument();
    state.customers = [];
    rerender(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    expect(screen.getAllByRole("table")).toHaveLength(1);
    expect(
      screen.getByRole("columnheader", { name: "客户姓名" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/暂无客户名单/)).toBeInTheDocument();
  });
});

describe("移除客户", () => {
  it.each(["today", "pending"] as const)(
    "%s 选择原因后提交英文类型和中文文案",
    (page) => {
      state.pendingCustomers = state.customers;
      render(
        <MemoryRouter>
          <Tasks page={page} />
        </MemoryRouter>,
      );
      fireEvent.click(screen.getAllByRole("button", { name: "移除" })[0]);
      const initial = state.openDialog.mock.calls[0][0];
      expect(initial.title).toBe(
        page === "pending" ? "移出待触达名单" : "移出客户清单",
      );
      expect(initial.titleHint).toBe(
        page === "today"
          ? "客户本次移出后，30天内不再纳入推荐客户清单"
          : undefined,
      );
      expect(initial.buttons[1].disabled).toBe(true);

      const { unmount } = render(initial.body);
      expect(screen.getByText("客户姓名：客户0")).toBeInTheDocument();
      const reasons = screen.getAllByRole("radio");
      expect(reasons).toHaveLength(8);
      expect(reasons[6]).toHaveAccessibleName("近期联系过");
      expect(reasons[7]).toHaveAccessibleName("其他");
      fireEvent.click(screen.getByLabelText("AI经营建议不准"));
      unmount();
      const selected = state.openDialog.mock.calls[1][0];
      expect(selected.buttons[1].disabled).toBe(false);
      selected.buttons[1].onClick();
      expect(state.removeCustomer).toHaveBeenCalledWith(
        {
          custUid: "c0",
          custName: "客户0",
          reasonType: "inaccurate_ai_advice",
          reasonName: "AI经营建议不准",
        },
        page,
        "business",
        "skill",
      );
    },
  );

  it("选择其他时要求填写自定义原因，并提交去除首尾空格的内容", () => {
    render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getAllByRole("button", { name: "移除" })[0]);
    const initial = state.openDialog.mock.calls[0][0];
    const { unmount } = render(initial.body);
    fireEvent.click(screen.getByLabelText("其他"));
    unmount();

    const other = state.openDialog.mock.calls[1][0];
    expect(other.buttons[1].disabled).toBe(true);
    const otherForm = render(other.body);
    const input = otherForm.getByLabelText("请输入不联系这位客户的原因");
    expect(input).toHaveAttribute("maxlength", "100");
    fireEvent.change(input, { target: { value: "  客户要求月底再联系  " } });
    otherForm.unmount();

    const custom = state.openDialog.mock.calls[2][0];
    expect(custom.buttons[1].disabled).toBe(false);
    custom.buttons[1].onClick();
    expect(state.removeCustomer).toHaveBeenCalledWith(
      expect.objectContaining({
        reasonType: "other",
        reasonName: "客户要求月底再联系",
      }),
      "today",
      "business",
      "skill",
    );
  });

  it("已完成名单不展示移除入口", () => {
    state.doneCustomers = state.customers;
    render(
      <MemoryRouter>
        <Tasks page="done" />
      </MemoryRouter>,
    );
    expect(
      screen.queryByRole("button", { name: "移除" }),
    ).not.toBeInTheDocument();
  });
});

describe("普通任务查看经营方案", () => {
  afterEach(() => vi.restoreAllMocks());

  it.each(["business", "customer", "pending"] as const)(
    "%s 按命中技能查询，忽略名单行的方案状态、报告 ID 和旧链接",
    async (view) => {
      Object.assign(state.customers[0], {
        hasPlan: false,
        custLogResultId: "row",
        link: "https://wealth.example/reportView?resultId=old",
        skillList: [
          { skillId: "sub", skillName: "子技能", resultId: "sub-report" },
          {
            skillId: "skill",
            skillName: "当前技能",
            resultId: "current-report",
          },
        ],
      });
      state.pendingCustomers = state.customers;
      const query = vi
        .spyOn(dynamicRenderApi, "getRecordData")
        .mockImplementation(() => new Promise(() => {}));
      const generate = vi
        .spyOn(htmlPreviewEventsApi, "generateHtml")
        .mockResolvedValue(null);
      render(
        <MemoryRouter>
          <Tasks page={view === "pending" ? "pending" : "today"} />
        </MemoryRouter>,
      );
      if (view === "customer")
        fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
      fireEvent.click(
        screen.getAllByRole("button", { name: "查看经营方案" })[0],
      );
      expect(
        await screen.findByRole("tab", { name: "子技能" }, { timeout: 4000 }),
      ).toHaveAttribute("aria-selected", String(view !== "business"));
      await waitFor(() =>
        expect(query).toHaveBeenCalledWith(
          view === "business" ? "current-report" : "sub-report",
          "337",
        ),
      );
      expect(generate).not.toHaveBeenCalled();
      expect(state.openDialog).not.toHaveBeenCalled();
    },
  );
});

describe("客户清单操作埋点", () => {
  afterEach(() => vi.restoreAllMocks());

  it.each([
    ["business", 2, false],
    ["customer", 2, false],
    ["pending", 2, false],
    ["customer", 1, true],
    ["customer", 1, false],
    ["customer", 0, false],
  ] as const)(
    "%s 有 %i 项技能时按项上报电访和洞察（缺少结果 ID：%s）",
    async (view, skillCount, missingResult) => {
      const customer = state.customers[0];
      customer.custUid = "CUST-001";
      customer.bbkOrgId = "ORG-001";
      customer.skillList = Array.from({ length: skillCount }, (_, index) => ({
        skillId: `skill-${index}`,
        skillName: `场景${index}`,
        jobId: `job-${index}`,
        filename: `customer-list-${index}.html`,
        traceId: `trace-${index}`,
        templateId: index === 0 ? undefined : 128 + index,
        resultId: missingResult ? undefined : `result-${index}`,
      }));
      state.pendingCustomers = state.customers;
      const recordClick = vi
        .spyOn(htmlPreviewEventsApi, "recordClick")
        .mockResolvedValue({ success: true });
      const signature = vi
        .spyOn(wealthApi, "fetchSchemeSignature")
        .mockResolvedValue("signature");
      const win = { location: { href: "" } };
      vi.spyOn(window, "open").mockReturnValue(win as Window);
      render(
        <MemoryRouter>
          <Tasks page={view === "pending" ? "pending" : "today"} />
        </MemoryRouter>,
      );
      if (view === "customer") {
        fireEvent.click(screen.getByRole("button", { name: "客户视角" }));
      }
      fireEvent.click(
        screen.getAllByRole("button", { name: "查看经营方案" })[0],
      );
      expect(recordClick).not.toHaveBeenCalled();
      for (const [label, buttonId] of [
        ["客户洞察", "insight"],
        ["电访", "phone"],
      ]) {
        recordClick.mockClear();
        fireEvent.click(screen.getAllByRole("button", { name: label })[0]);
        expect(recordClick).toHaveBeenCalledTimes(Math.max(skillCount, 1));
        recordClick.mock.calls.forEach(([payload], index) => {
          const skill = customer.skillList?.[index];
          expect(payload).toMatchObject({
            customer_id: "CUST-001",
            customer_name: customer.name,
            customer_info: { customer_id: "CUST-001", name: customer.name },
            button_id: buttonId,
            button_type: buttonId,
            button_name: label,
            button_text: label,
            event_type: "button_click",
            page_source: "WP_AGENT_WORKSPACE_TASK_LIST",
            platform_source: "WP",
            cron_task_id: skill?.jobId,
            trace_id: skill?.traceId,
            file_name: skill?.filename,
          });
          expect(payload.template_type).toBe(
            skill?.resultId ? "sub" : undefined,
          );
          expect(payload.template_id).toBe(
            skill?.resultId ? (skill.templateId ?? 337) : undefined,
          );
          expect(payload.result_id).toBe(skill?.resultId);
          expect(payload.file_url).toBeUndefined();
          expect(Number.isNaN(Date.parse(payload.clicked_at!))).toBe(false);
          expect(payload.clicked_at).toBe(
            recordClick.mock.calls[0][0].clicked_at,
          );
        });
      }
      await Promise.resolve();
      expect(signature).toHaveBeenCalledTimes(2);
      expect(signature).toHaveBeenLastCalledWith("CUST-001", "ORG-001");
      expect(win.location.href).not.toBe("");
    },
  );
});

it("姓名悬停满 400ms 才查询，再次聚焦复用进行中和已完成的查询", async () => {
  vi.useFakeTimers();
  let finish!: (name: string) => void;
  const lookup = vi.spyOn(wealthApi, "fetchCustomerName").mockImplementation(
    () =>
      new Promise<string>((resolve) => {
        finish = resolve;
      }),
  );
  try {
    render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    const name = screen.getByText("客户0");
    fireEvent.mouseEnter(name);
    act(() => vi.advanceTimersByTime(399));
    fireEvent.mouseLeave(name);
    act(() => vi.advanceTimersByTime(500));
    expect(lookup).not.toHaveBeenCalled();
    fireEvent.mouseEnter(name);
    act(() => vi.advanceTimersByTime(400));
    expect(lookup).toHaveBeenCalledWith("c0", expect.any(AbortSignal));
    fireEvent.mouseLeave(name);
    fireEvent.focus(name);
    act(() => vi.advanceTimersByTime(400));
    expect(lookup).toHaveBeenCalledTimes(1);
    await act(async () => finish("朱风"));
    expect(screen.getByText("朱风")).toBeInTheDocument();
    expect(name).toHaveTextContent("客户0");
    fireEvent.blur(name);
    await act(async () => {
      fireEvent.focus(name);
      vi.advanceTimersByTime(400);
    });
    expect(screen.getByText("朱风")).toBeInTheDocument();
    expect(lookup).toHaveBeenCalledTimes(1);
  } finally {
    cleanup();
    vi.useRealTimers();
    lookup.mockRestore();
  }
});

it("切换用户或分行后重新查询同一客户，离开任务页时取消请求", async () => {
  vi.useFakeTimers();
  const { userId, bbk } = useIframeStore.getState();
  const lookup = vi
    .spyOn(wealthApi, "fetchCustomerName")
    .mockResolvedValueOnce("甲客户")
    .mockResolvedValueOnce("乙客户")
    .mockImplementationOnce(() => new Promise(() => {}));
  try {
    useIframeStore.getState().setContext({ userId: "first", bbk: "110" });
    const view = render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    fireEvent.focus(screen.getByText("客户0"));
    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    expect(screen.getByText("甲客户")).toBeInTheDocument();
    act(() => useIframeStore.getState().setContext({ userId: "second" }));
    expect(screen.queryByText("甲客户")).toBeNull();
    fireEvent.focus(screen.getByText("客户0"));
    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    expect(screen.getByText("乙客户")).toBeInTheDocument();
    act(() => useIframeStore.getState().setContext({ bbk: "120" }));
    expect(screen.queryByText("乙客户")).toBeNull();
    fireEvent.focus(screen.getByText("客户0"));
    await act(async () => {
      vi.advanceTimersByTime(400);
    });
    expect(lookup).toHaveBeenCalledTimes(3);
    view.unmount();
    expect(lookup.mock.calls[2][1].aborted).toBe(true);
  } finally {
    cleanup();
    vi.useRealTimers();
    useIframeStore.getState().setContext({ userId, bbk });
    lookup.mockRestore();
  }
});

it("姓名查询显示加载态，5 秒超时后仅在再次悬停时重试", async () => {
  vi.useFakeTimers();
  const lookup = vi
    .spyOn(wealthApi, "fetchCustomerName")
    .mockImplementationOnce(() => new Promise(() => {}))
    .mockResolvedValueOnce("朱风");
  try {
    render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    const name = screen.getByText("客户0");
    fireEvent.mouseEnter(name);
    act(() => vi.advanceTimersByTime(400));
    act(() => vi.advanceTimersByTime(4999));
    expect(screen.getByText("查询中…")).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByText("姓名查询失败，请重试")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(5000));
    expect(lookup).toHaveBeenCalledTimes(1);
    fireEvent.mouseLeave(name);
    fireEvent.mouseEnter(name);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(400);
    });
    expect(screen.getByText("朱风")).toBeInTheDocument();
    expect(lookup).toHaveBeenCalledTimes(2);
  } finally {
    cleanup();
    vi.useRealTimers();
    lookup.mockRestore();
  }
});

it("快速聚焦或按 Esc 不查询，键盘和鼠标切换时只保留一个真实姓名", async () => {
  vi.useFakeTimers();
  const lookup = vi
    .spyOn(wealthApi, "fetchCustomerName")
    .mockResolvedValueOnce("甲客户")
    .mockResolvedValueOnce("乙客户");
  const advance = async (ms: number) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  };
  try {
    render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    const first = screen.getByText("客户0");
    const second = screen.getByText("客户1");
    fireEvent.focus(first);
    await advance(399);
    fireEvent.blur(first);
    fireEvent.focus(second);
    await advance(399);
    fireEvent.keyDown(second, { key: "Escape" });
    await advance(500);
    expect(lookup).not.toHaveBeenCalled();
    fireEvent.blur(second);
    fireEvent.focus(first);
    await advance(400);
    expect(screen.getByText("甲客户")).toBeInTheDocument();
    fireEvent.mouseEnter(second);
    await advance(200);
    expect(screen.queryByText("甲客户")).toBeNull();
    fireEvent.blur(first);
    fireEvent.focus(second);
    await advance(199);
    expect(lookup).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(screen.getByText("乙客户")).toBeInTheDocument();
    expect(screen.queryByText("甲客户")).toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    await advance(500);
    expect(screen.queryByText("乙客户")).toBeNull();
    expect(lookup).toHaveBeenCalledTimes(2);
  } finally {
    cleanup();
    vi.useRealTimers();
    lookup.mockRestore();
  }
});

it("保险核心跟踪与经营清单按客户 UID 共用姓名缓存和气泡", async () => {
  vi.useFakeTimers();
  const lookup = vi
    .spyOn(wealthApi, "fetchCustomerName")
    .mockResolvedValueOnce("朱风")
    .mockResolvedValueOnce("林芳");
  const tracking = vi
    .spyOn(insuranceApi, "fetchInsuranceTracking")
    .mockResolvedValue({
      customers: [
        { id: "trace-1", custUid: "c0", name: "朱*", intention: 2 },
        { id: "trace-2", custUid: "insurance-only", name: "林*", intention: 3 },
        { id: "trace-3", custUid: "", name: "缺少编号", intention: 0 },
      ],
      counts: { customers: 3, highIntention: 1, tracking: 3 },
    });
  const advance = async (ms: number) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  };
  try {
    render(
      <MemoryRouter>
        <Tasks page="today" />
      </MemoryRouter>,
    );
    fireEvent.mouseEnter(screen.getByText("客户0"));
    await advance(400);
    expect(screen.getByText("朱风")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: /我的关注\s*保险核心跟踪/ }),
    );
    await advance(0);
    expect(screen.queryByText("朱风")).toBeNull();
    expect(screen.getByText("缺少编号")).not.toHaveAttribute("tabindex");
    fireEvent.mouseEnter(screen.getByText("朱*"));
    await advance(400);
    expect(screen.getByText("朱风")).toBeInTheDocument();
    expect(lookup).toHaveBeenCalledTimes(1);
    fireEvent.focus(screen.getByText("林*"));
    await advance(399);
    expect(lookup).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(lookup).toHaveBeenLastCalledWith(
      "insurance-only",
      expect.any(AbortSignal),
    );
    expect(screen.queryByText("朱风")).toBeNull();
    expect(screen.getByText("林芳")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    await advance(200);
    expect(screen.queryByText("林芳")).toBeNull();
  } finally {
    cleanup();
    vi.useRealTimers();
    lookup.mockRestore();
    tracking.mockRestore();
  }
});
