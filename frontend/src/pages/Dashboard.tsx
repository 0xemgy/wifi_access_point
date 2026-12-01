import { Cable, Clock, RadioTower, Smartphone, Wifi } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";

import { errorMessage } from "../api/client";
import { useStatus, useSystemInfo } from "../api/queries";
import { Alert, Badge, Card, KeyValue, PageHeader, Spinner } from "../components/ui";
import { RADIO_STATE, WIFI_STATE, applyStateLabel, channelLabel, formatDuration, type Tone } from "../lib/format";

const TONE_RING: Record<Tone, string> = {
  success: "text-emerald-600 bg-emerald-50",
  warning: "text-amber-600 bg-amber-50",
  danger: "text-red-600 bg-red-50",
  info: "text-sky-600 bg-sky-50",
  neutral: "text-slate-500 bg-slate-100",
};

function Stat({ icon, label, value, sub, tone = "neutral", to }: {
  icon: ReactNode; label: string; value: ReactNode; sub?: ReactNode; tone?: Tone; to?: string;
}) {
  const body = (
    <div className="flex items-start gap-4 rounded-xl bg-white p-4 shadow-sm ring-1 ring-slate-200 transition hover:ring-sky-300">
      <span className={`rounded-lg p-2.5 ${TONE_RING[tone]}`} aria-hidden>{icon}</span>
      <div className="min-w-0">
        <p className="text-sm text-slate-500">{label}</p>
        <p className="mt-0.5 text-2xl font-semibold tabular-nums text-slate-900">{value}</p>
        {sub && <p className="mt-0.5 text-xs text-slate-500">{sub}</p>}
      </div>
    </div>
  );
  return to ? <Link to={to} className="block rounded-xl">{body}</Link> : body;
}

const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

export function DashboardPage() {
  const status = useStatus();
  const info = useSystemInfo();

  if (status.isPending) return <Spinner />;
  if (status.isError) return <Alert tone="danger">{errorMessage(status.error)}</Alert>;
  const s = status.data;
  const wifi = WIFI_STATE[s.wifi.state];
  const last = applyStateLabel(s.apply);
  const upUplinks = s.uplinks.filter((u) => u.up).length;

  return (
    <>
      <PageHeader title="Dashboard" description="Overview of the access point and its WiFi networks." />
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Stat icon={<Wifi className="size-5" />} label="Status" value={capitalize(wifi.label.replace("WiFi ", ""))}
          tone={wifi.tone} sub={s.unapplied_changes ? `${s.unapplied_changes} unapplied change(s)` : "Configuration up to date"} />
        <Stat icon={<Wifi className="size-5" />} label="Active networks" value={`${s.networks.active} / ${s.networks.enabled}`}
          sub={`${s.networks.total} configured`} to="/networks" tone={s.networks.active ? "success" : "neutral"} />
        <Stat icon={<Smartphone className="size-5" />} label="Connected clients" value={s.clients} to="/clients"
          tone="info" />
        <Stat icon={<Clock className="size-5" />} label="Uptime"
          value={s.system ? formatDuration(s.system.uptime_seconds) : "–"} sub={s.system?.hostname} />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <Card title={<span className="flex items-center gap-2"><RadioTower className="size-4" /> Radios</span>}
          className="lg:col-span-2" bodyClassName="p-0">
          <ul className="divide-y divide-slate-200">
            {s.radios.map((r) => {
              const st = RADIO_STATE[r.state];
              return (
                <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                  <div className="min-w-0">
                    <p className="truncate font-medium text-slate-900">{r.name}</p>
                    <p className="text-xs text-slate-500">
                      {r.channel !== null ? channelLabel(r.channel) : "No channel"}
                      {r.message && ` · ${r.message}`}
                    </p>
                  </div>
                  <Badge tone={st.tone} dot>{st.label}</Badge>
                </li>
              );
            })}
            {s.radios.length === 0 && <li className="px-4 py-3 text-sm text-slate-500">No radios detected.</li>}
          </ul>
        </Card>

        <Card title={<span className="flex items-center gap-2"><Cable className="size-4" /> Network connections</span>}
          bodyClassName="p-0">
          <p className="border-b border-slate-200 px-4 py-2 text-xs text-slate-500">
            {upUplinks} of {s.uplinks.length} connected
          </p>
          <ul className="divide-y divide-slate-200">
            {s.uplinks.map((u) => (
              <li key={u.id} className="flex items-center justify-between px-4 py-2.5 text-sm">
                <span className="font-medium">
                  {u.id}
                  {u.is_management && <span className="ml-2 text-xs font-normal text-slate-500">management</span>}
                </span>
                <Badge tone={u.up ? "success" : "danger"} dot>{u.up ? "Up" : "Down"}</Badge>
              </li>
            ))}
          </ul>
        </Card>

        <Card title="Last configuration change" className="lg:col-span-2">
          {last ? (
            <Alert tone={last.tone} title={last.label}>
              {s.apply.message && s.apply.last_result !== "success" && <p>{s.apply.message}</p>}
            </Alert>
          ) : (
            <p className="text-sm text-slate-600">
              No configuration has been applied yet. Create a WiFi network under{" "}
              <Link className="font-medium text-sky-700 underline" to="/networks">WiFi Networks</Link> and apply it.
            </p>
          )}
        </Card>

        <Card title="System">
          {info.data ? (
            <KeyValue items={[
              ["Host", info.data.hostname],
              ["Operating system", info.data.os_name],
              ["hostapd", info.data.hostapd_version],
              ["App version", info.data.app_version],
              ["Mode", info.data.simulated ? "Simulation (mock)" : "Linux"],
            ]} />
          ) : <Spinner />}
        </Card>
      </div>
    </>
  );
}
