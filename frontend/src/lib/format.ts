import type { ApplyStatus, Band, RadioState, Security, WifiOverall } from "../api/types";

export function bandLabel(band: Band | string): string {
  return ({ "2g": "2.4 GHz", "5g": "5 GHz", "6g": "6 GHz" } as Record<string, string>)[band] ?? band;
}

export function securityLabel(security: Security): string {
  return { wpa2: "WPA2-Personal", wpa2_wpa3: "WPA2/WPA3 (transition)", wpa3: "WPA3-Personal" }[security];
}

export function channelLabel(channel: number): string {
  return channel === 0 ? "Automatic" : `Channel ${channel}`;
}

export function formatDuration(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const days = Math.floor(s / 86400);
  const hours = Math.floor((s % 86400) / 3600);
  const minutes = Math.floor((s % 3600) / 60);
  if (days > 0) return `${days} d ${hours} h`;
  if (hours > 0) return `${hours} h ${minutes} min`;
  if (minutes > 0) return `${minutes} min`;
  return `${s} s`;
}

export function formatBytes(bytes: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 && unit > 0 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  // Backend timestamps are naive UTC.
  const date = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

/** 0-4 bars from RSSI in dBm. */
export function signalBars(dbm: number | null): number {
  if (dbm === null) return 0;
  if (dbm >= -55) return 4;
  if (dbm >= -65) return 3;
  if (dbm >= -75) return 2;
  if (dbm >= -85) return 1;
  return 0;
}

export type Tone = "success" | "warning" | "danger" | "info" | "neutral";

export const RADIO_STATE: Record<RadioState, { label: string; tone: Tone }> = {
  active: { label: "Active", tone: "success" },
  off: { label: "Off", tone: "neutral" },
  starting: { label: "Starting", tone: "info" },
  dfs_wait: { label: "Radar check", tone: "info" },
  failed: { label: "Failed", tone: "danger" },
  missing: { label: "Not found", tone: "danger" },
};

export const WIFI_STATE: Record<WifiOverall, { label: string; tone: Tone }> = {
  active: { label: "WiFi active", tone: "success" },
  partial: { label: "WiFi partially active", tone: "warning" },
  starting: { label: "WiFi starting (radar check)", tone: "info" },
  unavailable: { label: "WiFi unavailable", tone: "danger" },
  off: { label: "WiFi off", tone: "neutral" },
};

/** Maps the apply workflow to the states required by the specification (§10). */
export function applyStateLabel(apply: ApplyStatus): { label: string; tone: Tone } | null {
  switch (apply.phase) {
    case "validating":
      return { label: "Configuration being validated", tone: "info" };
    case "applying":
      return { label: "Configuration being applied", tone: "info" };
    case "rolling_back":
      return { label: "Rolling back to the last working configuration", tone: "warning" };
    default:
      break;
  }
  switch (apply.last_result) {
    case "success":
      return { label: "Configuration applied", tone: "success" };
    case "rolled_back":
      return { label: "Rollback performed", tone: "warning" };
    case "failed":
    case "rollback_failed":
      return { label: "Error applying configuration", tone: "danger" };
    case "validation_failed":
      return { label: "Configuration invalid, not applied", tone: "danger" };
    default:
      return null;
  }
}

export function fieldLabel(field: string): string {
  return (
    {
      ssid: "SSID",
      enabled: "enabled",
      security: "security",
      hidden: "hidden",
      radio_id: "radio",
      uplink_id: "network connection",
      position: "order",
      passphrase: "password",
      band: "band",
      channel: "channel",
      width: "channel width",
      tx_power_dbm: "transmit power",
    }[field] ?? field
  );
}
