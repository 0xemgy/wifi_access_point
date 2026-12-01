import { Eye, EyeOff } from "lucide-react";
import { useState, type FormEvent } from "react";

import { api, ApiError, errorMessage } from "../api/client";
import { useConfigMutation } from "../api/queries";
import type { Network, Radio, Security, Uplink } from "../api/types";
import { Alert, Button, Field, Input, Modal, Select, Toggle } from "../components/ui";
import { bandLabel, channelLabel, securityLabel } from "../lib/format";
import { passphraseProblem, ssidProblem } from "../lib/validation";

export function usableRadios(radios: Radio[]): Radio[] {
  return radios.filter((r) => r.present && r.capabilities?.ap_supported);
}

function securityOptions(radio: Radio | undefined): Security[] {
  return radio?.capabilities?.wpa3_supported ? ["wpa2", "wpa2_wpa3", "wpa3"] : ["wpa2"];
}

export function PassphraseInput({ id, value, onChange, invalid }: {
  id: string; value: string; onChange: (v: string) => void; invalid?: boolean;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="relative">
      <Input id={id} type={visible ? "text" : "password"} autoComplete="new-password" value={value} invalid={invalid}
        onChange={(e) => onChange(e.target.value)} className="pr-10" spellCheck={false} />
      <button type="button" onClick={() => setVisible(!visible)} aria-label={visible ? "Hide password" : "Show password"}
        className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-500 hover:text-slate-800">
        {visible ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
      </button>
    </div>
  );
}

interface Props {
  open: boolean;
  network: Network | null; // null = create
  radios: Radio[];
  uplinks: Uplink[];
  onClose: () => void;
}

export function NetworkForm({ open, network, radios, uplinks, onClose }: Props) {
  const candidates = usableRadios(radios);
  const firstUplink = uplinks.find((u) => u.present && !u.is_management) ?? uplinks.find((u) => u.present);
  const [ssid, setSsid] = useState(network?.ssid ?? "");
  const [passphrase, setPassphrase] = useState("");
  const [radioId, setRadioId] = useState(network?.radio_id ?? candidates[0]?.id ?? "");
  const [uplinkId, setUplinkId] = useState(network?.uplink_id ?? firstUplink?.id ?? "");
  const [security, setSecurity] = useState<Security>(network?.security ?? "wpa2");
  const [enabled, setEnabled] = useState(network?.enabled ?? true);
  const [hidden, setHidden] = useState(network?.hidden ?? false);
  const [touched, setTouched] = useState(false);

  const radio = radios.find((r) => r.id === radioId);
  const uplink = uplinks.find((u) => u.id === uplinkId);
  const allowedSecurity = securityOptions(radio);
  const effectiveSecurity = allowedSecurity.includes(security) ? security : "wpa2";

  const save = useConfigMutation((body: Record<string, unknown>) =>
    network
      ? api<Network>(`/networks/${network.id}`, { method: "PATCH", body })
      : api<Network>("/networks", { method: "POST", body }),
  );

  const serverError = save.error instanceof ApiError ? save.error : null;
  const ssidError = (touched ? ssidProblem(ssid) : null) ?? serverError?.fieldMessage("ssid");
  const passError =
    (!network && touched ? passphraseProblem(passphrase) : null) ?? serverError?.fieldMessage("passphrase");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setTouched(true);
    if (ssidProblem(ssid) || (!network && passphraseProblem(passphrase)) || !radioId || !uplinkId) return;
    const body: Record<string, unknown> = {
      ssid, security: effectiveSecurity, radio_id: radioId, uplink_id: uplinkId, enabled, hidden,
    };
    if (!network) body.passphrase = passphrase;
    save.mutate(body, { onSuccess: onClose });
  };

  const usedOnRadio = radio ? radio.enabled_network_count - (network && network.radio_id === radio.id && network.enabled ? 1 : 0) : 0;
  const maxOnRadio = radio?.capabilities?.max_ap_interfaces ?? 0;

  return (
    <Modal
      open={open}
      title={network ? `Edit "${network.ssid}"` : "New WiFi network"}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="network-form" loading={save.isPending}>
            {network ? "Save" : "Create"}
          </Button>
        </>
      }
    >
      <form id="network-form" onSubmit={submit} className="space-y-4" noValidate>
        {candidates.length === 0 && (
          <Alert tone="danger">No radio supports access point mode, so no network can be created.</Alert>
        )}
        {save.isError && !serverError?.fields.length && <Alert tone="danger">{errorMessage(save.error)}</Alert>}

        <Field label="Network name (SSID)" htmlFor="ssid" error={ssidError ?? undefined} hint="Up to 32 bytes.">
          <Input id="ssid" value={ssid} invalid={!!ssidError} maxLength={32} onChange={(e) => setSsid(e.target.value)} />
        </Field>

        {!network && (
          <Field label="WiFi password" htmlFor="passphrase" error={passError ?? undefined}
            hint="8 to 63 printable ASCII characters. It cannot be displayed again after saving.">
            <PassphraseInput id="passphrase" value={passphrase} onChange={setPassphrase} invalid={!!passError} />
          </Field>
        )}

        <Field label="Radio" htmlFor="radio"
          hint={radio ? `${bandLabel(radio.band)}, ${channelLabel(radio.channel)} · ${usedOnRadio} of ${maxOnRadio} SSIDs used` : undefined}>
          <Select id="radio" value={radioId} onChange={(e) => setRadioId(e.target.value)}>
            {candidates.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name} ({bandLabel(r.band)})
              </option>
            ))}
          </Select>
        </Field>
        {radio && enabled && usedOnRadio >= maxOnRadio && (
          <Alert tone="warning">
            This radio already uses all {maxOnRadio} SSID slot(s). Saving is possible, but applying will fail until
            another network on this radio is disabled or moved.
          </Alert>
        )}

        <Field label="Network connection (bridge)" htmlFor="uplink"
          hint="The wired network that devices on this WiFi network are connected to.">
          <Select id="uplink" value={uplinkId} onChange={(e) => setUplinkId(e.target.value)}>
            {uplinks.map((u) => (
              <option key={u.id} value={u.id} disabled={!u.present}>
                {u.label === u.id ? u.id : `${u.label} (${u.id})`}
                {u.is_management ? " · management" : ""}
                {!u.present ? " · not available" : ""}
              </option>
            ))}
          </Select>
        </Field>
        {uplink?.is_management && (
          <Alert tone="warning">
            This is the management connection: devices on this WiFi network can reach the admin interface.
          </Alert>
        )}

        <Field label="Security" htmlFor="security"
          hint={allowedSecurity.length === 1 ? "This radio supports WPA2 only." : "WPA2/WPA3 transition is compatible with older devices."}>
          <Select id="security" value={effectiveSecurity} onChange={(e) => setSecurity(e.target.value as Security)}>
            {allowedSecurity.map((s) => (
              <option key={s} value={s}>{securityLabel(s)}</option>
            ))}
          </Select>
        </Field>

        <Toggle label="Enabled" checked={enabled} onChange={setEnabled}
          description="Disabled networks keep their settings but are not broadcast." />
        <Toggle label="Hidden network" checked={hidden} onChange={setHidden}
          description="The name is not broadcast; devices must enter it manually." />
      </form>
    </Modal>
  );
}

export function ChangePassphraseDialog({ network, onClose }: { network: Network | null; onClose: () => void }) {
  const [value, setValue] = useState("");
  const [touched, setTouched] = useState(false);
  const save = useConfigMutation((passphrase: string) =>
    api<void>(`/networks/${network?.id}/passphrase`, { method: "PUT", body: { passphrase } }),
  );
  const problem = touched ? passphraseProblem(value) : null;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setTouched(true);
    if (passphraseProblem(value)) return;
    save.mutate(value, { onSuccess: onClose });
  };

  return (
    <Modal open={network !== null} title={`Change password of "${network?.ssid ?? ""}"`} onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="passphrase-form" loading={save.isPending}>Save</Button>
        </>
      }>
      <form id="passphrase-form" onSubmit={submit} className="space-y-4" noValidate>
        {save.isError && <Alert tone="danger">{errorMessage(save.error)}</Alert>}
        <Field label="New WiFi password" htmlFor="new-passphrase" error={problem ?? undefined}
          hint="All devices must reconnect with the new password after applying.">
          <PassphraseInput id="new-passphrase" value={value} onChange={setValue} invalid={!!problem} />
        </Field>
      </form>
    </Modal>
  );
}
