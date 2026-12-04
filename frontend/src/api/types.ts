// Types mirroring the backend API (backend/wap/api). Passphrases are write-only and never appear here.

export type Band = "2g" | "5g";
/** Bands a radio can report; 6 GHz is shown but cannot be configured. */
export type CapBand = Band | "6g";
export type Security = "wpa2" | "wpa2_wpa3" | "wpa3";
export type RadioState = "active" | "off" | "starting" | "dfs_wait" | "failed" | "missing";
export type WifiOverall = "active" | "partial" | "starting" | "unavailable" | "off";
export type ApplyPhase = "idle" | "validating" | "applying" | "rolling_back";
export type ApplyResult = "none" | "success" | "validation_failed" | "failed" | "rolled_back" | "rollback_failed";

export interface SessionInfo {
  username: string;
  csrf_token: string;
  must_change_password: boolean;
  expires_at: string;
  idle_timeout_minutes: number;
  mode: "mock" | "linux";
}

export interface SessionListItem {
  id: string;
  created_at: string;
  last_seen_at: string;
  client_ip: string;
  user_agent: string;
  current: boolean;
}

export interface Issue {
  severity: "error" | "warning";
  code: string;
  path: string;
  message: string;
}

export interface BandCaps {
  band: CapBand;
  widths: number[];
  standards: string[];
  usable_channel_count: number;
}

export interface Capabilities {
  phy: string;
  model: string;
  driver: string;
  ap_supported: boolean;
  max_ap_interfaces: number;
  bands: BandCaps[];
  acs_supported: boolean;
  dfs_supported: boolean;
  wpa3_supported: boolean;
  tx_power_settable: boolean;
  tx_power_min_dbm: number;
  tx_power_max_dbm: number;
}

export interface Radio {
  id: string;
  name: string;
  position: number;
  ifname: string;
  enabled: boolean;
  band: Band;
  channel: number;
  width: number;
  tx_power_dbm: number | null;
  present: boolean;
  capabilities: Capabilities | null;
  limitations: string[];
  runtime: { state: RadioState; channel: number | null; message: string };
  network_count: number;
  enabled_network_count: number;
}

export interface Channel {
  number: number;
  freq_mhz: number;
  max_power_dbm: number;
  usable: boolean;
  dfs: boolean;
  reason: string;
  widths: number[];
}

export interface Network {
  id: string;
  ssid: string;
  enabled: boolean;
  security: Security;
  hidden: boolean;
  radio_id: string;
  uplink_id: string;
  position: number;
  passphrase_set: boolean;
  created_at: string;
  updated_at: string;
  status: "active" | "inactive" | "not_active" | "not_applied";
  client_count: number;
}

export interface Uplink {
  id: string;
  label: string;
  present: boolean;
  up: boolean;
  mac: string;
  addresses: string[];
  is_management: boolean;
  bridge: string;
  network_count: number;
}

export interface Client {
  mac: string;
  network_id: string;
  ssid: string;
  radio_id: string;
  radio_name: string;
  ifname: string;
  uplink: string;
  uplink_label: string;
  connected_seconds: number;
  signal_dbm: number | null;
  rx_bytes: number;
  tx_bytes: number;
  ip: string | null;
}

export interface ApplyStatus {
  phase: ApplyPhase;
  last_result: ApplyResult;
  message: string;
  revision_id: number | null;
  started_at: string | null;
  finished_at: string | null;
  issues: Issue[];
}

export interface WifiState {
  state: WifiOverall;
  radios: Record<string, RadioState>;
}

export interface ConfigState extends ApplyStatus {
  wifi: WifiState;
}

export interface Change {
  kind: "radio" | "network";
  id: string;
  label: string;
  change: "added" | "modified" | "removed";
  fields: string[];
}

export interface ChangesResponse {
  changes: Change[];
  issues: Issue[];
  can_apply: boolean;
  has_applied_revision: boolean;
}

export interface Status {
  mode: "mock" | "linux";
  simulated: boolean;
  version: string;
  wifi: WifiState;
  apply: ApplyStatus;
  unapplied_changes: number;
  networks: { total: number; enabled: number; active: number };
  clients: number;
  radios: { id: string; name: string; state: RadioState; channel: number | null; message: string }[];
  uplinks: { id: string; up: boolean; is_management: boolean }[];
  system: { hostname: string; uptime_seconds: number } | null;
}

export interface SystemInfo {
  hostname: string;
  os_name: string;
  kernel: string;
  hostapd_version: string;
  uptime_seconds: number;
  simulated: boolean;
  mode: string;
  app_version: string;
  python_version: string;
  wifi_hardware: { id: string; phy: string; model: string; driver: string }[];
}

export interface InterfaceInfo {
  name: string;
  kind: string;
  mac: string;
  up: boolean;
  addresses: string[];
  master: string | null;
}

export interface ServiceInfo {
  name: string;
  state: "running" | "stopped" | "failed" | "unknown";
  detail: string;
}

export interface Regulatory {
  country: string;
  dfs_region: string;
  source: string;
  configured_country: string | null;
  note: string;
  changeable_here: boolean;
}

export interface Revision {
  id: number;
  created_at: string;
  created_by: string;
  state: "pending" | "applied" | "failed" | "rolled_back";
  message: string;
  network_count: number;
}

export interface AuditEvent {
  id: number;
  ts: string;
  username: string;
  action: string;
  target: string;
  result: string;
  client_ip: string;
  details: Record<string, unknown>;
}

export interface PreviewItem {
  radio_id: string;
  ifname: string;
  config: string | null;
  error: string | null;
}
