import { KeyRound, Pencil, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import { api, errorMessage } from "../api/client";
import { useChanges, useConfigMutation, useNetworks, useRadios, useUplinks } from "../api/queries";
import type { Network, Uplink } from "../api/types";
import {
  Alert, Badge, Button, Card, ConfirmDialog, EmptyState, Field, Input, Modal, PageHeader, Spinner, Toggle,
} from "../components/ui";
import { bandLabel, securityLabel, type Tone } from "../lib/format";
import { ChangePassphraseDialog, NetworkForm, usableRadios } from "./NetworkForm";

const NETWORK_STATUS: Record<Network["status"], { label: string; tone: Tone }> = {
  active: { label: "Broadcasting", tone: "success" },
  inactive: { label: "Disabled", tone: "neutral" },
  not_active: { label: "Not broadcasting", tone: "warning" },
  not_applied: { label: "Not applied yet", tone: "info" },
};

/** Status shown on a network card, taking unapplied changes into account. */
export function networkStatus(n: Network, pending: Set<string>): { label: string; tone: Tone } {
  if (!pending.has(n.id)) return NETWORK_STATUS[n.status];
  if (n.status === "active") return { label: "Broadcasting · changes pending", tone: "info" };
  return n.enabled ? NETWORK_STATUS.not_applied : NETWORK_STATUS.inactive;
}

export function NetworksPage() {
  const networks = useNetworks();
  const radios = useRadios();
  const uplinks = useUplinks();
  const changes = useChanges();
  const [editing, setEditing] = useState<Network | null>(null);
  const [creating, setCreating] = useState(false);
  const [passphraseFor, setPassphraseFor] = useState<Network | null>(null);
  const [deleting, setDeleting] = useState<Network | null>(null);

  const toggle = useConfigMutation((n: Network) =>
    api<Network>(`/networks/${n.id}`, { method: "PATCH", body: { enabled: !n.enabled } }),
  );
  const remove = useConfigMutation((n: Network) => api<void>(`/networks/${n.id}`, { method: "DELETE" }));

  if (networks.isPending || radios.isPending || uplinks.isPending) return <Spinner />;
  const error = networks.error ?? radios.error ?? uplinks.error;
  if (error) return <Alert tone="danger">{errorMessage(error)}</Alert>;

  const radioById = new Map(radios.data!.map((r) => [r.id, r]));
  const uplinkById = new Map(uplinks.data!.map((u) => [u.id, u]));
  const canCreate = usableRadios(radios.data!).length > 0;
  const pending = new Set((changes.data?.changes ?? []).filter((c) => c.kind === "network").map((c) => c.id));

  return (
    <>
      <PageHeader
        title="WiFi Networks"
        description="Each network (SSID) has its own password and is bridged to one of the network connections. Changes take effect after you apply them."
        actions={
          <Button variant="primary" icon={<Plus className="size-4" />} disabled={!canCreate} onClick={() => setCreating(true)}>
            New network
          </Button>
        }
      />
      {(toggle.isError || remove.isError) && (
        <div className="mb-4"><Alert tone="danger">{errorMessage(toggle.error ?? remove.error)}</Alert></div>
      )}

      {networks.data!.length === 0 ? (
        <EmptyState title="No WiFi networks yet">Create a network to start broadcasting.</EmptyState>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {networks.data!.map((n) => {
            const radio = radioById.get(n.radio_id);
            const uplink = uplinkById.get(n.uplink_id);
            const st = networkStatus(n, pending);
            return (
              <article key={n.id} className="flex flex-col rounded-xl bg-white shadow-sm ring-1 ring-slate-200"
                aria-label={`Network ${n.ssid}`}>
                <div className="flex items-start justify-between gap-2 p-4">
                  <div className="min-w-0">
                    <h3 className="truncate text-lg font-semibold text-slate-900">{n.ssid}</h3>
                    <div className="mt-1 flex flex-wrap gap-1.5">
                      <Badge tone={st.tone} dot>{st.label}</Badge>
                      {n.hidden && <Badge>Hidden</Badge>}
                    </div>
                  </div>
                  <Toggle label={`Enable ${n.ssid}`} hideLabel checked={n.enabled} disabled={toggle.isPending}
                    onChange={() => toggle.mutate(n)} />
                </div>
                <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1.5 border-t border-slate-100 px-4 py-3 text-sm">
                  <dt className="text-slate-500">Radio</dt>
                  <dd className="truncate">{radio ? `${radio.name} · ${bandLabel(radio.band)}` : n.radio_id}</dd>
                  <dt className="text-slate-500">Connection</dt>
                  <dd className="truncate">{uplink ? (uplink.label === uplink.id ? uplink.id : `${uplink.label} (${uplink.id})`) : n.uplink_id}</dd>
                  <dt className="text-slate-500">Security</dt>
                  <dd>{securityLabel(n.security)}</dd>
                  <dt className="text-slate-500">Clients</dt>
                  <dd className="tabular-nums">{n.client_count}</dd>
                </dl>
                <div className="mt-auto flex flex-wrap gap-1 border-t border-slate-100 px-2 py-2">
                  <Button size="sm" variant="ghost" icon={<Pencil className="size-4" />} onClick={() => setEditing(n)}>Edit</Button>
                  <Button size="sm" variant="ghost" icon={<KeyRound className="size-4" />} onClick={() => setPassphraseFor(n)}>
                    Password
                  </Button>
                  <Button size="sm" variant="ghost" className="ml-auto text-red-700" icon={<Trash2 className="size-4" />}
                    onClick={() => setDeleting(n)}>Delete</Button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <UplinksCard uplinks={uplinks.data!} />

      {(creating || editing) && (
        <NetworkForm open network={editing} radios={radios.data!} uplinks={uplinks.data!}
          onClose={() => { setCreating(false); setEditing(null); }} />
      )}
      <ChangePassphraseDialog key={passphraseFor?.id ?? "none"} network={passphraseFor} onClose={() => setPassphraseFor(null)} />
      <ConfirmDialog
        open={deleting !== null}
        title="Delete network"
        message={<>Delete <strong>{deleting?.ssid}</strong>? It stops broadcasting once you apply the change.</>}
        confirmLabel="Delete"
        danger
        busy={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting, { onSuccess: () => setDeleting(null) })}
        onCancel={() => setDeleting(null)}
      />
    </>
  );
}

function UplinksCard({ uplinks }: { uplinks: Uplink[] }) {
  const [renaming, setRenaming] = useState<Uplink | null>(null);
  return (
    <Card title="Network connections" className="mt-8" bodyClassName="p-0">
      <p className="border-b border-slate-200 px-4 py-3 text-sm text-slate-600">
        Connections provided by Proxmox to this container (one per network, e.g. LAN, IoT, Guest). Give them a name
        so you recognise which Proxmox bridge or VLAN they belong to; the container cannot see the host names.
      </p>
      <div className="overflow-x-auto">
        <table className="min-w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-4 py-2 font-medium">Interface</th>
              <th className="px-4 py-2 font-medium">Name</th>
              <th className="px-4 py-2 font-medium">State</th>
              <th className="px-4 py-2 font-medium">Bridge</th>
              <th className="px-4 py-2 font-medium">Networks</th>
              <th className="px-4 py-2" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {uplinks.map((u) => (
              <tr key={u.id}>
                <td className="px-4 py-2.5 font-mono">{u.id}</td>
                <td className="px-4 py-2.5">
                  {u.label}
                  {u.is_management && <span className="ml-2"><Badge tone="info">management</Badge></span>}
                </td>
                <td className="px-4 py-2.5">
                  {!u.present ? <Badge tone="danger">Not available</Badge>
                    : <Badge tone={u.up ? "success" : "danger"} dot>{u.up ? "Up" : "Down"}</Badge>}
                </td>
                <td className="px-4 py-2.5 font-mono text-slate-600">{u.bridge}</td>
                <td className="px-4 py-2.5 tabular-nums">{u.network_count}</td>
                <td className="px-4 py-2.5 text-right">
                  <Button size="sm" variant="ghost" icon={<Pencil className="size-4" />} onClick={() => setRenaming(u)}
                    aria-label={`Rename ${u.id}`}>Rename</Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {renaming && <RenameUplink uplink={renaming} onClose={() => setRenaming(null)} />}
    </Card>
  );
}

function RenameUplink({ uplink, onClose }: { uplink: Uplink; onClose: () => void }) {
  const [label, setLabel] = useState(uplink.label);
  const save = useConfigMutation((value: string) =>
    api<Uplink>(`/uplinks/${uplink.id}`, { method: "PATCH", body: { label: value } }),
  );
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (label.trim()) save.mutate(label.trim(), { onSuccess: onClose });
  };
  return (
    <Modal open title={`Name for ${uplink.id}`} onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form="rename-form" loading={save.isPending}>Save</Button></>}>
      <form id="rename-form" onSubmit={submit} className="space-y-3">
        {save.isError && <Alert tone="danger">{errorMessage(save.error)}</Alert>}
        <Field label="Name" htmlFor="uplink-label" hint="For example: IoT (vmbr1) or Guest VLAN 30">
          <Input id="uplink-label" value={label} maxLength={64} onChange={(e) => setLabel(e.target.value)} />
        </Field>
      </form>
    </Modal>
  );
}
