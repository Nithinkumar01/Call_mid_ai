import { useAuth } from "../auth/AuthContext";
import { ROLE_LABELS } from "../types/auth";
import { formatDateTime } from "../utils/format";
import { DashboardPage } from "./analytics/DashboardPage";

const SCOPE_TEXT: Record<string, string> = {
  platform: "the whole platform",
  organization: "your whole organization",
  team: "your team",
  own: "your own records",
};

export function HomePage() {
  const { user, can } = useAuth();
  if (!user) return null;
  const subscription = user.subscription;
  const seats = subscription?.limits.seats;

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold">Welcome, {user.full_name.split(" ")[0]}</h1>
        <p className="mt-1 text-sm text-slate-600">
          You are signed in as {user.roles.map((r) => ROLE_LABELS[r] ?? r).join(", ")} and can see
          data for {SCOPE_TEXT[user.data_scope]}.
        </p>
      </header>

      <div className="grid gap-4 md:grid-cols-2">
        {user.organization && (
          <section className="rounded-xl border border-slate-200 bg-white p-5">
            <h2 className="text-sm font-medium text-slate-500">Organization</h2>
            <p className="mt-1 text-lg font-semibold">{user.organization.name}</p>
            <p className="text-sm text-slate-600">Time zone: {user.organization.timezone}</p>
          </section>
        )}
        {subscription && (
          <section className="rounded-xl border border-slate-200 bg-white p-5">
            <h2 className="text-sm font-medium text-slate-500">Plan</h2>
            <p className="mt-1 text-lg font-semibold">{subscription.plan_name}</p>
            <p className="text-sm text-slate-600">
              {subscription.status === "trialing" && subscription.trial_ends_at
                ? `Trial ends ${formatDateTime(subscription.trial_ends_at)}`
                : `Status: ${subscription.status}`}
              {seats != null && ` · ${seats} seats`}
            </p>
          </section>
        )}
      </div>

      {can("analytics:read") && <DashboardPage />}
    </div>
  );
}
