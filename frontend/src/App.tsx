import { Navigate, Route, Routes } from "react-router";

import { errorMessage } from "./api/client";
import { useSession } from "./auth";
import { Layout } from "./components/Layout";
import { Alert, Spinner } from "./components/ui";
import { AdminPage } from "./pages/Admin";
import { ClientsPage } from "./pages/Clients";
import { DashboardPage } from "./pages/Dashboard";
import { ForcePasswordChangePage } from "./pages/ForcePasswordChange";
import { LoginPage } from "./pages/Login";
import { NetworksPage } from "./pages/Networks";
import { RadiosPage } from "./pages/Radios";
import { SystemPage } from "./pages/System";

export function App() {
  const session = useSession();

  if (session.isPending) return <Spinner />;
  if (session.isError) {
    return (
      <div className="mx-auto max-w-md p-6">
        <Alert tone="danger" title="The access point cannot be reached">{errorMessage(session.error)}</Alert>
      </div>
    );
  }
  if (!session.data) return <LoginPage />;
  if (session.data.must_change_password) return <ForcePasswordChangePage session={session.data} />;

  return (
    <Routes>
      <Route element={<Layout session={session.data} />}>
        <Route index element={<DashboardPage />} />
        <Route path="networks" element={<NetworksPage />} />
        <Route path="radios" element={<RadiosPage />} />
        <Route path="clients" element={<ClientsPage />} />
        <Route path="system" element={<SystemPage />} />
        <Route path="admin" element={<AdminPage session={session.data} />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
