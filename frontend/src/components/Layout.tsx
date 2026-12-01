import {
  LayoutDashboard,
  LogOut,
  Menu,
  RadioTower,
  Server,
  Smartphone,
  UserCog,
  Wifi,
  X,
} from "lucide-react";
import { useState } from "react";
import { NavLink, Outlet } from "react-router";

import { useStatus } from "../api/queries";
import type { SessionInfo } from "../api/types";
import { useLogout } from "../auth";
import { WIFI_STATE } from "../lib/format";
import { PendingChanges } from "./PendingChanges";
import { SimulationBanner } from "./SimulationBanner";
import { Badge, cx } from "./ui";

export const NAV = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/networks", label: "WiFi Networks", icon: Wifi },
  { to: "/radios", label: "Radios", icon: RadioTower },
  { to: "/clients", label: "Connected Clients", icon: Smartphone },
  { to: "/system", label: "System", icon: Server },
  { to: "/admin", label: "Administration", icon: UserCog },
];

function Navigation({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className="space-y-1">
      {NAV.map(({ to, label, icon: Icon }) => (
        <NavLink
          key={to}
          to={to}
          end={to === "/"}
          onClick={onNavigate}
          className={({ isActive }) =>
            cx(
              "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
              isActive ? "bg-sky-700 text-white" : "text-slate-300 hover:bg-slate-800 hover:text-white",
            )
          }
        >
          <Icon className="size-5 shrink-0" aria-hidden />
          {label}
        </NavLink>
      ))}
    </nav>
  );
}

function Brand() {
  return (
    <div className="flex items-center gap-2 px-3 text-white">
      <Wifi className="size-6 text-sky-400" aria-hidden />
      <span className="text-lg font-semibold tracking-tight">Access Point</span>
    </div>
  );
}

export function Layout({ session }: { session: SessionInfo }) {
  const [menuOpen, setMenuOpen] = useState(false);
  const status = useStatus();
  const logout = useLogout();
  const wifi = status.data ? WIFI_STATE[status.data.wifi.state] : null;

  return (
    <div className="min-h-screen">
      {session.mode === "mock" && <SimulationBanner />}
      <div className="flex">
        {/* desktop sidebar */}
        <div className="hidden w-60 shrink-0 bg-slate-900 lg:block">
          <aside className="sticky top-0 flex h-screen flex-col gap-6 py-5">
            <Brand />
            <div className="px-3">
              <Navigation />
            </div>
          </aside>
        </div>

        {/* mobile drawer */}
        {menuOpen && (
          <div className="fixed inset-0 z-40 lg:hidden">
            <div className="absolute inset-0 bg-slate-900/50" onClick={() => setMenuOpen(false)} aria-hidden />
            <aside className="relative flex h-full w-64 flex-col gap-6 bg-slate-900 py-5">
              <div className="flex items-center justify-between pr-3">
                <Brand />
                <button type="button" className="rounded p-1 text-slate-300" onClick={() => setMenuOpen(false)}
                  aria-label="Close menu">
                  <X className="size-5" />
                </button>
              </div>
              <div className="px-3">
                <Navigation onNavigate={() => setMenuOpen(false)} />
              </div>
            </aside>
          </div>
        )}

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-3 sm:px-6">
            <div className="flex items-center gap-3">
              <button type="button" className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100 lg:hidden"
                onClick={() => setMenuOpen(true)} aria-label="Open menu">
                <Menu className="size-5" />
              </button>
              {wifi && (
                <Badge tone={wifi.tone} dot>
                  {wifi.label}
                </Badge>
              )}
              {session.mode === "mock" && <Badge tone="warning">Simulated</Badge>}
            </div>
            <div className="flex items-center gap-3 text-sm">
              <span className="hidden text-slate-600 sm:inline">
                Signed in as <span className="font-medium text-slate-900">{session.username}</span>
              </span>
              <button
                type="button"
                onClick={() => logout.mutate()}
                className="inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 text-slate-700 hover:bg-slate-100"
              >
                <LogOut className="size-4" aria-hidden /> Log out
              </button>
            </div>
          </header>
          <PendingChanges />
          <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6">
            <Outlet />
          </main>
        </div>
      </div>
    </div>
  );
}
