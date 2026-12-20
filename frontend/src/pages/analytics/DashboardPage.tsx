import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { useAuth } from "../../auth/AuthContext";
import { ErrorAlert } from "../../components/ui";
import { useOrgOptions } from "../../hooks/useOrgOptions";
import { analyticsApi } from "../../services/analytics";
import { platformApi } from "../../services/organization";
import type { AnalyticsFilters, BreakdownRow, Overview } from "../../types/analytics";
import { formatBytes, formatDuration } from "../calls/format";
import { SERIES } from "./chartUtils";
import { BarList, ColumnChart, LineChart, Meter } from "./charts";

const SENTIMENT = [
  { key: "positive", label: "Positive", color: SERIES.blue },
  { key: "neutral", label: "Neutral", color: SERIES.gray },
  { key: "mixed", label: "Mixed", color: SERIES.yellow },
  { key: "negative", label: "Negative", color: SERIES.red },
];

function pct(value: string | null | undefined): string {
  return value == null ? "—" : `${Number(value).toFixed(1)}%`;
}

function Card({ title, children, className = "" }: { title: string; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-xl border border-slate-200 bg-white p-5 ${className}`}>
      <h2 className="mb-3 text-sm font-medium text-slate-600">{title}</h2>
      {children}
    </section>
  );
}

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <p className="text-xs font-medium text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{value}</p>
      {note && <p className="mt-0.5 text-xs text-slate-500">{note}</p>}
    </div>
  );
}

function Breakdown({
  rows,
  label,
  onPick,
}: {
  rows: BreakdownRow[];
  label: string;
  onPick?: ((row: BreakdownRow) => void) | undefined;
}) {
  if (rows.length === 0) return <p className="text-sm text-slate-500">No calls in this period.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-slate-500">
          <tr>
            <th className="py-2 pr-3 font-medium">{label}</th>
            <th className="py-2 pr-3 text-right font-medium">Calls</th>
            <th className="py-2 pr-3 text-right font-medium">Minutes</th>
            <th className="py-2 pr-3 text-right font-medium">Avg QA</th>
            <th className="py-2 pr-3 text-right font-medium">Critical fails</th>
            <th className="py-2 pr-3 text-right font-medium">Avg sentiment</th>
            <th className="py-2 pr-3 text-right font-medium">Negative</th>
            <th className="py-2 text-right font-medium">Escalations</th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {rows.map((row) => (
            <tr key={row.id ?? "none"} className="border-t border-slate-100">
              <td className="py-2 pr-3">
                {onPick && row.id ? (
                  <button type="button" className="font-medium text-indigo-600 hover:underline" onClick={() => onPick(row)}>
                    {row.name}
                  </button>
                ) : (
                  <span className="font-medium text-slate-900">{row.name}</span>
                )}
              </td>
              <td className="py-2 pr-3 text-right">{row.calls}</td>
              <td className="py-2 pr-3 text-right">{Number(row.total_minutes).toFixed(1)}</td>
              <td className="py-2 pr-3 text-right">
                {pct(row.average_qa_percent)}
                {row.evaluations > 0 && <span className="ml-1 text-xs text-slate-400">({row.evaluations})</span>}
              </td>
              <td className="py-2 pr-3 text-right">{row.critical_failures}</td>
              <td className="py-2 pr-3 text-right">{row.average_sentiment == null ? "—" : Number(row.average_sentiment).toFixed(2)}</td>
              <td className="py-2 pr-3 text-right">{row.negative_calls}</td>
              <td className="py-2 text-right">{row.escalations}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function OverviewView({ o }: { o: Overview }) {
  const qaLabels = o.qa.trend.map((p) => p.period);
  const excluded = o.excluded_test_data.insights + o.excluded_test_data.evaluations;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label="Calls"
          value={String(o.calls.total)}
          note={`${o.calls.processed} processed · ${o.calls.in_progress} in progress · ${o.calls.failed} failed`}
        />
        <Stat
          label="Talk time"
          value={`${Number(o.calls.total_minutes).toFixed(0)} min`}
          note={`Average call ${formatDuration(o.calls.average_duration_seconds)}`}
        />
        <Stat
          label="Average QA score"
          value={pct(o.qa.average_percent)}
          note={`${o.qa.evaluations} scored · ${o.qa.finalized} reviewed · ${o.qa.critical_failures} critical fails`}
        />
        <Stat
          label="Escalation rate"
          value={pct(o.escalations.rate_percent)}
          note={`${o.escalations.escalated} of ${o.escalations.analysed} analysed calls`}
        />
      </div>
      {excluded > 0 && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900">
          {o.excluded_test_data.insights} analyses and {o.excluded_test_data.evaluations} QA scores
          came from the test model and are left out. Tick “Include test data” to see them.
        </p>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={`QA score trend (${o.range.granularity === "week" ? "weekly" : "daily"} average)`}>
          <LineChart
            title="Average QA score"
            labels={qaLabels}
            values={o.qa.trend.map((p) => (p.average_percent == null ? null : Number(Number(p.average_percent).toFixed(1))))}
            unit="%"
            maxValue={100}
            detail={(i) => `${o.qa.trend[i]?.evaluations ?? 0} evaluations`}
          />
        </Card>
        <Card title="Sentiment over time (calls)">
          <ColumnChart
            title="Calls by sentiment"
            labels={o.sentiment.trend.map((p) => p.period)}
            series={SENTIMENT}
            values={o.sentiment.trend.map((p) => ({ positive: p.positive, neutral: p.neutral, mixed: p.mixed, negative: p.negative }))}
          />
        </Card>
        <Card title="Escalations over time">
          <ColumnChart
            title="Escalated calls"
            labels={o.escalations.trend.map((p) => p.period)}
            series={[{ key: "escalated", label: "Escalated", color: SERIES.orange }]}
            values={o.escalations.trend.map((p) => ({ escalated: p.escalated }))}
          />
        </Card>
        <Card title="Sentiment distribution">
          <BarList
            items={SENTIMENT.map((s) => ({ name: s.label, count: o.sentiment.distribution[s.key] ?? 0 }))}
            empty="No analysed calls."
          />
          <p className="mt-3 text-xs text-slate-500">
            {o.sentiment.analysed} analysed calls · average score{" "}
            {o.sentiment.average_score == null ? "—" : Number(o.sentiment.average_score).toFixed(2)} (−1 to 1)
          </p>
        </Card>
        <Card title="Top call reasons">
          <BarList items={o.intents} empty="No analysed calls." />
        </Card>
        <Card title="Complaints by call reason">
          <BarList items={o.complaints_by_reason} empty="No complaints recorded." />
        </Card>
        <Card title="Objections by call reason">
          <BarList items={o.objections_by_reason} empty="No objections recorded." />
        </Card>
        {o.usage && (
          <Card title="Usage this month">
            <div className="space-y-4">
              <Meter
                label="Call minutes"
                used={Number(o.usage.minutes_used)}
                limit={o.usage.minutes_limit}
                format={(n) => `${n.toFixed(0)} min`}
              />
              <Meter
                label="Storage"
                used={o.usage.storage_used_bytes}
                limit={o.usage.storage_limit_bytes}
                format={(n) => formatBytes(n)}
              />
            </div>
          </Card>
        )}
      </div>
    </div>
  );
}

/** ANA-01 to ANA-09: the supervisor dashboard (scope follows the signed-in user's role). */
export function DashboardPage() {
  const { user } = useAuth();
  const platform = user?.data_scope === "platform";
  const own = user?.data_scope === "own";
  const { teams, branches } = useOrgOptions();
  const [filters, setFilters] = useState<AnalyticsFilters>({});
  const [agentName, setAgentName] = useState("");
  const set = (changes: Partial<AnalyticsFilters>) => setFilters((f) => ({ ...f, ...changes }));

  const overview = useQuery({
    queryKey: ["analytics", "overview", filters],
    queryFn: () => analyticsApi.overview(filters),
    placeholderData: keepPreviousData,
  });
  const agents = useQuery({
    queryKey: ["analytics", "agents", filters],
    queryFn: () => analyticsApi.agents(filters),
    enabled: !platform && !own,
    placeholderData: keepPreviousData,
  });
  const teamRows = useQuery({
    queryKey: ["analytics", "teams", filters],
    queryFn: () => analyticsApi.teams(filters),
    enabled: user?.data_scope === "organization",
    placeholderData: keepPreviousData,
  });
  const orgs = useQuery({
    queryKey: ["platform", "organizations", "options"],
    queryFn: () => platformApi.list({ page_size: 100 }),
    enabled: platform,
  });

  const range = overview.data?.range;
  const input = "rounded-md border border-slate-300 bg-white px-3 py-2 text-sm";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3" role="group" aria-label="Dashboard filters">
        <label className="text-xs font-medium text-slate-600">
          From
          <input type="date" className={`${input} mt-1 block`} value={filters.date_from ?? ""} onChange={(e) => set({ date_from: e.target.value || undefined })} />
        </label>
        <label className="text-xs font-medium text-slate-600">
          To
          <input type="date" className={`${input} mt-1 block`} value={filters.date_to ?? ""} onChange={(e) => set({ date_to: e.target.value || undefined })} />
        </label>
        {platform && (
          <label className="text-xs font-medium text-slate-600">
            Organization
            <select className={`${input} mt-1 block`} value={filters.organization_id ?? ""} onChange={(e) => set({ organization_id: e.target.value || undefined })}>
              <option value="">All organizations</option>
              {orgs.data?.items.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
          </label>
        )}
        {!platform && !own && teams.length > 0 && (
          <label className="text-xs font-medium text-slate-600">
            Team
            <select className={`${input} mt-1 block`} value={filters.team_id ?? ""} onChange={(e) => set({ team_id: e.target.value || undefined })}>
              <option value="">All teams</option>
              {teams.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
          </label>
        )}
        {!platform && !own && branches.length > 0 && (
          <label className="text-xs font-medium text-slate-600">
            Branch
            <select className={`${input} mt-1 block`} value={filters.branch_id ?? ""} onChange={(e) => set({ branch_id: e.target.value || undefined })}>
              <option value="">All branches</option>
              {branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
            </select>
          </label>
        )}
        <label className="text-xs font-medium text-slate-600">
          Direction
          <select className={`${input} mt-1 block`} value={filters.direction ?? ""} onChange={(e) => set({ direction: (e.target.value || undefined) as AnalyticsFilters["direction"] })}>
            <option value="">Both</option>
            <option value="inbound">Inbound</option>
            <option value="outbound">Outbound</option>
          </select>
        </label>
        <label className="flex items-center gap-2 pb-2 text-sm text-slate-700">
          <input type="checkbox" checked={!!filters.include_test_data} onChange={(e) => set({ include_test_data: e.target.checked || undefined })} />
          Include test data
        </label>
      </div>
      {filters.agent_id && (
        <p className="flex items-center gap-2 text-sm text-slate-700">
          Showing <strong>{agentName}</strong>
          <button type="button" className="text-indigo-600 hover:underline" onClick={() => { set({ agent_id: undefined }); setAgentName(""); }}>
            Show everyone
          </button>
        </p>
      )}
      {range && (
        <p className="text-xs text-slate-500">
          {range.date_from} to {range.date_to} · {range.timezone}
          {platform && " · Platform view: totals only, no per-agent data"}
        </p>
      )}
      <ErrorAlert error={overview.error} />
      {overview.isPending && <p className="text-sm text-slate-500">Loading dashboard…</p>}
      {overview.data && <OverviewView o={overview.data} />}
      {!platform && !own && agents.data && !filters.agent_id && (
        <Card title="Agent leaderboard (by average QA score)">
          <Breakdown
            rows={agents.data.rows}
            label="Agent"
            onPick={(row) => { set({ agent_id: row.id ?? undefined }); setAgentName(row.name); }}
          />
        </Card>
      )}
      {user?.data_scope === "organization" && teamRows.data && !filters.agent_id && (
        <Card title="Team comparison">
          <Breakdown rows={teamRows.data.rows} label="Team" />
        </Card>
      )}
    </div>
  );
}
