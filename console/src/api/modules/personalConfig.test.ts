import { beforeEach, describe, expect, it, vi } from "vitest";

const { request } = vi.hoisted(() => ({ request: vi.fn() }));

vi.mock("../request", () => ({ request }));

import { personalConfigApi } from "./personalConfig";

describe("personalConfigApi", () => {
  beforeEach(() => request.mockReset());

  it("reads the current personal preference", async () => {
    const response = {
      answer_closure_assessment: {
        preference: "inherit",
        source_default: true,
        effective: true,
      },
    };
    request.mockResolvedValue(response);

    await expect(personalConfigApi.get()).resolves.toEqual(response);
    expect(request).toHaveBeenCalledWith("/agent/personal-config");
  });

  it.each(["inherit", "on", "off"] as const)(
    "saves the %s preference through the personal endpoint",
    async (preference) => {
      request.mockResolvedValue({});

      await personalConfigApi.update(preference);

      expect(request).toHaveBeenCalledWith("/agent/personal-config", {
        method: "PUT",
        body: JSON.stringify({ answer_closure_assessment: preference }),
      });
    },
  );
});
