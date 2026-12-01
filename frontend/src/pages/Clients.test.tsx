import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Client } from "../api/types";
import { RADIOS, mockApi, network, renderWithProviders } from "../test/utils";
import { ClientsPage } from "./Clients";

const client = (over: Partial<Client>): Client => ({
  mac: "02:00:00:00:00:01", network_id: "n1", ssid: "Home", radio_id: RADIOS[0]!.id, radio_name: "Capable radio",
  ifname: "wap0", uplink: "eth1", uplink_label: "IoT (vmbr1)", connected_seconds: 3720, signal_dbm: -58,
  rx_bytes: 1024, tx_bytes: 2048, ip: null, ...over,
});

describe("connected clients page", () => {
  it("shows clients with signal, duration and unknown IPs", async () => {
    mockApi({
      "GET /clients": [client({}), client({ mac: "02:00:00:00:00:02", ip: "192.168.1.20", signal_dbm: -80 })],
      "GET /networks": [network()],
      "GET /radios": RADIOS,
    });
    renderWithProviders(<ClientsPage />);
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(within(rows[1]!).getByText("unknown")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("1 h 2 min")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("-58 dBm")).toBeInTheDocument();
    expect(within(rows[2]!).getByText("192.168.1.20")).toBeInTheDocument();
  });

  it("filters by network and radio via the API", async () => {
    const { calls } = mockApi({
      "GET /clients": [client({})],
      "GET /clients?network=n1": [client({})],
      "GET /clients?network=n1&radio=02%3A00%3A00%3Abb%3A00%3A00": [],
      "GET /networks": [network()],
      "GET /radios": RADIOS,
    });
    renderWithProviders(<ClientsPage />);
    const user = userEvent.setup();
    await screen.findByRole("table");
    await user.selectOptions(screen.getByLabelText("Network"), "n1");
    await user.selectOptions(screen.getByLabelText("Radio"), "02:00:00:bb:00:00");
    expect(await screen.findByText("No connected clients")).toBeInTheDocument();
    expect(screen.getByText("No device matches the selected filter.")).toBeInTheDocument();
    expect(calls.map((c) => c.path)).toContain("/clients?network=n1&radio=02%3A00%3A00%3Abb%3A00%3A00");
  });
});
