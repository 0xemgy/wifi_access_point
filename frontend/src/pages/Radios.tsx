import { Globe, Save } from "lucide-react";
import { useState, type FormEvent } from "react";

import { api, errorMessage } from "../api/client";
import { useChannels, useConfigMutation, useRadios, useRegulatory } from "../api/queries";
import type { Band, Radio } from "../api/types";
import { Alert, Badge, Button, Card, Field, Input, KeyValue, PageHeader, Select, Spinner, Toggle } from "../components/ui";
import { RADIO_STATE, bandLabel } from "../lib/format";

export function RadiosPage() {
  const radios = useRadios();
  const reg = useRegulatory();

  if (radios.isPending) return <Spinner />;
  if (radios.isError) return <Alert tone="danger">{errorMessage(radios.error)}</Alert>;

  return (
    <>
      <PageHeader
        title="Radios"
        description="WiFi hardware detected in the system. Band, channel and transmit power apply to all networks on a radio."
      />
      {reg.data && (
        <Card className="mb-6" title={<span className="flex items-center gap-2"><Globe className="size-4" /> Region</span>}>
          <div className="space-y-3">
            <KeyValue items={[
              ["Regulatory domain (system)", reg.data.country === "00" ? "00 (world, most restrictive)" : reg.data.country],
              ["Configured country", reg.data.configured_country ?? "not set"],
              ["DFS region", reg.data.dfs_region || "–"],
            ]} />
            {reg.data.note && <Alert tone="warning">{reg.data.note}</Alert>}
            <p className="text-xs text-slate-500">
              The region determines the allowed channels and transmit power. It is a system-wide setting of the
              Proxmox host and cannot be changed from this interface (see the installation guide).
            </p>
          </div>
        </Card>
      )}
      <div className="space-y-6">
        {radios.data.map((r) => (
          <RadioCard key={`${r.id}-${r.band}-${r.channel}-${r.width}-${r.tx_power_dbm}-${r.enabled}-${r.name}`} radio={r} />
        ))}
        {radios.data.length === 0 && <Alert tone="warning">No WiFi radios were detected.</Alert>}
      </div>
    </>
  );
}

function RadioCard({ radio }: { radio: Radio }) {
  const caps = radio.capabilities;
  const [name, setName] = useState(radio.name);
  const [enabled, setEnabled] = useState(radio.enabled);
  const [band, setBand] = useState<Band>(radio.band);
  const [channel, setChannel] = useState(radio.channel);
  const [width, setWidth] = useState(radio.width);
  const [txAuto, setTxAuto] = useState(radio.tx_power_dbm === null);
  const [tx, setTx] = useState(radio.tx_power_dbm ?? caps?.tx_power_max_dbm ?? 20);

  const channels = useChannels(radio.id, band, radio.present);
  const save = useConfigMutation((body: Record<string, unknown>) =>
    api<Radio>(`/radios/${encodeURIComponent(radio.id)}`, { method: "PATCH", body }),
  );

  const state = RADIO_STATE[radio.runtime.state];
  const bandCaps = caps?.bands.find((b) => b.band === band);
  const selected = channels.data?.find((c) => c.number === channel);
  const widthOptions = channel === 0 ? (bandCaps?.widths ?? [20]) : (selected?.widths.length ? selected.widths : [20]);
  // Keep the chosen width visible even if the channel list does not offer it (still loading, or the card
  // reported fewer channels for a moment, e.g. while its regulatory domain was being re-detected). A select
  // whose value has no option silently shows the first one, which looked like "jumped back to 20 MHz".
  const shownWidths = widthOptions.includes(width) ? widthOptions : [...widthOptions, width].sort((a, b) => a - b);
  const maxTx = Math.min(caps?.tx_power_max_dbm ?? 20, selected ? Math.floor(selected.max_power_dbm) : 99);

  const changeBand = (b: Band) => {
    setBand(b);
    setChannel(caps?.acs_supported ? 0 : -1);
    setWidth(20);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const body: Record<string, unknown> = {};
    if (name !== radio.name) body.name = name;
    if (enabled !== radio.enabled) body.enabled = enabled;
    if (band !== radio.band) body.band = band;
    if (channel !== radio.channel || band !== radio.band) body.channel = channel;
    if (width !== radio.width || band !== radio.band) body.width = width;
    const newTx = txAuto ? null : tx;
    if (newTx !== radio.tx_power_dbm) body.tx_power_dbm = newTx;
    if (Object.keys(body).length > 0) save.mutate(body);
  };

  return (
    <Card
      title={
        <span className="flex flex-wrap items-center gap-2">
          {radio.name}
          <Badge tone={state.tone} dot>{state.label}</Badge>
          {radio.runtime.channel !== null && radio.runtime.state === "active" && (
            <span className="text-sm font-normal text-slate-500">on channel {radio.runtime.channel}</span>
          )}
        </span>
      }
    >
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="space-y-4">
          {!radio.present && <Alert tone="danger">This radio is currently not present in the system.</Alert>}
          {radio.present && !caps?.ap_supported && (
            <Alert tone="danger">This radio does not support access point mode and cannot be used.</Alert>
          )}
          {radio.runtime.message && radio.runtime.state !== "off" && <Alert tone="info">{radio.runtime.message}</Alert>}

          <form onSubmit={submit} className="space-y-4" aria-label={`Settings of ${radio.name}`}>
            {save.isError && <Alert tone="danger">{errorMessage(save.error)}</Alert>}
            <Field label="Name" htmlFor={`name-${radio.id}`}>
              <Input id={`name-${radio.id}`} value={name} maxLength={64} onChange={(e) => setName(e.target.value)} />
            </Field>
            <Toggle label="Radio enabled" checked={enabled} onChange={setEnabled} disabled={!caps?.ap_supported}
              description={`${radio.enabled_network_count} enabled network(s) on this radio`} />

            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Frequency band" htmlFor={`band-${radio.id}`}
                hint={caps?.bands.some((b) => b.usable_channel_count === 0)
                  ? "Bands marked \"AP not permitted\" are supported by the card, but not for an access point here (see Limitations)."
                  : undefined}>
                <Select id={`band-${radio.id}`} value={band} disabled={!caps?.ap_supported}
                  onChange={(e) => changeBand(e.target.value as Band)}>
                  {caps?.bands.map((b) => (
                    <option key={b.band} value={b.band} disabled={b.usable_channel_count === 0}>
                      {bandLabel(b.band)}{b.usable_channel_count === 0 ? " (AP not permitted)" : ""}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Channel" htmlFor={`channel-${radio.id}`}
                hint={selected?.dfs ? "DFS channel: starts after a radar check of 1–10 minutes." : undefined}>
                <Select id={`channel-${radio.id}`} value={channel} disabled={!caps?.ap_supported}
                  onChange={(e) => { setChannel(Number(e.target.value)); setWidth(20); }}>
                  {channel === -1 && <option value={-1} disabled>Choose a channel</option>}
                  {caps?.acs_supported && <option value={0}>Automatic</option>}
                  {channels.data?.filter((c) => c.usable).map((c) => (
                    <option key={c.number} value={c.number}>
                      {c.number} ({c.freq_mhz} MHz){c.dfs ? " · DFS" : ""}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Channel width" htmlFor={`width-${radio.id}`}>
                <Select id={`width-${radio.id}`} value={width} disabled={!caps?.ap_supported}
                  onChange={(e) => setWidth(Number(e.target.value))}>
                  {shownWidths.map((w) => (
                    <option key={w} value={w}>
                      {w} MHz{channels.data && !widthOptions.includes(w) ? " (currently not offered)" : ""}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Transmit power" htmlFor={`tx-${radio.id}`}
                hint={caps?.tx_power_settable ? `Up to ${maxTx} dBm on this channel.` : "Fixed by the driver."}>
                <div className="flex items-center gap-3">
                  <label className="flex items-center gap-1.5 text-sm">
                    <input type="checkbox" checked={txAuto} disabled={!caps?.tx_power_settable}
                      onChange={(e) => setTxAuto(e.target.checked)} />
                    Automatic
                  </label>
                  {!txAuto && caps?.tx_power_settable && (
                    <Input id={`tx-${radio.id}`} type="number" className="w-24" min={caps.tx_power_min_dbm} max={maxTx}
                      value={tx} onChange={(e) => setTx(Number(e.target.value))} />
                  )}
                </div>
              </Field>
            </div>
            <Button type="submit" variant="primary" icon={<Save className="size-4" />} loading={save.isPending}
              disabled={channel === -1}>
              Save radio settings
            </Button>
          </form>
        </div>

        <div className="space-y-4">
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-800">Hardware</h3>
            {caps ? (
              <KeyValue items={[
                ["Model", caps.model],
                ["Driver", caps.driver],
                ["Device", `${caps.phy} · ${radio.id}`],
                ["Interface", radio.ifname],
                ["Bands", caps.bands.map((b) => `${bandLabel(b.band)} (${b.standards.map((s) => `802.11${s}`).join(", ")})`).join(" · ")],
                ["Max. SSIDs", caps.max_ap_interfaces],
                ["Automatic channel", caps.acs_supported ? "supported" : "not supported"],
                ["DFS channels", caps.dfs_supported ? "supported" : "not supported"],
                ["WPA3", caps.wpa3_supported ? "supported" : "not supported"],
              ]} />
            ) : <p className="text-sm text-slate-500">No hardware information available.</p>}
          </div>
          {radio.limitations.length > 0 && (
            <div>
              <h3 className="mb-2 text-sm font-semibold text-slate-800">Limitations</h3>
              <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700">
                {radio.limitations.map((l) => <li key={l}>{l}</li>)}
              </ul>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}
