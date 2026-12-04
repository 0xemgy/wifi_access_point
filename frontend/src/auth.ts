import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { api, ApiError, setCsrfToken, setUnauthorizedHandler } from "./api/client";
import { keys } from "./api/queries";
import type { SessionInfo } from "./api/types";

async function fetchSession(): Promise<SessionInfo | null> {
  try {
    const session = await api<SessionInfo>("/auth/session");
    setCsrfToken(session.csrf_token);
    return session;
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      setCsrfToken(null);
      return null;
    }
    throw error;
  }
}

export function useSession() {
  const qc = useQueryClient();
  useEffect(() => {
    setUnauthorizedHandler(() => {
      setCsrfToken(null);
      qc.setQueryData(keys.session, null);
    });
    return () => setUnauthorizedHandler(null);
  }, [qc]);
  return useQuery({ queryKey: keys.session, queryFn: fetchSession, staleTime: 60_000, retry: false });
}

function useStoreSession() {
  const qc = useQueryClient();
  return (session: SessionInfo) => {
    setCsrfToken(session.csrf_token);
    qc.setQueryData(keys.session, session);
  };
}

export function useLogin() {
  const store = useStoreSession();
  return useMutation({
    mutationFn: (body: { username: string; password: string }) =>
      api<SessionInfo>("/auth/login", { method: "POST", body }),
    onSuccess: store,
  });
}

export function useChangePassword() {
  const store = useStoreSession();
  return useMutation({
    mutationFn: (body: { current_password: string; new_password: string }) =>
      api<SessionInfo>("/auth/password", { method: "POST", body }),
    onSuccess: store,
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api<void>("/auth/logout", { method: "POST" }),
    onSettled: () => {
      setCsrfToken(null);
      // Not qc.clear(): that would also drop the session query the mounted App observes, so the
      // null below would land in a new query nobody watches and the app would stay "logged in".
      qc.setQueryData(keys.session, null);
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== keys.session[0] });
    },
  });
}
