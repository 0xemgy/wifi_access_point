import { Download, FileCode, History, RotateCcw, Upload } from "lucide-react";
import { useState, type FormEvent } from "react";

import { api, errorMessage } from "../api/client";
import {
  useAudit, useConfigMutation, useInterfaces, usePreview, useRevisions, useServices, useSystemInfo,
} from "../api/queries";
import type { Revision } from "../api/types";
import { Alert, Badge, Button, Card, ConfirmDialog, Field, Input, KeyValue, PageHeader, Spinner } from "../components/ui";
import { formatDateTime, formatDuration, type Tone } from "../lib/format";

const SERVICE_TONE: Record<string, Tone> = { running: "success", stopped: "neutral", failed: "danger", unknown: "warning" };
const REVISION_STATE: Record<Revision["state"], { label: string; tone: Tone }> = {
  applied: { label: "Applied", tone: "success" },
  rolled_back: { label: "Rolled back", tone: "warning" },
  failed: { label: "Failed", tone: "danger" },
  pending: { label: "Pending", tone: "info" },
};

function Table({ head, children }: { head: string[]; children: React.ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
          <tr>{head.map((h) => <th key={h} className="px-4 py-2 font-medium">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100">{children}</tbody>
      </table>
    </div>
  );
}

export function SystemPage() {
  const info = useSystemInfo();
  const interfaces = useInterfaces();
  const services = useServices();

  return (
    <>
      <PageHeader title="System" description="Operating system, hardware, services, backups and history." />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="System information">
          {info.isPending ? <Spinner /> : info.isError ? <Alert tone="danger">{errorMessage(info.error)}</Alert> : (
            <KeyValue items={[
              ["Host name", info.data.hostname],
              ["Operating system", info.data.os_name],
              ["Kernel", info.data.kernel],
              ["hostapd", info.data.hostapd_version],
              ["Uptime", formatDuration(info.data.uptime_seconds)],
              ["App version", `${info.data.app_version} (Python ${info.data.python_version})`],
              ["Mode", info.data.simulated ? <Badge tone="warning">Simulation – no real hardware</Badge> : "Linux"],
            ]} />
          )}
        </Card>
        <Card title="WiFi hardware" bodyClassName="p-0">
          <Table head={["Device", "Model", "Driver"]}>
            {info.data?.wifi_hardware.map((h) => (
              <tr key={h.id}>
                <td className="px-4 py-2 font-mono">{h.phy}</td>
                <td className="px-4 py-2">{h.model}</td>
                <td className="px-4 py-2 font-mono">{h.driver}</td>
              </tr>
            ))}
          </Table>
        </Card>
        <Card title="Network interfaces" bodyClassName="p-0">
          <Table head={["Name", "Type", "State", "Addresses", "Bridge"]}>
            {interfaces.data?.map((i) => (
              <tr key={i.name}>
                <td className="px-4 py-2 font-mono">{i.name}</td>
                <td className="px-4 py-2">{i.kind}</td>
                <td className="px-4 py-2"><Badge tone={i.up ? "success" : "neutral"} dot>{i.up ? "up" : "down"}</Badge></td>
                <td className="px-4 py-2 font-mono text-xs">{i.addresses.join(", ") || "–"}</td>
                <td className="px-4 py-2 font-mono">{i.master ?? "–"}</td>
              </tr>
            ))}
          </Table>
        </Card>
        <Card title="Services" bodyClassName="p-0">
          <Table head={["Service", "State", "Details"]}>
            {services.data?.map((s) => (
              <tr key={s.name}>
                <td className="px-4 py-2">{s.name}</td>
                <td className="px-4 py-2"><Badge tone={SERVICE_TONE[s.state] ?? "neutral"} dot>{s.state}</Badge></td>
                <td className="px-4 py-2 text-slate-600">{s.detail || "–"}</td>
              </tr>
            ))}
          </Table>
        </Card>
        <BackupCard />
        <RevisionsCard />
      </div>
      <PreviewCard />
      <AuditCard />
    </>
  );
}

function download(filename: string, data: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function BackupCard() {
  const [exportPw, setExportPw] = useState("");
  const [importPw, setImportPw] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const doExport = useConfigMutation((password: string) =>
    api<unknown>("/backup/export", { method: "POST", body: { password } }),
  );
  const doImport = useConfigMutation((form: FormData) =>
    api<{ message: string }>("/backup/import", { method: "POST", form }),
  );

  const submitExport = (e: FormEvent) => {
    e.preventDefault();
    setNotice(null);
    doExport.mutate(exportPw, {
      onSuccess: (data) => {
        const stamp = new Date().toISOString().replace(/[:T]/g, "-").slice(0, 19);
        download(`wap-backup-${stamp}.json`, data);
        setExportPw("");
        setNotice("Backup downloaded. Keep the file and its password safe: it contains the WiFi passwords.");
      },
    });
  };

  const submitImport = (e: FormEvent) => {
    e.preventDefault();
    if (!file) return;
    setNotice(null);
    const form = new FormData();
    form.append("file", file);
    form.append("password", importPw);
    doImport.mutate(form, {
      onSuccess: (data) => {
        setImportPw("");
        setNotice(data.message);
      },
    });
  };

  return (
    <Card title="Backup and restore">
      <div className="space-y-6">
        {notice && <Alert tone="success">{notice}</Alert>}
        <form onSubmit={submitExport} className="space-y-3">
          <h3 className="text-sm font-semibold text-slate-800">Export configuration</h3>
          {doExport.isError && <Alert tone="danger">{errorMessage(doExport.error)}</Alert>}
          <Field label="Password for the backup file" htmlFor="export-password"
            hint="At least 8 characters. The file is encrypted and includes the WiFi passwords.">
            <Input id="export-password" type="password" autoComplete="new-password" value={exportPw}
              onChange={(e) => setExportPw(e.target.value)} />
          </Field>
          <Button type="submit" icon={<Download className="size-4" />} loading={doExport.isPending}
            disabled={exportPw.length < 8}>
            Download backup
          </Button>
        </form>
        <form onSubmit={submitImport} className="space-y-3 border-t border-slate-200 pt-5">
          <h3 className="text-sm font-semibold text-slate-800">Restore configuration</h3>
          {doImport.isError && <Alert tone="danger">{errorMessage(doImport.error)}</Alert>}
          <Field label="Backup file" htmlFor="import-file">
            <input id="import-file" type="file" accept="application/json,.json"
              className="block w-full text-sm file:mr-3 file:rounded-lg file:border-0 file:bg-slate-100 file:px-3 file:py-2 file:text-sm file:font-medium hover:file:bg-slate-200"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </Field>
          <Field label="Backup password" htmlFor="import-password">
            <Input id="import-password" type="password" autoComplete="off" value={importPw}
              onChange={(e) => setImportPw(e.target.value)} />
          </Field>
          <p className="text-xs text-slate-500">
            Restoring replaces the current (unapplied) configuration. Review and apply it afterwards.
          </p>
          <Button type="submit" icon={<Upload className="size-4" />} loading={doImport.isPending}
            disabled={!file || !importPw}>
            Restore
          </Button>
        </form>
      </div>
    </Card>
  );
}

function RevisionsCard() {
  const revisions = useRevisions();
  const [target, setTarget] = useState<Revision | null>(null);
  const restore = useConfigMutation((id: number) =>
    api<{ message: string }>(`/config/revisions/${id}/restore`, { method: "POST" }),
  );
  return (
    <Card title={<span className="flex items-center gap-2"><History className="size-4" /> Configuration history</span>}
      bodyClassName="p-0">
      {restore.isSuccess && <div className="p-4 pb-0"><Alert tone="success">{restore.data.message}</Alert></div>}
      {revisions.data?.length === 0 ? (
        <p className="p-4 text-sm text-slate-500">No configuration has been applied yet.</p>
      ) : (
        <Table head={["#", "Date", "By", "Result", ""]}>
          {revisions.data?.map((r) => {
            const st = REVISION_STATE[r.state];
            return (
              <tr key={r.id}>
                <td className="px-4 py-2 tabular-nums">{r.id}</td>
                <td className="whitespace-nowrap px-4 py-2">{formatDateTime(r.created_at)}</td>
                <td className="px-4 py-2">{r.created_by}</td>
                <td className="px-4 py-2" title={r.message}><Badge tone={st.tone}>{st.label}</Badge></td>
                <td className="px-4 py-2 text-right">
                  <Button size="sm" variant="ghost" icon={<RotateCcw className="size-4" />} onClick={() => setTarget(r)}>
                    Load
                  </Button>
                </td>
              </tr>
            );
          })}
        </Table>
      )}
      <ConfirmDialog
        open={target !== null}
        title={`Load configuration #${target?.id ?? ""}`}
        message="This replaces the current unapplied configuration with this version. It becomes active only after you apply it."
        confirmLabel="Load"
        busy={restore.isPending}
        onConfirm={() => target && restore.mutate(target.id, { onSuccess: () => setTarget(null) })}
        onCancel={() => setTarget(null)}
      />
    </Card>
  );
}

function PreviewCard() {
  const [open, setOpen] = useState(false);
  const preview = usePreview(open);
  return (
    <Card className="mt-6"
      title={<span className="flex items-center gap-2"><FileCode className="size-4" /> Generated hostapd configuration</span>}
      actions={<Button size="sm" onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"}</Button>}>
      {!open ? (
        <p className="text-sm text-slate-600">
          Technical view of the configuration files generated from the current settings (passwords masked).
        </p>
      ) : preview.isPending ? <Spinner /> : preview.isError ? <Alert tone="danger">{errorMessage(preview.error)}</Alert> : (
        <div className="space-y-4">
          {preview.data.length === 0 && <p className="text-sm text-slate-500">No radio has enabled networks.</p>}
          {preview.data.map((p) => (
            <div key={p.radio_id}>
              <p className="mb-1 text-sm font-medium">{p.ifname} · {p.radio_id}</p>
              {p.error ? <Alert tone="danger">{p.error}</Alert> : (
                <pre className="max-h-96 overflow-auto rounded-lg bg-slate-900 p-3 text-xs text-slate-100">{p.config}</pre>
              )}
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

function AuditCard() {
  const audit = useAudit();
  return (
    <Card className="mt-6" title="Audit log" bodyClassName="p-0">
      {audit.isPending ? <Spinner /> : audit.isError ? <div className="p-4"><Alert tone="danger">{errorMessage(audit.error)}</Alert></div> : (
        <div className="max-h-[32rem] overflow-y-auto">
          <Table head={["Time", "User", "Action", "Target", "Result", "From"]}>
            {audit.data.map((e) => (
              <tr key={e.id}>
                <td className="whitespace-nowrap px-4 py-2">{formatDateTime(e.ts)}</td>
                <td className="px-4 py-2">{e.username || "–"}</td>
                <td className="px-4 py-2 font-mono text-xs">{e.action}</td>
                <td className="max-w-48 truncate px-4 py-2" title={e.target}>{e.target || "–"}</td>
                <td className="px-4 py-2">
                  <Badge tone={e.result === "ok" ? "success" : e.result === "locked" ? "warning" : "danger"}>{e.result}</Badge>
                </td>
                <td className="px-4 py-2 font-mono text-xs">{e.client_ip}</td>
              </tr>
            ))}
          </Table>
        </div>
      )}
    </Card>
  );
}
