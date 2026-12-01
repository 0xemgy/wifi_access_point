import { KeyRound } from "lucide-react";

import type { SessionInfo } from "../api/types";
import { useLogout } from "../auth";
import { PasswordForm } from "../components/PasswordForm";
import { SimulationBanner } from "../components/SimulationBanner";
import { Alert, Button } from "../components/ui";

export function ForcePasswordChangePage({ session }: { session: SessionInfo }) {
  const logout = useLogout();
  return (
    <div className="min-h-screen">
      {session.mode === "mock" && <SimulationBanner />}
      <div className="mx-auto max-w-md p-4 pt-12">
        <div className="mb-4 flex items-center gap-2">
          <KeyRound className="size-6 text-sky-700" aria-hidden />
          <h1 className="text-2xl font-semibold tracking-tight">Set a new password</h1>
        </div>
        <div className="space-y-4 rounded-2xl bg-white p-6 shadow-sm ring-1 ring-slate-200">
          <Alert tone="info">
            You are using an initial password. Choose a personal password before continuing.
          </Alert>
          <PasswordForm />
          <Button variant="ghost" onClick={() => logout.mutate()}>
            Log out
          </Button>
        </div>
      </div>
    </div>
  );
}
