import { Wifi } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ApiError, errorMessage } from "../api/client";
import { useHealth } from "../api/queries";
import { useLogin } from "../auth";
import { SimulationBanner } from "../components/SimulationBanner";
import { Alert, Button, Field, Input } from "../components/ui";

export function LoginPage() {
  const health = useHealth();
  const login = useLogin();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");

  const submit = (e: FormEvent) => {
    e.preventDefault();
    login.mutate({ username, password });
  };

  const error = login.error;
  let message: string | null = null;
  if (error instanceof ApiError && error.code === "login_locked") {
    const minutes = Math.ceil((error.retryAfter ?? 60) / 60);
    message = `Too many failed attempts. Try again in about ${minutes} minute${minutes === 1 ? "" : "s"}.`;
  } else if (error) {
    message = errorMessage(error);
  }

  return (
    <div className="flex min-h-screen flex-col">
      {health.data?.simulated && <SimulationBanner />}
      <div className="flex flex-1 items-center justify-center p-4">
        <div className="w-full max-w-sm">
          <div className="mb-6 flex flex-col items-center gap-2 text-center">
            <span className="rounded-2xl bg-sky-700 p-3 text-white shadow">
              <Wifi className="size-7" aria-hidden />
            </span>
            <h1 className="text-2xl font-semibold tracking-tight">WiFi Access Point</h1>
            <p className="text-sm text-slate-600">Sign in to manage the access point.</p>
          </div>
          <form onSubmit={submit} className="space-y-4 rounded-2xl bg-white p-6 shadow-sm ring-1 ring-slate-200">
            {message && <Alert tone="danger">{message}</Alert>}
            <Field label="Username" htmlFor="username">
              <Input id="username" autoComplete="username" value={username} required
                onChange={(e) => setUsername(e.target.value)} />
            </Field>
            <Field label="Password" htmlFor="password">
              <Input id="password" type="password" autoComplete="current-password" value={password} required
                onChange={(e) => setPassword(e.target.value)} />
            </Field>
            <Button type="submit" variant="primary" className="w-full" loading={login.isPending}>
              Sign in
            </Button>
          </form>
        </div>
      </div>
    </div>
  );
}
