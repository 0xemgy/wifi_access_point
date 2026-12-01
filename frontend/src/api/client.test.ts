import { afterEach, describe, expect, it, vi } from "vitest";

import { mockApi } from "../test/utils";
import { api, ApiError, setCsrfToken, setUnauthorizedHandler } from "./client";

afterEach(() => {
  setCsrfToken(null);
  setUnauthorizedHandler(null);
});

describe("api client", () => {
  it("sends the CSRF token only on state-changing requests", async () => {
    const { calls } = mockApi({ "GET /status": { ok: 1 }, "POST /config/apply": { phase: "validating" } });
    setCsrfToken("token-123");
    await api("/status");
    await api("/config/apply", { method: "POST" });
    expect(calls[0]!.headers["X-CSRF-Token"]).toBeUndefined();
    expect(calls[1]!.headers["X-CSRF-Token"]).toBe("token-123");
  });

  it("turns error responses into ApiError with field messages", async () => {
    mockApi({
      "POST /networks": {
        status: 422,
        body: { detail: { code: "invalid_input", message: "SSID must not be empty.",
          fields: [{ path: "ssid", message: "SSID must not be empty." }] } },
      },
    });
    const error = (await api("/networks", { method: "POST", body: {} }).catch((e: unknown) => e)) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(422);
    expect(error.code).toBe("invalid_input");
    expect(error.fieldMessage("ssid")).toBe("SSID must not be empty.");
  });

  it("calls the unauthorized handler on 401, except for the login itself", async () => {
    mockApi({
      "GET /status": { status: 401, body: { detail: { code: "not_authenticated", message: "Please log in." } } },
      "POST /auth/login": { status: 401, body: { detail: { code: "invalid_credentials", message: "Invalid" } } },
    });
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    await expect(api("/status")).rejects.toThrow("Please log in.");
    expect(handler).toHaveBeenCalledTimes(1);
    await expect(api("/auth/login", { method: "POST", body: {} })).rejects.toThrow("Invalid");
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("reports network failures", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("offline"); }));
    const error = (await api("/status").catch((e: unknown) => e)) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe("network_error");
  });

  it("returns undefined for 204 responses", async () => {
    mockApi({ "DELETE /networks/n1": undefined });
    await expect(api("/networks/n1", { method: "DELETE" })).resolves.toBeUndefined();
  });
});
