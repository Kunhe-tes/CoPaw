import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ARCHIVE_MAINTENANCE_RUN_TIME_OPTIONS,
  CRON_NOTIFICATION_DEFAULTS,
  CRON_TASK_SESSION_CLEANUP_RUN_TIME_OPTIONS,
  CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES,
  clearModelCallPolicyConfig,
  enableModelCallPolicyConfig,
  normalizeSystemPromptInjections,
  readArchiveMaintenanceConfig,
  readCronNotificationConfig,
  readCronTaskSessionCleanupConfig,
  readCronUnreadAutoPauseConfig,
  readLlmRateLimiterConfigState,
  readQueryRetryConfigState,
  readRegisteredSwitchValue,
  readSystemPromptInjections,
  validateSourceSystemConfig,
  writeArchiveMaintenanceValue,
  writeCronNotificationValue,
  writeCronTaskSessionCleanupValue,
  writeCronUnreadAutoPauseValue,
  writeLlmRateLimiterValue,
  writeQueryRetryValue,
  writeRegisteredSwitchValue,
  writeSystemPromptInjections,
  writeToolResultCompactValue,
} from "./registry";

describe("SystemConfigPage registry compatibility", () => {
  it("registers expert main independently from expert discovery", () => {
    const definition = CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES.find(
      (item) => item.key === "feature_switches.expert_as_main_enabled",
    );
    expect(definition).toEqual({
      key: "feature_switches.expert_as_main_enabled",
      path: ["feature_switches", "expert_as_main_enabled"],
      defaultValue: false,
      title: "所选专家作为主 Agent",
      description:
        "开启后，普通聊天中选择的专家会持续接管当前会话并直接回复；关闭后仍按单条消息作为子代理执行。",
    });
    expect(readRegisteredSwitchValue({}, definition!)).toBe(false);
    const source = {
      feature_switches: { subagent_expert_discovery_enabled: true },
    };
    const enabled = writeRegisteredSwitchValue(source, definition!, true);
    expect(enabled.feature_switches).toEqual({
      expert_as_main_enabled: true,
      subagent_expert_discovery_enabled: true,
    });
    expect(writeRegisteredSwitchValue(enabled, definition!, false)).toEqual({
      feature_switches: {
        expert_as_main_enabled: false,
        subagent_expert_discovery_enabled: true,
      },
    });
    expect(source.feature_switches).toEqual({
      subagent_expert_discovery_enabled: true,
    });
  });

  it("registers default-off autonomous expert discovery", () => {
    const definition = CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES.find(
      (item) =>
        item.key === "feature_switches.subagent_expert_discovery_enabled",
    );
    expect(definition).toMatchObject({
      path: ["feature_switches", "subagent_expert_discovery_enabled"],
      defaultValue: false,
      title: "允许自主选择我的专家",
    });
    expect(writeRegisteredSwitchValue({}, definition!, true)).toEqual({
      feature_switches: { subagent_expert_discovery_enabled: true },
    });
  });

  const originalStructuredClone = globalThis.structuredClone;

  afterEach(() => {
    vi.unstubAllGlobals();
    if (originalStructuredClone) {
      globalThis.structuredClone = originalStructuredClone;
    } else {
      delete (globalThis as typeof globalThis & { structuredClone?: unknown })
        .structuredClone;
    }
  });

  it("writes switch values without requiring native structuredClone", () => {
    vi.stubGlobal("structuredClone", undefined);
    const source = {
      provider_policy: { default_model: "qwen-max" },
    };

    const next = writeRegisteredSwitchValue(
      source,
      CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES[0],
      false,
    );

    expect(next).toEqual({
      provider_policy: { default_model: "qwen-max" },
      feature_switches: { chat_task_progress_enabled: false },
    });
    expect(source).toEqual({
      provider_policy: { default_model: "qwen-max" },
    });
  });

  it("writes zhaohu Tool Guard approval notification switch values", () => {
    const definition = CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES.find(
      (item) => item.key === "approval_notifications.zhaohu_tool_guard_enabled",
    );
    if (!definition) {
      throw new Error(
        "zhaohu Tool Guard notification switch is not registered",
      );
    }

    expect(definition.defaultValue).toBe(false);

    const next = writeRegisteredSwitchValue({}, definition, true);

    expect(next).toEqual({
      approval_notifications: {
        zhaohu_tool_guard_enabled: true,
      },
    });
  });

  it("registers the normal-mode plan interaction tools switch", () => {
    expect(CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES).toContainEqual({
      key: "feature_switches.normal_mode_plan_interaction_tools_enabled",
      path: ["feature_switches", "normal_mode_plan_interaction_tools_enabled"],
      defaultValue: false,
      title: "计划交互工具开放",
      description: "开启后，普通模式可使用计划澄清与计划提案提交工具。",
    });
  });

  it("registers answer closure assessment as a source system switch", () => {
    const definition = CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES.find(
      (item) =>
        item.key === "feature_switches.answer_closure_assessment_enabled",
    );

    expect(definition).toMatchObject({
      path: ["feature_switches", "answer_closure_assessment_enabled"],
      defaultValue: false,
      title: "回答闭环判定",
    });
    expect(readRegisteredSwitchValue({}, definition!)).toBe(false);
    expect(
      writeRegisteredSwitchValue(
        { feature_switches: { chat_task_progress_enabled: true } },
        definition!,
        true,
      ),
    ).toEqual({
      feature_switches: {
        chat_task_progress_enabled: true,
        answer_closure_assessment_enabled: true,
      },
    });
  });

  it("preserves nested tool config keys without native structuredClone", () => {
    vi.stubGlobal("structuredClone", undefined);
    const source = {
      tool_result_compact: {
        recent_max_bytes: 12000,
        unknown_retained: "yes",
      },
    };

    const next = writeToolResultCompactValue(source, "recent_max_bytes", 16000);

    expect(next).toEqual({
      tool_result_compact: {
        recent_max_bytes: 16000,
        unknown_retained: "yes",
      },
    });
    expect(source.tool_result_compact.recent_max_bytes).toBe(12000);
  });

  it("reads default cron unread auto pause settings", () => {
    expect(readCronUnreadAutoPauseConfig({})).toEqual({
      enabled: true,
      threshold: 10,
    });
  });

  it("reads default cron notification settings", () => {
    expect(readCronNotificationConfig({})).toEqual(CRON_NOTIFICATION_DEFAULTS);
  });

  it("writes cron notification settings without mutating source", () => {
    vi.stubGlobal("structuredClone", undefined);
    const source = {
      provider_policy: { default_model: "qwen-max" },
      cron_notifications: {
        unknown_retained: "yes",
      },
    };

    const next = writeCronNotificationValue(
      source,
      "skip_weekend_zhaohu_enabled",
      true,
    );

    expect(next).toEqual({
      provider_policy: { default_model: "qwen-max" },
      cron_notifications: {
        skip_weekend_zhaohu_enabled: true,
        unknown_retained: "yes",
      },
    });
    expect(source.cron_notifications).toEqual({
      unknown_retained: "yes",
    });
  });

  it("reads default cron task session cleanup settings", () => {
    expect(readCronTaskSessionCleanupConfig({})).toEqual({
      enabled: false,
      retention_days: 30,
      run_time: "01:00",
      cron: "0 1 * * *",
    });
  });

  it("offers selectable cron task session cleanup run times", () => {
    expect(CRON_TASK_SESSION_CLEANUP_RUN_TIME_OPTIONS).toContain("01:00");
    expect(CRON_TASK_SESSION_CLEANUP_RUN_TIME_OPTIONS).toContain("02:30");
    expect(CRON_TASK_SESSION_CLEANUP_RUN_TIME_OPTIONS).toHaveLength(48);
  });

  it("reads default archive maintenance settings", () => {
    expect(readArchiveMaintenanceConfig({})).toEqual({
      enabled: true,
      run_time: "03:00",
      cron: "0 3 * * *",
    });
  });

  it("offers selectable archive maintenance run times", () => {
    expect(ARCHIVE_MAINTENANCE_RUN_TIME_OPTIONS).toContain("03:00");
    expect(ARCHIVE_MAINTENANCE_RUN_TIME_OPTIONS).toContain("03:30");
    expect(ARCHIVE_MAINTENANCE_RUN_TIME_OPTIONS).toHaveLength(48);
  });

  it("writes cron task session cleanup settings without mutating source", () => {
    vi.stubGlobal("structuredClone", undefined);
    const source = {
      provider_policy: { default_model: "qwen-max" },
      cron_task_session_cleanup: {
        enabled: true,
        unknown_retained: "yes",
      },
    };

    const next = writeCronTaskSessionCleanupValue(source, "run_time", "02:30");

    expect(next).toEqual({
      provider_policy: { default_model: "qwen-max" },
      cron_task_session_cleanup: {
        enabled: true,
        unknown_retained: "yes",
        cron: "30 2 * * *",
      },
    });
    expect(source.cron_task_session_cleanup).toEqual({
      enabled: true,
      unknown_retained: "yes",
    });
  });

  it("writes archive maintenance settings without mutating source", () => {
    vi.stubGlobal("structuredClone", undefined);
    const source = {
      provider_policy: { default_model: "qwen-max" },
      archive_maintenance: {
        enabled: true,
        unknown_retained: "yes",
      },
    };

    const next = writeArchiveMaintenanceValue(source, "run_time", "03:30");

    expect(next).toEqual({
      provider_policy: { default_model: "qwen-max" },
      archive_maintenance: {
        enabled: true,
        unknown_retained: "yes",
        cron: "30 3 * * *",
      },
    });
    expect(source.archive_maintenance).toEqual({
      enabled: true,
      unknown_retained: "yes",
    });
  });

  it("rejects invalid cron task session cleanup values", () => {
    expect(
      validateSourceSystemConfig({
        cron_task_session_cleanup: {
          enabled: true,
          retention_days: 0,
          cron: "0 1 * * *",
        },
      }),
    ).toContain("1");
    expect(
      validateSourceSystemConfig({
        cron_task_session_cleanup: {
          enabled: true,
          retention_days: 30,
          cron: "*/5 * * * *",
        },
      }),
    ).toContain("cron");
  });

  it("rejects invalid archive maintenance cron values", () => {
    expect(
      validateSourceSystemConfig({
        archive_maintenance: {
          enabled: true,
          cron: "*/5 * * * *",
        },
      }),
    ).toContain("cron");
  });

  it("writes cron unread auto pause settings without mutating source", () => {
    vi.stubGlobal("structuredClone", undefined);
    const source = {
      provider_policy: { default_model: "qwen-max" },
      cron_unread_auto_pause: {
        enabled: true,
      },
    };

    const next = writeCronUnreadAutoPauseValue(source, "threshold", 12);

    expect(next).toEqual({
      provider_policy: { default_model: "qwen-max" },
      cron_unread_auto_pause: {
        enabled: true,
        threshold: 12,
      },
    });
    expect(source.cron_unread_auto_pause).toEqual({
      enabled: true,
    });
  });

  it("keeps query retry inherited until explicitly enabled", () => {
    expect(readQueryRetryConfigState({})).toEqual({
      explicit: false,
      config: {
        enabled: false,
        max_retries: 3,
        backoff_base: 2,
        backoff_cap: 30,
      },
    });

    const next = enableModelCallPolicyConfig({}, "query_retry");

    expect(next).toEqual({
      query_retry: {
        enabled: false,
        max_retries: 3,
        backoff_base: 2,
        backoff_cap: 30,
      },
    });
  });

  it("reads model call policy defaults from effective config", () => {
    expect(
      readQueryRetryConfigState(
        {},
        {
          query_retry: {
            enabled: true,
            max_retries: 5,
            backoff_base: 1.5,
            backoff_cap: 60,
          },
        },
      ),
    ).toEqual({
      explicit: false,
      config: {
        enabled: true,
        max_retries: 5,
        backoff_base: 1.5,
        backoff_cap: 60,
      },
    });

    expect(
      enableModelCallPolicyConfig({}, "llm_rate_limiter", {
        llm_rate_limiter: {
          llm_max_concurrent: 8,
          llm_chat_max_concurrent: 4,
          llm_cron_max_concurrent: 6,
          llm_max_qpm: 200,
          llm_rate_limit_pause: 7,
          llm_rate_limit_jitter: 2,
          llm_acquire_timeout: 600,
          llm_chat_acquire_timeout: 120,
          llm_cron_acquire_timeout: null,
        },
      }),
    ).toEqual({
      llm_rate_limiter: {
        llm_max_concurrent: 8,
        llm_chat_max_concurrent: 4,
        llm_cron_max_concurrent: 6,
        llm_max_qpm: 200,
        llm_rate_limit_pause: 7,
        llm_rate_limit_jitter: 2,
        llm_acquire_timeout: 600,
        llm_chat_acquire_timeout: 120,
        llm_cron_acquire_timeout: null,
      },
    });
  });

  it("writes and clears query retry overrides without mutating source", () => {
    vi.stubGlobal("structuredClone", undefined);
    const source = {
      provider_policy: { default_model: "qwen-max" },
      query_retry: {
        enabled: true,
        unknown_retained: "yes",
      },
    };

    const next = writeQueryRetryValue(source, "max_retries", 2);
    const cleared = clearModelCallPolicyConfig(next, "query_retry");

    expect(next).toEqual({
      provider_policy: { default_model: "qwen-max" },
      query_retry: {
        enabled: true,
        max_retries: 2,
        unknown_retained: "yes",
      },
    });
    expect(cleared).toEqual({
      provider_policy: { default_model: "qwen-max" },
    });
    expect(source.query_retry).toEqual({
      enabled: true,
      unknown_retained: "yes",
    });
  });

  it("keeps llm rate limiter inherited until explicitly enabled", () => {
    expect(readLlmRateLimiterConfigState({})).toEqual({
      explicit: false,
      config: {
        llm_max_concurrent: 5,
        llm_chat_max_concurrent: 2,
        llm_cron_max_concurrent: 3,
        llm_max_qpm: 100,
        llm_rate_limit_pause: 5,
        llm_rate_limit_jitter: 1,
        llm_acquire_timeout: 300,
        llm_chat_acquire_timeout: null,
        llm_cron_acquire_timeout: null,
      },
    });
  });

  it("writes and clears llm rate limiter overrides without mutating source", () => {
    vi.stubGlobal("structuredClone", undefined);
    const source = {
      provider_policy: { default_model: "qwen-max" },
      llm_rate_limiter: {
        llm_chat_max_concurrent: 1,
        unknown_retained: "yes",
      },
    };

    const next = writeLlmRateLimiterValue(source, "llm_max_qpm", 12);
    const cleared = clearModelCallPolicyConfig(next, "llm_rate_limiter");

    expect(next).toEqual({
      provider_policy: { default_model: "qwen-max" },
      llm_rate_limiter: {
        llm_chat_max_concurrent: 1,
        llm_max_qpm: 12,
        unknown_retained: "yes",
      },
    });
    expect(cleared).toEqual({
      provider_policy: { default_model: "qwen-max" },
    });
    expect(source.llm_rate_limiter).toEqual({
      llm_chat_max_concurrent: 1,
      unknown_retained: "yes",
    });
  });

  it("rejects invalid cron unread auto pause threshold", () => {
    expect(
      validateSourceSystemConfig({
        cron_unread_auto_pause: {
          enabled: true,
          threshold: 0,
        },
      }),
    ).toContain("1");
  });

  it("normalizes system prompt injections", () => {
    expect(
      normalizeSystemPromptInjections([" keep ", "", "keep", "next\nline"]),
    ).toEqual(["keep", "next\nline"]);
  });

  it("reads default system prompt injections", () => {
    expect(readSystemPromptInjections({})).toEqual([]);
  });

  it("writes system prompt injections without mutating source", () => {
    vi.stubGlobal("structuredClone", undefined);
    const source = {
      provider_policy: { default_model: "qwen-max" },
      system_prompt_injections: ["old"],
    };

    const next = writeSystemPromptInjections(source, [
      " keep ",
      "",
      "keep",
      "next",
    ]);

    expect(next).toEqual({
      provider_policy: { default_model: "qwen-max" },
      system_prompt_injections: ["keep", "next"],
    });
    expect(source.system_prompt_injections).toEqual(["old"]);
  });

  it("clears system prompt injections when no prompts remain", () => {
    const next = writeSystemPromptInjections(
      {
        provider_policy: { default_model: "qwen-max" },
        system_prompt_injections: ["old"],
      },
      [" ", ""],
    );

    expect(next).toEqual({
      provider_policy: { default_model: "qwen-max" },
    });
  });
});
