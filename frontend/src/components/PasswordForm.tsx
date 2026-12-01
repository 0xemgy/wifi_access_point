import { useState, type FormEvent } from "react";

import { errorMessage } from "../api/client";
import { useChangePassword } from "../auth";
import { Alert, Button, Field, Input } from "./ui";

export const MIN_ADMIN_PASSWORD = 10;

export function PasswordForm({ onDone }: { onDone?: () => void }) {
  const change = useChangePassword();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setDone(false);
    if (next.length < MIN_ADMIN_PASSWORD) {
      setLocalError(`The new password must be at least ${MIN_ADMIN_PASSWORD} characters long.`);
      return;
    }
    if (next !== repeat) {
      setLocalError("The new passwords do not match.");
      return;
    }
    setLocalError(null);
    change.mutate(
      { current_password: current, new_password: next },
      {
        onSuccess: () => {
          setCurrent("");
          setNext("");
          setRepeat("");
          setDone(true);
          onDone?.();
        },
      },
    );
  };

  const error = localError ?? (change.isError ? errorMessage(change.error) : null);
  return (
    <form onSubmit={submit} className="max-w-md space-y-4">
      {error && <Alert tone="danger">{error}</Alert>}
      {done && <Alert tone="success">Password changed. All other sessions were signed out.</Alert>}
      <Field label="Current password" htmlFor="current-password">
        <Input id="current-password" type="password" autoComplete="current-password" value={current} required
          onChange={(e) => setCurrent(e.target.value)} />
      </Field>
      <Field label="New password" htmlFor="new-password" hint={`At least ${MIN_ADMIN_PASSWORD} characters.`}>
        <Input id="new-password" type="password" autoComplete="new-password" value={next} required
          onChange={(e) => setNext(e.target.value)} />
      </Field>
      <Field label="Repeat new password" htmlFor="repeat-password">
        <Input id="repeat-password" type="password" autoComplete="new-password" value={repeat} required
          onChange={(e) => setRepeat(e.target.value)} />
      </Field>
      <Button type="submit" variant="primary" loading={change.isPending}>
        Change password
      </Button>
    </form>
  );
}
