import { RefreshCw } from "lucide-react";
import { useSearchParams } from "react-router";

import { errorMessage } from "../api/client";
import { useClients, useNetworks, useRadios } from "../api/queries";
import { Alert, EmptyState, Field, PageHeader, Select, SignalBars, Spinner } from "../components/ui";
import { formatBytes, formatDuration, signalBars } from "../lib/format";

export function ClientsPage() {
  const [params, setParams] = useSearchParams();
  const network = params.get("network") ?? "";
  const radio = params.get("radio") ?? "";
  const clients = useClients(network, radio);
  const networks = useNetworks();
  const radios = useRadios();

  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  return (
    <>
      <PageHeader
        title="Connected Clients"
        description="Devices currently connected to the WiFi networks. The list refreshes every 5 seconds."
        actions={clients.isFetching ? <span className="flex items-center gap-1.5 text-xs text-slate-500">
          <RefreshCw className="size-3.5 animate-spin" aria-hidden /> updating</span> : undefined}
      />
      <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:max-w-2xl">
        <Field label="Network" htmlFor="filter-network">
          <Select id="filter-network" value={network} onChange={(e) => setFilter("network", e.target.value)}>
            <option value="">All networks</option>
            {networks.data?.map((n) => <option key={n.id} value={n.id}>{n.ssid}</option>)}
          </Select>
        </Field>
        <Field label="Radio" htmlFor="filter-radio">
          <Select id="filter-radio" value={radio} onChange={(e) => setFilter("radio", e.target.value)}>
            <option value="">All radios</option>
            {radios.data?.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </Select>
        </Field>
      </div>

      {clients.isPending ? <Spinner /> : clients.isError ? (
        <Alert tone="danger">{errorMessage(clients.error)}</Alert>
      ) : clients.data.length === 0 ? (
        <EmptyState title="No connected clients">
          {network || radio ? "No device matches the selected filter." : "No device is connected right now."}
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-xl bg-white shadow-sm ring-1 ring-slate-200">
          <table className="min-w-full text-sm">
            <caption className="sr-only">Connected clients</caption>
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2.5 font-medium">Device (MAC)</th>
                <th className="px-4 py-2.5 font-medium">IP address</th>
                <th className="px-4 py-2.5 font-medium">Network</th>
                <th className="px-4 py-2.5 font-medium">Radio</th>
                <th className="px-4 py-2.5 font-medium">Connection</th>
                <th className="px-4 py-2.5 font-medium">Signal</th>
                <th className="px-4 py-2.5 font-medium">Connected</th>
                <th className="px-4 py-2.5 font-medium">Traffic</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {clients.data.map((c) => (
                <tr key={c.mac}>
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono">{c.mac}</td>
                  <td className="whitespace-nowrap px-4 py-2.5">
                    {c.ip ?? <span className="text-slate-400" title="The access point has no address on this network, so it cannot see the device's IP.">unknown</span>}
                  </td>
                  <td className="px-4 py-2.5 font-medium">{c.ssid}</td>
                  <td className="px-4 py-2.5">{c.radio_name}</td>
                  <td className="px-4 py-2.5">{c.uplink_label}</td>
                  <td className="whitespace-nowrap px-4 py-2.5"><SignalBars bars={signalBars(c.signal_dbm)} dbm={c.signal_dbm} /></td>
                  <td className="whitespace-nowrap px-4 py-2.5 tabular-nums">{formatDuration(c.connected_seconds)}</td>
                  <td className="whitespace-nowrap px-4 py-2.5 tabular-nums text-slate-600">
                    ↓ {formatBytes(c.tx_bytes)} · ↑ {formatBytes(c.rx_bytes)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-3 text-xs text-slate-500">
        IP addresses are only known for devices on networks where the access point itself has an address (usually the
        management network). Elsewhere they are shown as “unknown”.
      </p>
    </>
  );
}
