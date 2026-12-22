import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../../../i18n";
import ChannelsPage from ".";

const api = vi.hoisted(() => ({
  listChannels: vi.fn(),
  listChannelTypes: vi.fn(),
  updateChannelConfig: vi.fn(),
}));
vi.mock("../../../api", () => ({ default: api, api }));
vi.mock("../../../hooks/useAppMessage", () => ({
  useAppMessage: () => ({
    message: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  }),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function openChannel(
  key: string,
  label: string,
  config: Record<string, unknown>,
) {
  api.listChannels.mockResolvedValue({ [key]: { enabled: true, ...config } });
  api.listChannelTypes.mockResolvedValue([key]);
  api.updateChannelConfig.mockResolvedValue({});
  render(<ChannelsPage />);
  fireEvent.click(await screen.findByText(label));
}

describe("channel secret editing", () => {
  it("shows the open ID and keeps an untouched required secret on save", async () => {
    await openChannel("zhaohu", "Zhaohu", {
      isBuiltin: true,
      robot_open_id: "robot-original",
      client_id: "client-original",
      client_secret: "******",
    });
    const secret = await screen.findByLabelText("Client Secret");
    expect(secret).toHaveValue("");
    expect(secret).toHaveAttribute("placeholder", "已配置");
    expect(screen.getByLabelText("Robot Open ID")).toHaveValue(
      "robot-original",
    );
    fireEvent.click(screen.getByRole("button", { name: /保.*存/ }));
    await waitFor(() =>
      expect(api.updateChannelConfig).toHaveBeenCalledWith(
        "zhaohu",
        expect.objectContaining({
          client_secret: "******",
          robot_open_id: "robot-original",
        }),
      ),
    );
  });

  it("replaces and clears nested custom secrets while preserving structure", async () => {
    await openChannel("custom", "Custom", {
      credentials: { accessToken: "******", expires_at: "tomorrow" },
      tokens: [{ bot_token: "******" }],
    });
    const secret = await screen.findByLabelText("credentials.accessToken");
    expect(secret).toHaveAttribute("type", "password");
    expect(secret).toHaveValue("");
    fireEvent.change(secret, { target: { value: "new-secret" } });
    fireEvent.click(screen.getByRole("button", { name: /清.*除/ }));
    fireEvent.click(screen.getByRole("button", { name: /保.*存/ }));
    await waitFor(() =>
      expect(api.updateChannelConfig).toHaveBeenCalledWith(
        "custom",
        expect.objectContaining({
          credentials: { accessToken: "new-secret", expires_at: "tomorrow" },
          tokens: [{ bot_token: "" }],
        }),
      ),
    );
  });
});
