import { FlaskConical } from "lucide-react";

/** Permanent marker for mock mode: simulated hardware, no real system changes (spec §11). */
export function SimulationBanner() {
  return (
    <div
      role="note"
      className="flex items-center justify-center gap-2 bg-amber-400 px-4 py-1.5 text-center text-sm font-semibold text-amber-950"
    >
      <FlaskConical className="size-4 shrink-0" aria-hidden />
      SIMULATION MODE: simulated WiFi hardware, no real system changes
    </div>
  );
}
