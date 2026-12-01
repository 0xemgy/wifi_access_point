import { useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";

import { api } from "./client";
import type {
  AuditEvent,
  Channel,
  Client,
  ChangesResponse,
  ConfigState,
  InterfaceInfo,
  Network,
  PreviewItem,
  Radio,
  Regulatory,
  Revision,
  ServiceInfo,
  SessionListItem,
  Status,
  SystemInfo,
  Uplink,
} from "./types";

export const keys = {
  session: ["session"] as const,
  health: ["health"] as const,
  status: ["status"] as const,
  radios: ["radios"] as const,
  channels: (radioId: string, band: string) => ["channels", radioId, band] as const,
  networks: ["networks"] as const,
  uplinks: ["uplinks"] as const,
  clients: (network: string, radio: string) => ["clients", network, radio] as const,
  changes: ["changes"] as const,
  configState: ["config-state"] as const,
  systemInfo: ["system-info"] as const,
  interfaces: ["interfaces"] as const,
  services: ["services"] as const,
  regulatory: ["regulatory"] as const,
  revisions: ["revisions"] as const,
  audit: ["audit"] as const,
  sessions: ["sessions"] as const,
  preview: ["preview"] as const,
};

/** Everything that depends on the WiFi working copy or the running configuration. */
export const CONFIG_KEYS: QueryKey[] = [
  keys.changes,
  keys.networks,
  keys.radios,
  keys.uplinks,
  keys.status,
  keys.configState,
  keys.preview,
  ["channels"],
  ["clients"],
];

export const useHealth = () =>
  useQuery({ queryKey: keys.health, queryFn: () => api<{ ok: boolean; simulated: boolean }>("/healthz") });

export const useStatus = () =>
  useQuery({ queryKey: keys.status, queryFn: () => api<Status>("/status"), refetchInterval: 5000 });

export const useRadios = () => useQuery({ queryKey: keys.radios, queryFn: () => api<Radio[]>("/radios") });

export const useChannels = (radioId: string, band: string, enabled = true) =>
  useQuery({
    queryKey: keys.channels(radioId, band),
    queryFn: () => api<Channel[]>(`/radios/${encodeURIComponent(radioId)}/channels?band=${band}`),
    enabled,
  });

export const useNetworks = () =>
  useQuery({ queryKey: keys.networks, queryFn: () => api<Network[]>("/networks"), refetchInterval: 10000 });

export const useUplinks = () => useQuery({ queryKey: keys.uplinks, queryFn: () => api<Uplink[]>("/uplinks") });

export const useClients = (network: string, radio: string) =>
  useQuery({
    queryKey: keys.clients(network, radio),
    queryFn: () => {
      const params = new URLSearchParams();
      if (network) params.set("network", network);
      if (radio) params.set("radio", radio);
      const qs = params.toString();
      return api<Client[]>(`/clients${qs ? `?${qs}` : ""}`);
    },
    refetchInterval: 5000,
  });

export const useChanges = () =>
  useQuery({ queryKey: keys.changes, queryFn: () => api<ChangesResponse>("/config/changes") });

export const useConfigState = () =>
  useQuery({
    queryKey: keys.configState,
    queryFn: () => api<ConfigState>("/config/state"),
    refetchInterval: (query) => (query.state.data && query.state.data.phase !== "idle" ? 1000 : 5000),
  });

export const useSystemInfo = () =>
  useQuery({ queryKey: keys.systemInfo, queryFn: () => api<SystemInfo>("/system/info") });
export const useInterfaces = () =>
  useQuery({ queryKey: keys.interfaces, queryFn: () => api<InterfaceInfo[]>("/system/interfaces") });
export const useServices = () =>
  useQuery({ queryKey: keys.services, queryFn: () => api<ServiceInfo[]>("/system/services") });
export const useRegulatory = () =>
  useQuery({ queryKey: keys.regulatory, queryFn: () => api<Regulatory>("/system/regulatory") });
export const useRevisions = () =>
  useQuery({ queryKey: keys.revisions, queryFn: () => api<Revision[]>("/config/revisions") });
export const useAudit = () =>
  useQuery({ queryKey: keys.audit, queryFn: () => api<AuditEvent[]>("/audit?limit=200") });
export const useSessions = () =>
  useQuery({ queryKey: keys.sessions, queryFn: () => api<SessionListItem[]>("/auth/sessions") });
export const usePreview = (enabled: boolean) =>
  useQuery({ queryKey: keys.preview, queryFn: () => api<PreviewItem[]>("/config/preview"), enabled });

/** Mutation that refreshes all configuration-dependent data afterwards. */
export function useConfigMutation<TVars, TResult = unknown>(fn: (vars: TVars) => Promise<TResult>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => Promise.all(CONFIG_KEYS.map((queryKey) => qc.invalidateQueries({ queryKey }))),
  });
}
