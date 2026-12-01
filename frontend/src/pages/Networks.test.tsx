import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { PendingChanges } from "../components/PendingChanges";
import { RADIOS, UPLINKS, mockApi, network, renderWithProviders } from "../test/utils";
import { NetworksPage } from "./Networks";

const NO_CHANGES = { changes: [], issues: [], can_apply: true, has_applied_revision: true };

function routes(extra: Record<string, unknown> = {}) {
  return {
    "GET /networks": [network(), network({ id: "n2", ssid: "Lab", enabled: false, status: "inactive", client_count: 0 })],
    "GET /radios": RADIOS,
    "GET /uplinks": UPLINKS,
    "GET /config/changes": NO_CHANGES,
    "GET /config/state": { phase: "idle", last_result: "success", message: "", revision_id: 1, started_at: null,
      finished_at: null, issues: [], wifi: { state: "active", radios: {} } },
    ...extra,
  };
}

describe("WiFi networks page", () => {
  it("lists networks with status, connection label and client count", async () => {
    mockApi(routes());
    renderWithProviders(<NetworksPage />);
    const home = await screen.findByRole("article", { name: "Network Home" });
    expect(within(home).getByText("Broadcasting")).toBeInTheDocument();
    expect(within(home).getByText("IoT (vmbr1) (eth1)")).toBeInTheDocument();
    expect(within(home).getByText("2")).toBeInTheDocument();
    const lab = screen.getByRole("article", { name: "Network Lab" });
    expect(within(lab).getByText("Disabled")).toBeInTheDocument();
  });

  it("marks networks with unapplied changes", async () => {
    mockApi(routes({
      "GET /config/changes": { ...NO_CHANGES, changes: [{ kind: "network", id: "n1", label: "Home", change: "modified", fields: ["ssid"] }] },
    }));
    renderWithProviders(<NetworksPage />);
    const home = await screen.findByRole("article", { name: "Network Home" });
    expect(await within(home).findByText("Broadcasting · changes pending")).toBeInTheDocument();
  });

  it("only offers radios with AP support and hides WPA3 on radios without it", async () => {
    mockApi(routes());
    renderWithProviders(<NetworksPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New network" }));
    const radioSelect = screen.getByLabelText("Radio");
    const options = within(radioSelect).getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["Capable radio (2.4 GHz)", "Limited radio (2.4 GHz)"]);

    const security = screen.getByLabelText("Security");
    expect(within(security).getAllByRole("option")).toHaveLength(3);
    await user.selectOptions(radioSelect, "02:00:00:bb:00:00");
    expect(within(security).getAllByRole("option").map((o) => o.textContent)).toEqual(["WPA2-Personal"]);
  });

  it("validates input before sending and creates the network", async () => {
    const { calls } = mockApi(routes({ "POST /networks": (body: unknown) => ({ ...network(), ...(body as object), id: "new" }) }));
    renderWithProviders(<NetworksPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New network" }));
    await user.type(screen.getByLabelText("Network name (SSID)"), "Guests");
    await user.type(screen.getByLabelText("WiFi password"), "short");
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText("Password must be 8 to 63 characters long.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    await user.type(screen.getByLabelText("WiFi password"), "-and-long-enough");
    await user.selectOptions(screen.getByLabelText("Network connection (bridge)"), "eth0");
    expect(screen.getByText(/devices on this WiFi network can reach the admin interface/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Create" }));
    const post = calls.find((c) => c.method === "POST" && c.path === "/networks");
    expect(post?.body).toEqual({ ssid: "Guests", passphrase: "short-and-long-enough", security: "wpa2",
      radio_id: "02:00:00:aa:00:00", uplink_id: "eth0", enabled: true, hidden: false });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("warns when the radio has no free SSID slot", async () => {
    mockApi(routes({ "GET /radios": [RADIOS[0], { ...RADIOS[1]!, enabled_network_count: 1 }] }));
    renderWithProviders(<NetworksPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New network" }));
    await user.selectOptions(screen.getByLabelText("Radio"), "02:00:00:bb:00:00");
    expect(screen.getByText(/already uses all 1 SSID slot/)).toBeInTheDocument();
  });

  it("shows server-side field errors", async () => {
    mockApi(routes({
      "POST /networks": { status: 422, body: { detail: { code: "invalid_input", message: "x",
        fields: [{ path: "ssid", message: "Rejected by server." }] } } },
    }));
    renderWithProviders(<NetworksPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New network" }));
    await user.type(screen.getByLabelText("Network name (SSID)"), "Ok");
    await user.type(screen.getByLabelText("WiFi password"), "long-enough-pass");
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText("Rejected by server.")).toBeInTheDocument();
  });

  it("deletes a network after confirmation", async () => {
    const { calls } = mockApi(routes({ "DELETE /networks/n2": undefined }));
    renderWithProviders(<NetworksPage />);
    const user = userEvent.setup();
    const lab = await screen.findByRole("article", { name: "Network Lab" });
    await user.click(within(lab).getByRole("button", { name: "Delete" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/networks/n2")).toBe(true);
  });
});

describe("pending changes bar", () => {
  it("shows unapplied changes and blocks applying invalid configurations", async () => {
    mockApi(routes({
      "GET /config/changes": {
        changes: [{ kind: "network", id: "n1", label: "Home", change: "added", fields: [] }],
        issues: [{ severity: "error", code: "too_many_ssids", path: "radios/x", message: "Radio supports at most 1 SSID(s)." }],
        can_apply: false, has_applied_revision: false,
      },
    }));
    renderWithProviders(<PendingChanges />);
    expect(await screen.findByText("Configuration saved, not applied")).toBeInTheDocument();
    expect(screen.getByText(/1 unapplied change/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Apply" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Discard" })).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Review" }));
    expect(screen.getByText('Network "Home" added')).toBeInTheDocument();
    expect(screen.getByText("Radio supports at most 1 SSID(s).")).toBeInTheDocument();
  });

  it("applies and reports a rollback", async () => {
    let applied = false;
    mockApi(routes({
      "GET /config/changes": () => applied ? NO_CHANGES : {
        changes: [{ kind: "network", id: "n1", label: "Home", change: "modified", fields: ["ssid"] }],
        issues: [], can_apply: true, has_applied_revision: true },
      "POST /config/apply": () => { applied = true; return { phase: "validating" }; },
      "GET /config/state": () => ({ phase: "idle", last_result: applied ? "rolled_back" : "success",
        message: applied ? "Applying failed. The previous configuration was restored." : "",
        revision_id: 2, started_at: null, finished_at: null, issues: [], wifi: { state: "active", radios: {} } }),
    }));
    renderWithProviders(<PendingChanges />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Apply" }));
    expect(await screen.findByText("Rollback performed")).toBeInTheDocument();
    expect(screen.getByText(/previous configuration was restored/)).toBeInTheDocument();
  });
});
