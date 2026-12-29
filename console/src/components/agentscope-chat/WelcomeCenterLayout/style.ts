import { createGlobalStyle } from "antd-style";
import { DESIGN_TOKENS } from "@/config/designTokens";

const presetButtonHeight = 28;
const presetButtonRadius = 16;
// Four rows with three 8px gaps.
const expandedSceneHeight = 4 * presetButtonHeight + 3 * 8;

export default createGlobalStyle`
.welcome-center-layout {
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: flex-start;
  height: 100%;
  width: 100%;
  min-width: 0;
  min-height: 0;
  padding: 40px 20px;
  overflow: auto;

  /* Chromium 108 centers overflowing flex content above the scroll origin.
     Share only spare height so the greeting stays reachable. */
  &::before,
  &::after {
    content: "";
    flex: 1 0 0px;
  }

  > * { flex-shrink: 0; }
  gap: 0;
  background: url('/chat-bg.png') center/cover no-repeat;
  // background: linear-gradient(180deg, #E8EEFF 0%, #F1F2F7 40%, #F5F5FA 100%);
}

.welcome-greeting {
  font-size: 22px;
  font-weight: 600;
  color: ${DESIGN_TOKENS.colorTextDark};
  line-height: 33px;
  margin-bottom: 40px;
  text-align: center;
}

.welcome-input-card {
  position: relative;
  box-sizing: border-box;
  width: ${DESIGN_TOKENS.inputCardWidth + 40}px;
  max-width: 100%;
  min-width: 0;
  background-color: ${DESIGN_TOKENS.colorBgCard};
  border-radius: ${DESIGN_TOKENS.radiusCard}px;
  padding: 16px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-bottom: 28px;
  box-shadow: 0px 0px 8px 0px rgba(0, 0, 0, 0.08);
}

.welcome-input-placeholder {
  font-size: 14px;
  line-height: 22px;
  color: ${DESIGN_TOKENS.colorTextMuted};
  resize: none;
  border: none;
  outline: none;
  background: transparent;
  width: 100%;
  min-height: 24px;
  max-height: 200px;
  font-family: inherit;
  padding: 4px 0;
  overflow: auto;
}

.welcome-skill-editor {
  min-height: 24px;
  white-space: pre-wrap;

  &:empty::before {
    color: ${DESIGN_TOKENS.colorTextMuted};
    content: attr(data-placeholder);
    pointer-events: none;
  }
}

.welcome-input-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-left: -6px;
}

.welcome-input-actions-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.welcome-input-send-btn {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background-color: ${DESIGN_TOKENS.colorPrimary};
  border: none;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: opacity 0.15s ease;

  &:hover {
    opacity: 0.85;
  }

  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

.welcome-tabs-area {
  width: ${DESIGN_TOKENS.inputCardWidth}px;
  max-width: 100%;
  margin-bottom: 28px;
}

.welcome-cases-area {
  width: 935px;
  max-width: 100%;
  /* Exclude expanded rows from centering while keeping cases below the editor. */
  margin: 0 auto calc(-1 * var(--scene-extra, 0px));
}

.scenario-preset-selector {
  container-type: inline-size;
  --segment-track-bg: #EDF1F7;
  --segment-track-border: #E2E7F0;
  --segment-text: #4F5D73;
  --segment-hover-bg: #F7F9FD;
  --segment-active-bg: #FFFFFF;
  --segment-active-text: #2957DC;
  --segment-active-border: #D5E0FF;
  --chip-bg: #FFFFFF;
  --chip-text: #39485E;
  --chip-border: #DCE2ED;
  --chip-hover-bg: #F1F6FF;
  --chip-hover-text: #2957DC;
  --chip-hover-border: #BBCEFF;
  --chip-active-bg: #EEF3FF;
  --chip-active-text: #2854DB;
  --chip-active-border: ${DESIGN_TOKENS.colorPrimary};
  --chip-active-hover-bg: #DFE9FF;
  --chip-pressed-bg: #DBE6FF;
  box-sizing: border-box;
  width: ${DESIGN_TOKENS.inputCardWidth + 40}px;
  max-width: 100%;
  min-width: 0;
  margin-bottom: 0;
}

.scenario-preset-selector-shell {
  box-sizing: border-box;
  width: ${DESIGN_TOKENS.inputCardWidth + 40}px;
  max-width: 100%;
  min-width: 0;
}

.scenario-preset-domain-selector,
.scenario-preset-capability-row,
.welcome-scene-list {
  display: flex;
  gap: 8px;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: thin;
}

.scenario-preset-domain-selector {
  justify-content: center;
  padding: 2px 0 12px;
}

.scenario-preset-domain-track {
  align-items: center;
  background: var(--segment-track-bg);
  border: 1px solid var(--segment-track-border);
  border-radius: 999px;
  border-bottom-left-radius: 999px;
  border-bottom-right-radius: 999px;
  border-top-left-radius: 999px;
  border-top-right-radius: 999px;
  display: inline-flex;
  gap: 2px;
  max-width: 100%;
  overflow-x: auto;
  padding: 3px;
  scrollbar-width: thin;
}

.scenario-preset-domain-card {
  align-items: center;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 999px;
  border-bottom-left-radius: 999px;
  border-bottom-right-radius: 999px;
  border-top-left-radius: 999px;
  border-top-right-radius: 999px;
  color: var(--segment-text);
  cursor: pointer;
  display: inline-flex;
  flex: 0 0 auto;
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  gap: 6px;
  justify-content: center;
  height: 32px;
  min-height: 32px;
  padding: 0 12px;
  transition: background-color 160ms ease, border-color 160ms ease, color 160ms ease;

  &:hover:not(:disabled) {
    background: var(--segment-hover-bg);
    color: var(--segment-active-text);
  }

  &:focus-visible {
    outline: 2px solid ${DESIGN_TOKENS.colorPrimary};
    outline-offset: 2px;
  }

  &.is-active {
    background: var(--segment-active-bg);
    border-color: var(--segment-active-border);
    color: var(--segment-active-text);
  }

  &.is-active:hover:not(:disabled) {
    background: var(--segment-active-bg);
    border-color: #C7D6FF;
    color: var(--segment-active-text);
  }

  &:active:not(:disabled):not(.is-active) {
    background: var(--chip-pressed-bg);
    color: var(--segment-active-text);
  }

  &:disabled {
    cursor: not-allowed;
    opacity: .55;
  }
}

.scenario-preset-capability-row {
  --chip-bg: #F8F9FC;
  --chip-text: #323E53;
  --chip-border: #DCE1EB;
  --chip-hover-bg: #EDF2FF;
  --chip-hover-border: #BCCDFD;
  --chip-active-bg: ${DESIGN_TOKENS.colorPrimary};
  --chip-active-text: #FFFFFF;
  --chip-active-border: var(--chip-active-bg);
  --chip-active-hover-bg: #2854DB;
  --chip-pressed-bg: var(--chip-active-hover-bg);
  justify-content: flex-start;
  gap: 10px;
  padding: 5px 0 12px;
}

.scenario-preset-capability-tab,
.welcome-scene-button {
  background: var(--chip-bg);
  border: 1px solid var(--chip-border);
  border-top-left-radius: ${presetButtonRadius}px;
  border-top-right-radius: ${presetButtonRadius}px;
  border-bottom-left-radius: ${presetButtonRadius}px;
  border-bottom-right-radius: ${presetButtonRadius}px;
  color: var(--chip-text);
  cursor: pointer;
  flex: 0 0 auto;
  font-family: inherit;
  font-size: 13px;
  font-weight: 400;
  height: ${presetButtonHeight}px;
  line-height: 18px;
  padding: 0 12px;
  transition: background-color 160ms ease, border-color 160ms ease, color 160ms ease;

  &:hover:not(:disabled) {
    background: var(--chip-hover-bg);
    border-color: var(--chip-hover-border);
    color: var(--chip-hover-text);
  }

  &:focus-visible {
    outline: 2px solid ${DESIGN_TOKENS.colorPrimary};
    outline-offset: 2px;
  }

  &.is-active {
    background: var(--chip-active-bg);
    border-color: var(--chip-active-border);
    color: var(--chip-active-text);
    font-weight: 500;
  }

  &.is-active:hover:not(:disabled) {
    background: var(--chip-active-hover-bg);
    border-color: var(--chip-active-border);
    color: var(--chip-active-text);
  }

  &:active:not(:disabled) {
    background: var(--chip-pressed-bg);
    border-color: var(--chip-hover-border);
    color: var(--chip-active-text);
  }

  &:disabled {
    cursor: not-allowed;
    opacity: .55;
  }
}

.scenario-preset-capability-tab {
  box-sizing: border-box;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;

  &:focus-visible {
    outline-offset: -4px;
  }

  &.is-active:focus-visible {
    outline-color: #FFFFFF;
  }
}

.welcome-scene-strip {
  box-sizing: border-box;
  align-items: start;
  background: #F9FAFF;
  border-bottom: 1px solid #E5E7EB;
  border-top-left-radius: 12px;
  border-top-right-radius: 12px;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  grid-auto-flow: column;
  row-gap: 8px;
  column-gap: 10px;
  margin: -16px -20px 0;
  min-height: 44px;
  overflow: hidden;
  padding: 8px 16px;
}

.welcome-scene-title {
  color: #626F82;
  line-height: ${presetButtonHeight}px;
  font-size: 13px;
  font-weight: 500;
}

.welcome-scene-list {
  position: relative;
  flex-wrap: wrap;
  max-height: ${presetButtonHeight}px;
  overflow: hidden;

  &.is-expanded {
    max-height: ${expandedSceneHeight}px;
    overflow-y: auto;
  }
}

.welcome-scene-list .welcome-scene-button {
  box-sizing: border-box;
  max-width: 100%;
  white-space: nowrap;
  text-overflow: ellipsis;
  overflow: hidden;

  &:focus-visible { outline-offset: -2px; }
}

.welcome-scene-strip[data-overflow="true"]:not(.is-measuring) .welcome-scene-list:not(.is-expanded) .is-active {
  order: -1;
}

.welcome-scene-toggle {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  margin-left: 11px;
  padding: 0 8px;
  border: 0;
  border-radius: 7px;
  background: #E9EFFD;
  color: var(--chip-active-text);
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  line-height: ${presetButtonHeight}px;
  white-space: nowrap;

  &::before {
    content: "";
    position: absolute;
    left: -11px;
    top: 6px;
    width: 1px;
    height: 16px;
    background: #D5DDEA;
    pointer-events: none;
  }

  &:hover { background: #DAE6FF; }
  &:focus-visible { outline: 2px solid currentColor; outline-offset: 2px; }

  .anticon { font-size: 10px; }
  .anticon path { stroke: currentColor; stroke-width: 38; }
  &[aria-expanded="true"] .anticon { transform: rotate(180deg); }
}

.welcome-scene-strip.is-measuring .welcome-scene-list {
  max-height: ${presetButtonHeight}px;
  overflow: hidden;
}

.welcome-scene-strip.is-measuring .welcome-scene-toggle {
  position: absolute;
}

@media (prefers-reduced-motion: no-preference) {
  .welcome-scene-strip { animation: welcome-scene-reveal 160ms ease; }
  .welcome-scene-toggle .anticon { transition: transform 200ms ease; }
  .welcome-scene-list.is-expanded { animation: welcome-scene-reveal 200ms ease; }
}

@keyframes welcome-scene-reveal {
  from { opacity: .65; }
  to { opacity: 1; }
}

@container (max-width: 480px) {
  .welcome-scene-toggle { margin-left: 0; }
  .welcome-scene-toggle::before { display: none; }
  .welcome-scene-strip { grid-template-columns: 1fr auto; grid-auto-flow: row; }
  .welcome-scene-list { grid-column: 1 / -1; grid-row: 2; }
}

.welcome-scenario-marker {
  color: ${DESIGN_TOKENS.colorPrimary};
  font-size: 14px;
  font-weight: 500;
}
`;
