import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { App } from "./App";
import type { SessionInfo, Status } from "./api/types";
import { mockApi, renderWithProviders } from "./test/utils";

const NOT_LOGGED_IN = { status: 401, body: { detail: { code: "not_authenticated", message: "Please log in." } } };

function session(over: Partial<SessionInfo> = {}): SessionInfo {
  return { username: "admin", csrf_token: "csrf", must_change_password: false, expires_at: "2026-12-01T12:00:00",
    idle_timeout_minutes: 30, mode: "mock", ...over };
}

const STATUS: Status = {
  mode: "mock", simulated: true, version: "0.1.0", wifi: { state: "active", radios: {} },
  apply: { phase: "idle", last_result: "success", message: "Configuration applied.", revision_id: 1, started_at: null,
    finished_at: null, issues: [] },
  unapplied_changes: 0, networks: { total: 2, enabled: 2, active: 2 }, clients: 7,
  radios: [{ id: "r1", name: "Radio One", state: "active", channel: 6, message: "" }],
  uplinks: [{ id: "eth0", up: true, is_management: true }], system: { hostname: "ap", uptime_seconds: 3700 },
};

const DASHBOARD_ROUTES = {
  "GET /status": STATUS,
  "GET /system/info": { hostname: "ap", os_name: "Alpine", kernel: "6", hostapd_version: "2.11", uptime_seconds: 1,
    simulated: true, mode: "mock", app_version: "0.1.0", python_version: "3.12", wifi_hardware: [] },
  "GET /config/changes": { changes: [], issues: [], can_apply: true, has_applied_revision: true },
  "GET /config/state": { ...STATUS.apply, wifi: STATUS.wifi },
};

describe("App", () => {
  it("shows the login page with the simulation warning when not logged in", async () => {
    mockApi({ "GET /auth/session": NOT_LOGGED_IN, "GET /healthz": { ok: true, simulated: true } });
    renderWithProviders(<App />);
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(await screen.findByText(/SIMULATION MODE/)).toBeInTheDocument();
  });

  it("does not show the simulation warning in production mode", async () => {
    mockApi({ "GET /auth/session": NOT_LOGGED_IN, "GET /healthz": { ok: true, simulated: false } });
    renderWithProviders(<App />);
    await screen.findByRole("button", { name: "Sign in" });
    expect(screen.queryByText(/SIMULATION MODE/)).not.toBeInTheDocument();
  });

  it("logs in and shows the dashboard", async () => {
    const { calls } = mockApi({
      "GET /auth/session": NOT_LOGGED_IN,
      "GET /healthz": { ok: true, simulated: true },
      "POST /auth/login": (body: unknown) =>
        (body as { password: string }).password === "admin" ? session() :
          { status: 401, body: { detail: { code: "invalid_credentials", message: "Invalid username or password." } } },
      ...DASHBOARD_ROUTES,
    });
    renderWithProviders(<App />);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Username"), "admin");
    await user.type(screen.getByLabelText("Password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Invalid username or password.")).toBeInTheDocument();

    await user.clear(screen.getByLabelText("Password"));
    await user.type(screen.getByLabelText("Password"), "admin");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    expect(await screen.findByText("Radio One")).toBeInTheDocument();
    expect(screen.getAllByText(/SIMULATION MODE/)).toHaveLength(1);
    expect(calls.filter((c) => c.path === "/auth/login")).toHaveLength(2);
  });

  it("returns to the login page after a single click on log out", async () => {
    const { calls } = mockApi({
      "GET /auth/session": session(),
      "GET /healthz": { ok: true, simulated: false },
      "POST /auth/logout": { status: 204 },
      ...DASHBOARD_ROUTES,
    });
    renderWithProviders(<App />);
    const user = userEvent.setup();
    await screen.findByRole("heading", { name: "Dashboard" });
    await user.click(screen.getAllByRole("button", { name: /Log out/ })[0]!);
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Dashboard" })).not.toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/auth/logout")).toHaveLength(1);
  });

  it("shows a lockout message with the waiting time", async () => {
    mockApi({
      "GET /auth/session": NOT_LOGGED_IN,
      "GET /healthz": { ok: true, simulated: false },
      "POST /auth/login": { status: 429, body: { detail: { code: "login_locked", message: "Too many", retry_after: 600 } } },
    });
    renderWithProviders(<App />);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Username"), "admin");
    await user.type(screen.getByLabelText("Password"), "x");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText(/Try again in about 10 minutes/)).toBeInTheDocument();
  });

  it("forces a password change before anything else", async () => {
    mockApi({ "GET /auth/session": session({ must_change_password: true }) });
    renderWithProviders(<App />);
    expect(await screen.findByRole("heading", { name: "Set a new password" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  });

  it("rejects mismatching or short new passwords locally", async () => {
    const { calls } = mockApi({ "GET /auth/session": session({ must_change_password: true }) });
    renderWithProviders(<App />);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Current password"), "old-password");
    await user.type(screen.getByLabelText("New password"), "short");
    await user.type(screen.getByLabelText("Repeat new password"), "short");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText(/at least 10 characters long/)).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/auth/password")).toBe(false);
  });
});
