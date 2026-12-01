import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";

import type { Network, Radio, Uplink } from "../api/types";

type Handler = unknown | ((body: unknown, url: URL) => unknown);
export interface FakeResponse {
  status: number;
  body: unknown;
}

/** Stub `fetch` with a route table: { "GET /networks": data, "POST /networks": (body) => ... }. */
export function mockApi(routes: Record<string, Handler>) {
  const calls: { method: string; path: string; body: unknown; headers: Record<string, string> }[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method ?? "GET";
    const path = url.pathname.replace(/^\/api\/v1/, "");
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : init?.body;
    calls.push({ method, path: path + url.search, body, headers: (init?.headers ?? {}) as Record<string, string> });
    const exact = `${method} ${path}${url.search}`;
    const key = exact in routes ? exact : Object.keys(routes).find((k) => k === `${method} ${path}`);
    if (!key) return new Response(JSON.stringify({ detail: { code: "not_found", message: `no mock for ${method} ${path}` } }), { status: 404 });
    const handler = routes[key];
    let result = typeof handler === "function" ? (handler as (b: unknown, u: URL) => unknown)(body, url) : handler;
    if (result instanceof Promise) result = await result;
    const fake = result as FakeResponse | undefined;
    if (fake && typeof fake === "object" && "status" in fake && "body" in fake) {
      return new Response(fake.status === 204 ? null : JSON.stringify(fake.body), { status: fake.status });
    }
    return result === undefined
      ? new Response(null, { status: 204 })
      : new Response(JSON.stringify(result), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

export function renderWithProviders(ui: ReactElement, { route = "/" }: { route?: string } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchInterval: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

// --------------------------------------------------------------------------- fixtures

const caps = (over: Partial<NonNullable<Radio["capabilities"]>> = {}): NonNullable<Radio["capabilities"]> => ({
  phy: "phy0", model: "Model", driver: "drv", ap_supported: true, max_ap_interfaces: 8,
  bands: [{ band: "2g", widths: [20, 40], standards: ["n"], usable_channel_count: 13 }],
  acs_supported: true, dfs_supported: false, wpa3_supported: true, tx_power_settable: true,
  tx_power_min_dbm: 1, tx_power_max_dbm: 20, ...over,
});

export function radio(over: Partial<Radio> = {}): Radio {
  return {
    id: "02:00:00:aa:00:00", name: "Capable radio", position: 0, ifname: "wap0", enabled: true, band: "2g",
    channel: 6, width: 20, tx_power_dbm: null, present: true, capabilities: caps(), limitations: [],
    runtime: { state: "off", channel: null, message: "" }, network_count: 0, enabled_network_count: 0, ...over,
  };
}

export const RADIOS: Radio[] = [
  radio(),
  radio({ id: "02:00:00:bb:00:00", name: "Limited radio", position: 1, ifname: "wap1",
    capabilities: caps({ max_ap_interfaces: 1, wpa3_supported: false, acs_supported: false }) }),
  radio({ id: "02:00:00:cc:00:00", name: "No AP radio", position: 2, ifname: "wap2",
    capabilities: caps({ ap_supported: false, max_ap_interfaces: 0 }) }),
];

export const UPLINKS: Uplink[] = [
  { id: "eth0", label: "eth0", present: true, up: true, mac: "", addresses: ["192.168.1.2/24"], is_management: true,
    bridge: "br-eth0", network_count: 0 },
  { id: "eth1", label: "IoT (vmbr1)", present: true, up: true, mac: "", addresses: [], is_management: false,
    bridge: "br-eth1", network_count: 0 },
];

export function network(over: Partial<Network> = {}): Network {
  return {
    id: "n1", ssid: "Home", enabled: true, security: "wpa2", hidden: false, radio_id: RADIOS[0]!.id,
    uplink_id: "eth1", position: 0, passphrase_set: true, created_at: "2026-12-01T10:00:00",
    updated_at: "2026-12-01T10:00:00", status: "active", client_count: 2, ...over,
  };
}
