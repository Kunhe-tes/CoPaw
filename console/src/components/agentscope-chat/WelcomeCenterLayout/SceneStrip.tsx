import { useId, useLayoutEffect, useRef, useState } from "react";
import { DownOutlined } from "@ant-design/icons";
import type { ScenarioPresetScenario } from "@/api/types/scenarioPreset";
import { sceneWidths } from "./sceneWidths";

interface Props {
  scenarios: ScenarioPresetScenario[];
  selectedId?: string;
  disabled: boolean;
  onSelect: (scenario: ScenarioPresetScenario) => void;
}

export default function SceneStrip({
  scenarios,
  selectedId,
  disabled,
  onSelect,
}: Props) {
  const listId = useId();
  const strip = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [overflow, setOverflow] = useState(false);
  const [expanded, setExpanded] = useState(false);

  useLayoutEffect(() => {
    const root = strip.current!;
    const row = list.current!;
    const layout = root.closest<HTMLElement>(".welcome-center-layout");
    function measure() {
      const buttons = Array.from(row.children) as HTMLButtonElement[];
      // Measure in catalog order without the toggle or a vertical scrollbar.
      root.classList.add("is-measuring");
      for (const button of buttons) button.style.width = "";
      const natural = new Map(
        buttons.map((button) => [button, button.getBoundingClientRect().width]),
      );
      const gap = parseFloat(getComputedStyle(row).columnGap) || 0;
      function pack(width: number) {
        const sizes = sceneWidths(
          buttons.map((button) => natural.get(button)!),
          width,
          gap,
        );
        buttons.forEach((button, index) => {
          button.style.width = sizes[index] + "px";
        });
      }

      pack(row.getBoundingClientRect().width);
      const wraps = row.scrollHeight > row.clientHeight;
      root.classList.remove("is-measuring");
      setOverflow(wraps);
      if (!wraps) setExpanded(false);

      if (wraps && overflow) {
        // Match the selected-first order of the collapsed list.
        const active = buttons.findIndex((button) =>
          button.classList.contains("is-active"),
        );
        if (!expanded && active > 0)
          buttons.unshift(...buttons.splice(active, 1));
        const width = row.getBoundingClientRect().width;
        pack(width);
        // Windows classic scrollbars take space away from the last label.
        const scrollbar = row.offsetWidth - row.clientWidth;
        if (scrollbar > 0) pack(width - scrollbar);
      }
      const first = buttons[0];
      const hidden = buttons.map((button) => !expanded && button.offsetTop > 0);
      buttons.forEach((button, index) => {
        button.style.visibility = hidden[index] ? "hidden" : "";
      });
      // Compensate for the extra height in the vertically centered welcome page.
      const extra = expanded ? row.clientHeight - first.offsetHeight : 0;
      layout?.style.setProperty("--scene-extra", Math.max(0, extra) + "px");
    }
    if (!expanded) row.scrollTop = 0;
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    observer.observe(row);
    return () => {
      observer.disconnect();
      layout?.style.removeProperty("--scene-extra");
    };
  }, [expanded, scenarios, selectedId, overflow]);

  return (
    <div
      className="welcome-scene-strip"
      data-overflow={overflow}
      aria-label="推荐场景"
      ref={strip}
    >
      <span className="welcome-scene-title">推荐场景</span>
      <div
        id={listId}
        ref={list}
        className={`welcome-scene-list${expanded ? " is-expanded" : ""}`}
      >
        {scenarios.map((scenario) => (
          <button
            key={scenario.id}
            aria-pressed={selectedId === scenario.id}
            className={`welcome-scene-button${
              selectedId === scenario.id ? " is-active" : ""
            }`}
            disabled={disabled}
            onClick={() => {
              setExpanded(false);
              onSelect(scenario);
            }}
            type="button"
            title={scenario.name}
          >
            {scenario.name}
          </button>
        ))}
      </div>
      {overflow && (
        <button
          type="button"
          className="welcome-scene-toggle"
          aria-controls={listId}
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "收起" : "更多"}
          <DownOutlined aria-hidden />
        </button>
      )}
    </div>
  );
}
