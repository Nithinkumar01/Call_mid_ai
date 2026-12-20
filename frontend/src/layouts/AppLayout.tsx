import { useState } from "react";
import { NavLink, Outlet } from "react-router";

import { useAuth } from "../auth/AuthContext";
import { useOrgLogo } from "../hooks/useOrgLogo";
import { ROLE_LABELS } from "../types/auth";
import { NotificationBell } from "./NotificationBell";

interface NavItem {
  to: string;
  label: string;
  permission?: string;
}

// Only screens that exist are listed; later phases add theirs here.
const NAV: NavItem[] = [
  { to: "/", label: "Home" },
  { to: "/calls", label: "Calls", permission: "calls:read" },
  { to: "/notifications", label: "Notifications", permission: "notifications:read" },
  { to: "/qa/reviews", label: "QA reviews", permission: "evaluations:read" },
  { to: "/qa/scorecards", label: "QA scorecards", permission: "qa_templates:read" },
  { to: "/reports", label: "Reports", permission: "reports:export" },
  { to: "/platform/organizations", label: "Organizations", permission: "platform:organizations.manage" },
  { to: "/platform/ai", label: "AI settings", permission: "platform:config.manage" },
  { to: "/platform/jobs", label: "Processing jobs", permission: "platform:jobs.manage" },
  { to: "/users", label: "Employees", permission: "users:read" },
  { to: "/teams", label: "Teams", permission: "teams:read" },
  { to: "/branches", label: "Branches", permission: "branches:read" },
  { to: "/organization", label: "Organization settings", permission: "organization:update" },
  { to: "/subscription", label: "Subscription", permission: "subscription:read" },
  { to: "/account", label: "My account" },
  { to: "/status", label: "System status" },
];

export function AppLayout() {
  const { user, can, logout } = useAuth();
  const [signingOut, setSigningOut] = useState(false);
  const items = NAV.filter((item) => !item.permission || can(item.permission));
  const logo = useOrgLogo();

  async function onSignOut() {
    setSigningOut(true);
    await logout().catch(() => undefined); // signed out locally either way
  }

  return (
    <div className="flex min-h-screen bg-slate-50">
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-200 bg-white">
        <div className="border-b border-slate-200 px-5 py-4">
          {logo && (
            <img src={logo} alt="" className="mb-2 h-10 max-w-full object-contain object-left" />
          )}
          <p className="text-sm font-semibold tracking-wide text-indigo-600 uppercase">CallMind AI</p>
          <p className="mt-1 truncate text-sm text-slate-600">
            {user?.organization?.name ?? "Platform administration"}
          </p>
        </div>
        <nav aria-label="Main" className="flex-1 space-y-1 p-3">
          {items.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) =>
                `block rounded-md px-3 py-2 text-sm font-medium ${
                  isActive ? "bg-indigo-50 text-indigo-700" : "text-slate-700 hover:bg-slate-100"
                }`
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-slate-200 p-4 text-sm">
          <p className="truncate font-medium">{user?.full_name}</p>
          <p className="truncate text-slate-500">
            {user?.roles.map((r) => ROLE_LABELS[r] ?? r).join(", ")}
          </p>
          <button
            type="button"
            onClick={() => void onSignOut()}
            disabled={signingOut}
            className="mt-3 text-sm font-medium text-indigo-600 hover:underline disabled:opacity-50"
          >
            {signingOut ? "Signing out…" : "Sign out"}
          </button>
        </div>
      </aside>
      <div className="min-w-0 flex-1">
        {user?.organization && can("notifications:read") && (
          <div className="flex justify-end border-b border-slate-200 bg-white px-6 py-2">
            <NotificationBell />
          </div>
        )}
        <main className="mx-auto max-w-6xl px-6 py-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
