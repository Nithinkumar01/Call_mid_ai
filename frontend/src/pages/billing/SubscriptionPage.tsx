import { useQuery } from "@tanstack/react-query";

import { ErrorAlert } from "../../components/ui";
import { billingApi } from "../../services/billing";
import type { SubscriptionOverview } from "../../types/billing";
import { formatBytes, formatDateTime } from "../calls/format";
import { Meter, TableView } from "../analytics/charts";

const STATUS: Record<string, { label: string; tone: string }> = {
  trialing: { label: "Free trial", tone: "bg-sky-50 text-sky-800" },
  active: { label: "Active", tone: "bg-emerald-50 text-emerald-800" },
  past_due: { label: "Payment overdue", tone: "bg-amber-50 text-amber-900" },
  expired: { label: "Trial ended", tone: "bg-red-50 text-red-700" },
  cancelled: { label: "Cancelled", tone: "bg-red-50 text-red-700" },
};

function price(p: SubscriptionOverview["plans"][number]): string {
  if (p.price_monthly_minor == null) return "Price on request";
  const amount = new Intl.NumberFormat("en-IN", { style: "currency", currency: p.currency, maximumFractionDigits: 0 });
  return `${amount.format(p.price_monthly_minor / 100)} / month`;
}

function limit(value: number | null | undefined, unit: string): string {
  return value == null ? "Unlimited" : `${value.toLocaleString("en-IN")} ${unit}`;
}

/** BIL-03, BIL-04: the organization's plan, billing period, limits and usage. */
export function SubscriptionPage() {
  const data = useQuery({ queryKey: ["subscription"], queryFn: () => billingApi.subscription() });
  if (data.isPending) return <p className="text-sm text-slate-500">Loading subscription…</p>;
  if (!data.data) return <ErrorAlert error={data.error} />;
  const { subscription: sub, usage, history, plans } = data.data;
  const status = sub ? STATUS[sub.status] ?? { label: sub.status, tone: "bg-slate-100 text-slate-700" } : null;
  const live = sub && ["trialing", "active", "past_due"].includes(sub.status);

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold">Subscription and usage</h1>
        <p className="mt-1 text-sm text-slate-600">Your plan, its limits, and what has been processed.</p>
      </header>

      {!live && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
          {sub?.status === "expired" ? "Your free trial has ended." : "There is no active subscription."} You can still
          sign in and see your data, but new recordings can&apos;t be uploaded or processed. Contact us to choose a plan.
        </p>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-5">
          <h2 className="text-sm font-medium text-slate-500">Plan</h2>
          <p className="mt-1 flex items-center gap-2 text-lg font-semibold">
            {sub?.plan_name ?? "No plan"}
            {status && <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${status.tone}`}>{status.label}</span>}
          </p>
          <dl className="mt-3 space-y-1 text-sm text-slate-700">
            {sub?.status === "trialing" && sub.trial_ends_at && (
              <div><dt className="inline text-slate-500">Trial ends: </dt><dd className="inline">{formatDateTime(sub.trial_ends_at)}</dd></div>
            )}
            {sub?.current_period_end && sub.status !== "trialing" && (
              <div><dt className="inline text-slate-500">Current period: </dt><dd className="inline">{formatDateTime(sub.current_period_start)} – {formatDateTime(sub.current_period_end)}</dd></div>
            )}
          </dl>
          <p className="mt-3 rounded-md bg-slate-50 px-3 py-2 text-xs text-slate-600">
            Billing is by invoice. Online payment isn&apos;t switched on yet, so nothing is charged here. To change
            plan, contact your CallMind account manager.
          </p>
        </section>
        <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5">
          <h2 className="text-sm font-medium text-slate-500">This month</h2>
          <Meter label="Call minutes" used={Number(usage.minutes_used)} limit={usage.minutes_limit} format={(n) => `${n.toFixed(0)} min`} />
          <Meter label="Storage" used={usage.storage_used_bytes} limit={usage.storage_limit_bytes} format={(n) => formatBytes(n)} />
          <Meter label="Seats (active and invited users)" used={usage.seats_used} limit={usage.seats_limit} format={(n) => String(n)} />
        </section>
      </div>

      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <h2 className="text-sm font-medium text-slate-500">Processing in the last 6 months</h2>
        <table className="mt-3 w-full text-left text-sm">
          <thead className="text-xs text-slate-500">
            <tr>
              <th className="py-2 pr-3 font-medium">Month</th>
              <th className="py-2 pr-3 text-right font-medium">Transcribed minutes</th>
              <th className="py-2 pr-3 text-right font-medium">Analysis tokens</th>
              <th className="py-2 pr-3 text-right font-medium">QA scoring tokens</th>
              <th className="py-2 pr-3 text-right font-medium">Estimated AI cost (USD)</th>
              <th className="py-2 text-right font-medium">Test-model runs (not counted)</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {history.map((m) => (
              <tr key={m.month} className="border-t border-slate-100">
                <td className="py-2 pr-3">{m.month}</td>
                <td className="py-2 pr-3 text-right">{m.transcribed_minutes}</td>
                <td className="py-2 pr-3 text-right">{m.analysis_tokens.toLocaleString("en-IN")}</td>
                <td className="py-2 pr-3 text-right">{m.evaluation_tokens.toLocaleString("en-IN")}</td>
                <td className="py-2 pr-3 text-right">{m.cost_usd ?? "—"}</td>
                <td className="py-2 text-right">{m.test_events}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-xs text-slate-500">
          Cost is estimated from the prices entered in the platform&apos;s AI settings; “—” means no price is set.
        </p>
      </section>

      <section>
        <h2 className="mb-3 text-sm font-medium text-slate-500">Plans</h2>
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
          {plans.map((p) => (
            <div key={p.code} className={`rounded-xl border bg-white p-4 ${p.current ? "border-indigo-400 ring-1 ring-indigo-200" : "border-slate-200"}`}>
              <p className="font-semibold">
                {p.name} {p.current && <span className="ml-1 text-xs font-medium text-indigo-700">Your plan</span>}
              </p>
              <p className="text-sm text-slate-600">{price(p)}</p>
              <ul className="mt-2 space-y-0.5 text-xs text-slate-600">
                <li>{limit(p.limits.seats, "seats")}</li>
                <li>{limit(p.limits.monthly_minutes, "call minutes a month")}</li>
                <li>{limit(p.limits.storage_gb, "GB storage")}</li>
                <li>{limit(p.limits.max_retention_days, "days retention")}</li>
              </ul>
            </div>
          ))}
        </div>
        <TableView
          head={["Plan", "Price", "Seats", "Minutes / month", "Storage GB"]}
          rows={plans.map((p) => [p.name, price(p), limit(p.limits.seats, ""), limit(p.limits.monthly_minutes, ""), limit(p.limits.storage_gb, "")])}
        />
      </section>
    </div>
  );
}
