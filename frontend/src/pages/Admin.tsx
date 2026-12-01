import { LogOut, MonitorSmartphone } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";

import { api, errorMessage } from "../api/client";
import { keys, useSessions } from "../api/queries";
import type { SessionInfo } from "../api/types";
import { useLogout } from "../auth";
import { PasswordForm } from "../components/PasswordForm";
import { Alert, Badge, Button, Card, KeyValue, PageHeader, Spinner } from "../components/ui";
import { formatDateTime } from "../lib/format";
import { useMutation } from "@tanstack/react-query";

export function AdminPage({ session }: { session: SessionInfo }) {
  const sessions = useSessions();
  const logout = useLogout();
  const qc = useQueryClient();
  const revoke = useMutation({
    mutationFn: (id: string) => api<void>(`/auth/sessions/${encodeURIComponent(id)}`, { method: "DELETE" }),
    onSettled: () => qc.invalidateQueries({ queryKey: keys.sessions }),
  });

  return (
    <>
      <PageHeader title="Administration" description="Your account and active sign-ins." />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Account" actions={
          <Button size="sm" icon={<LogOut className="size-4" />} onClick={() => logout.mutate()}>Log out</Button>
        }>
          <KeyValue items={[
            ["Username", session.username],
            ["Session ends", `${formatDateTime(session.expires_at)} (after ${session.idle_timeout_minutes} min inactivity)`],
          ]} />
        </Card>
        <Card title="Change password">
          <PasswordForm />
        </Card>
        <Card title={<span className="flex items-center gap-2"><MonitorSmartphone className="size-4" /> Active sessions</span>}
          className="lg:col-span-2" bodyClassName="p-0">
          {revoke.isError && <div className="p-4"><Alert tone="danger">{errorMessage(revoke.error)}</Alert></div>}
          {sessions.isPending ? <Spinner /> : (
            <ul className="divide-y divide-slate-100">
              {sessions.data?.map((s) => (
                <li key={s.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm">
                  <div className="min-w-0">
                    <p className="font-medium">
                      {s.client_ip || "unknown address"} {s.current && <Badge tone="info">this session</Badge>}
                    </p>
                    <p className="truncate text-xs text-slate-500" title={s.user_agent}>
                      Signed in {formatDateTime(s.created_at)} · last active {formatDateTime(s.last_seen_at)}
                    </p>
                  </div>
                  {!s.current && (
                    <Button size="sm" variant="ghost" className="text-red-700" loading={revoke.isPending && revoke.variables === s.id}
                      onClick={() => revoke.mutate(s.id)}>
                      Sign out
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}
