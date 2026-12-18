import { useMemo } from "react";
import { Alert, Empty, Grid, Modal, Spin } from "antd";
import dayjs from "dayjs";
import ReactECharts from "echarts-for-react";
import type { EChartsOption, LineSeriesOption } from "echarts";
import type { CronDispatchCapacityItem } from "@/api/modules/monitor";
import { sampledOccupancy } from "../CronBatchDispatch/workerHistory";

type Point = [time: number, value: number | null];
type TrendLine = {
  name: string;
  data: Point[];
  color: string;
  step?: boolean;
  dash?: boolean;
};

const AXIS_GROUPS = [[0, 1]];
const AXES = AXIS_GROUPS.flat();

function valueAt(data: Point[], time: number) {
  let value: number | null = null;
  for (const [at, current] of data) {
    if (at > time) break;
    value = current;
  }
  return value ?? "—";
}

function workerTrendOption(
  capacity: CronDispatchCapacityItem[],
  from: number,
  to: number,
  compact: boolean,
): EChartsOption {
  const tickFormat = to - from > 86_400_000 ? "MM-DD HH:mm" : "HH:mm";
  const samples = capacity
    .map((row) => ({ row, time: Date.parse(row.created_at) }))
    .sort((a, b) => a.time - b.time || a.row.id - b.row.id);
  const sampled = (
    read: (row: CronDispatchCapacityItem) => number | null,
  ): Point[] => samples.map(({ row, time }) => [time, read(row)]);
  // 累计执行结果和累计派发请求暂不加载，等待聚合查询优化。
  const panels: {
    title: string;
    unit: string;
    lines: TrendLine[];
  }[] = [
    {
      title: "Worker 容量",
      unit: "个",
      lines: [
        {
          name: "有效 Worker",
          data: sampled((row) => row.effective_workers),
          color: "#3769FC",
          step: true,
        },
        {
          name: "占用 Worker",
          data: sampled(sampledOccupancy),
          color: "#8059AE",
          dash: true,
        },
      ],
    },
    {
      title: "待运行任务",
      unit: "条",
      lines: [
        {
          name: "待运行任务（采样）",
          data: sampled((row) =>
            sampledOccupancy(row) === null ? null : row.pending_count,
          ),
          color: "#B55D1E",
        },
      ],
    },
  ];
  const plotHeight = compact ? 74 : 142;
  const layout = panels.map((_, index) => ({
    top: 58 + index * (compact ? 135 : 220),
    left: compact ? 52 : "6%",
    right: compact ? 18 : "6%",
    labelLeft: 16,
  }));
  const series: LineSeriesOption[] = panels.flatMap((panel, index) =>
    panel.lines.map((line) => ({
      type: "line",
      name: line.name,
      xAxisIndex: index,
      yAxisIndex: index,
      data: line.data,
      step: line.step ? "end" : false,
      showSymbol: line.data.length < 2,
      connectNulls: false,
      itemStyle: { color: line.color },
      lineStyle: { color: line.color, type: line.dash ? "dashed" : "solid" },
    })),
  );
  return {
    animation: false,
    aria: { enabled: true },
    title: panels.map((panel, index) => ({
      text: `${panel.title}（${panel.unit}）`,
      left: layout[index].labelLeft,
      top: layout[index].top - 53,
      textStyle: { fontSize: 13, color: "#27344A" },
    })),
    legend: panels.map((panel, index) => ({
      data: panel.lines.map((line) => line.name),
      type: "scroll",
      top: layout[index].top - 32,
      left: layout[index].labelLeft,
      right: layout[index].right,
      itemWidth: 13,
      textStyle: { fontSize: 11 },
    })),
    grid: layout.map(({ top, left, right }) => ({
      top,
      left,
      right,
      height: plotHeight,
    })),
    xAxis: AXES.map((i) => ({
      type: "time",
      gridIndex: i,
      min: from,
      max: to,
      axisLabel: {
        show: AXIS_GROUPS.some(([, bottomAxis]) => i === bottomAxis),
        hideOverlap: true,
        formatter: (value: number) => dayjs(value).format(tickFormat),
      },
    })),
    yAxis: AXES.map((gridIndex) => ({
      type: "value",
      gridIndex,
      min: 0,
      minInterval: 1,
      splitNumber: 3,
      axisLabel: { fontSize: 11 },
    })),
    axisPointer: {
      link: AXIS_GROUPS.map((axes) => ({ xAxisIndex: axes })),
    },
    tooltip: {
      trigger: "axis",
      renderMode: "richText",
      confine: true,
      formatter: (params) => {
        const item = (Array.isArray(params) ? params[0] : params) as
          | { axisIndex?: number; axisValue?: number }
          | undefined;
        const time = Number(item?.axisValue);
        const group = AXIS_GROUPS.find((axes) =>
          axes.includes(item?.axisIndex ?? -1),
        );
        if (!group || !Number.isFinite(time)) return "";
        return [
          dayjs(time).format("MM-DD HH:mm:ss"),
          ...group.flatMap((index) => {
            const { lines, unit } = panels[index];
            return lines.map(
              (line) => `${line.name} ${valueAt(line.data, time)} ${unit}`,
            );
          }),
        ].join("\n");
      },
    },
    dataZoom: AXIS_GROUPS.flatMap((axes) => [
      {
        type: "inside" as const,
        xAxisIndex: axes,
        filterMode: "none" as const,
      },
      {
        type: "slider" as const,
        xAxisIndex: axes,
        filterMode: "none" as const,
        top: layout[axes[1]].top + plotHeight + 32,
        left: layout[axes[0]].left,
        right: layout[axes[0]].right,
        height: 18,
      },
    ]),
    series,
  };
}

export type WorkerTrendScope = {
  source: string;
  start: string;
  end: string;
  refresh: number;
};

export default function WorkerTrendDialog({
  pool,
  history,
  scope,
  onClose,
  title,
  loading = false,
  error,
}: {
  pool: CronDispatchCapacityItem;
  history: CronDispatchCapacityItem[];
  scope: WorkerTrendScope;
  onClose: () => void;
  title?: string;
  loading?: boolean;
  error?: string;
}) {
  const compact = Grid.useBreakpoint().md === false;
  const { start, end } = scope;
  const { provider_id, model_id } = pool;
  const option = useMemo(() => {
    const from = Date.parse(start);
    const to = Math.min(Date.parse(end), Date.now());
    if (!(from < to)) return null;
    const withinRange = (value: string) => {
      const time = Date.parse(value);
      return time >= from && time <= to;
    };
    const capacity = history.filter(
      (row) =>
        row.provider_id === provider_id &&
        row.model_id === model_id &&
        withinRange(row.created_at),
    );
    return capacity.length
      ? workerTrendOption(capacity, from, to, compact)
      : null;
  }, [history, provider_id, model_id, start, end, compact]);
  return (
    <Modal
      open
      title={`${title ?? `${provider_id} / ${model_id}`} · 运行趋势`}
      width={1120}
      footer={null}
      onCancel={onClose}
    >
      <p>容量和积压来自 Worker 容量快照。</p>
      {error && <Alert type="error" message="运行趋势加载失败" />}
      <Spin spinning={loading}>
        {option ? (
          <ReactECharts
            option={option}
            notMerge
            style={{ height: compact ? 340 : 480, width: "100%" }}
          />
        ) : (
          !loading &&
          !error && <Empty description="当前时间范围内暂无趋势记录" />
        )}
      </Spin>
    </Modal>
  );
}
