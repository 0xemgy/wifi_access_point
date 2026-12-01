import { useQueryClient } from "@tanstack/react-query";
import { Loader2, RotateCcw, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, errorMessage } from "../api/client";
import { CONFIG_KEYS, keys, useChanges, useConfigMutation, useConfigState } from "../api/queries";
import type { ApplyStatus, Change, Issue } from "../api/types";
import { applyStateLabel, fieldLabel } from "../lib/format";
import { Alert, Badge, Button, Modal, cx } from "./ui";

function describe(change: Change): string {
  const what = change.kind === "network" ? `Network "${change.label}"` : `Radio "${change.label}"`;
  if (change.change === "added") return change.kind === "radio" ? `${what}: initial settings` : `${what} added`;
  if (change.change === "removed") return `${what} removed`;
  return `${what}: ${change.fields.map(fieldLabel).join(", ")} changed`;
}

export function IssueList({ issues }: { issues: Issue[] }) {
  const errors = issues.filter((i) => i.severity === "error");
  const warnings = issues.filter((i) => i.severity === "warning");
  return (
    <div className="space-y-2">
      {errors.length > 0 && (
        <Alert tone="danger" title="Must be fixed before applying">
          <ul className="list-disc space-y-1 pl-4">
            {errors.map((i, n) => (
              <li key={n}>{i.message}</li>
            ))}
          </ul>
        </Alert>
      )}
      {warnings.length > 0 && (
        <Alert tone="warning" title="Warnings">
          <ul className="list-disc space-y-1 pl-4">
            {warnings.map((i, n) => (
              <li key={n}>{i.message}</li>
            ))}
          </ul>
        </Alert>
      )}
    </div>
  );
}

/** Sticky bar shown while the working copy differs from the running configuration, plus apply progress/results. */
export function PendingChanges() {
  const qc = useQueryClient();
  const changes = useChanges();
  const state = useConfigState();
  const [reviewOpen, setReviewOpen] = useState(false);
  const [result, setResult] = useState<ApplyStatus | null>(null);
  const wasBusy = useRef(false);

  const apply = useConfigMutation(() => api<ApplyStatus>("/config/apply", { method: "POST" }));
  const discard = useConfigMutation(() => api<{ message: string }>("/config/discard", { method: "POST" }));

  const phase = state.data?.phase ?? "idle";
  const busy = phase !== "idle" || apply.isPending;

  // When an apply finishes, show its result and refresh everything.
  useEffect(() => {
    if (busy) {
      wasBusy.current = true;
      return;
    }
    if (wasBusy.current && state.data) {
      wasBusy.current = false;
      setResult(state.data);
      CONFIG_KEYS.forEach((queryKey) => void qc.invalidateQueries({ queryKey }));
      void qc.invalidateQueries({ queryKey: keys.revisions });
      void qc.invalidateQueries({ queryKey: keys.audit });
    }
  }, [busy, state.data, qc]);

  const count = changes.data?.changes.length ?? 0;
  const canApply = changes.data?.can_apply ?? false;
  const resultLabel = result ? applyStateLabel(result) : null;

  const startApply = () => {
    setResult(null);
    setReviewOpen(false);
    apply.mutate(undefined, { onSettled: () => void qc.invalidateQueries({ queryKey: keys.configState }) });
  };

  return (
    <>
      {busy && (
        <div className="sticky top-0 z-30 flex items-center gap-3 bg-sky-800 px-4 py-2.5 text-sm text-white" role="status">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          {applyStateLabel({ ...(state.data as ApplyStatus), phase: phase === "idle" ? "validating" : phase })?.label}
          <span className="text-sky-200">WiFi clients may be disconnected briefly.</span>
        </div>
      )}

      {!busy && result && resultLabel && (
        <div className="px-4 pt-4 sm:px-6">
          <Alert tone={resultLabel.tone} title={resultLabel.label}>
            {result.last_result !== "success" && <p>{result.message}</p>}
            {result.last_result === "validation_failed" && <IssueList issues={result.issues} />}
            <button type="button" className="mt-1 text-xs underline" onClick={() => setResult(null)}>
              Dismiss
            </button>
          </Alert>
        </div>
      )}

      {!busy && count > 0 && (
        <div
          className={cx(
            "sticky top-0 z-30 flex flex-wrap items-center justify-between gap-3 border-b px-4 py-2.5 sm:px-6",
            canApply ? "border-sky-200 bg-sky-50" : "border-red-200 bg-red-50",
          )}
        >
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <Badge tone={canApply ? "info" : "danger"} dot>
              Configuration saved, not applied
            </Badge>
            <span className="text-slate-700">
              {count} unapplied change{count === 1 ? "" : "s"}
              {!canApply && " · contains errors"}
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" onClick={() => setReviewOpen(true)}>
              Review
            </Button>
            {changes.data?.has_applied_revision && (
              <Button size="sm" variant="ghost" icon={<RotateCcw className="size-4" />} loading={discard.isPending}
                onClick={() => discard.mutate(undefined)}>
                Discard
              </Button>
            )}
            <Button size="sm" variant="primary" icon={<Upload className="size-4" />} disabled={!canApply}
              onClick={startApply}>
              Apply
            </Button>
          </div>
        </div>
      )}

      {(apply.isError || discard.isError) && (
        <div className="px-4 pt-4 sm:px-6">
          <Alert tone="danger">{errorMessage(apply.error ?? discard.error)}</Alert>
        </div>
      )}

      <Modal
        open={reviewOpen}
        title="Review changes"
        onClose={() => setReviewOpen(false)}
        footer={
          <>
            <Button onClick={() => setReviewOpen(false)}>Close</Button>
            <Button variant="primary" disabled={!canApply} onClick={startApply} icon={<Upload className="size-4" />}>
              Apply now
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <ul className="space-y-1 text-sm text-slate-800">
            {changes.data?.changes.map((c) => (
              <li key={`${c.kind}-${c.id}`} className="flex gap-2">
                <span aria-hidden>•</span>
                {describe(c)}
              </li>
            ))}
          </ul>
          {changes.data && <IssueList issues={changes.data.issues} />}
          <p className="text-xs text-slate-500">
            Applying restarts the affected radios; connected devices reconnect after a few seconds. If the new
            configuration fails to start, the last working configuration is restored automatically.
          </p>
        </div>
      </Modal>
    </>
  );
}
