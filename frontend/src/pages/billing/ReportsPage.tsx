import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { useAuth } from "../../auth/AuthContext";
import { Button, ErrorAlert } from "../../components/ui";
import { useOrgOptions } from "../../hooks/useOrgOptions";
import { reportsApi, type ReportName } from "../../services/billing";
import type { AnalyticsFilters } from "../../types/analytics";

const REPORTS: { name: ReportName; title: string; text: string; orgOnly?: boolean }[] = [
  { name: "agents", title: "Agent performance", text: "Calls, minutes, QA score, critical failures, sentiment and escalations per agent." },
  { name: "teams", title: "Team report", text: "The same figures per team.", orgOnly: true },
  { name: "calls", title: "Call list", text: "One row per call: agent, team, length, reason, sentiment, resolution, escalation and QA score (up to 50,000 rows)." },
  { name: "quality", title: "Quality by criterion", text: "How often each scorecard criterion was met, partly met or not met." },
];

/** RPT-01 to RPT-04 and RPT-07: reports for the chosen period, downloadable as CSV. */
export function ReportsPage() {
  const { user } = useAuth();
  const { teams } = useOrgOptions();
  const [filters, setFilters] = useState<AnalyticsFilters>({});
  const set = (changes: Partial<AnalyticsFilters>) => setFilters((f) => ({ ...f, ...changes }));
  const quality = useQuery({
    queryKey: ["reports", "quality", filters],
    queryFn: () => reportsApi.quality(filters),
    placeholderData: keepPreviousData,
  });
  const download = useMutation({ mutationFn: (name: ReportName) => reportsApi.download(name, filters) });
  const input = "mt-1 block rounded-md border border-slate-300 bg-white px-3 py-2 text-sm";
  const org = user?.data_scope === "organization";

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold">Reports</h1>
        <p className="mt-1 text-sm text-slate-600">
          {org ? "Reports cover your whole organization." : "Reports cover the teams you supervise."} Dates are in
          your organization&apos;s time zone; the default period is the last 30 days. Each download is recorded in the
          audit log.
        </p>
      </header>

      <div className="flex flex-wrap items-end gap-3" role="group" aria-label="Report filters">
        <label className="text-xs font-medium text-slate-600">
          From
          <input type="date" className={input} value={filters.date_from ?? ""} onChange={(e) => set({ date_from: e.target.value || undefined })} />
        </label>
        <label className="text-xs font-medium text-slate-600">
          To
          <input type="date" className={input} value={filters.date_to ?? ""} onChange={(e) => set({ date_to: e.target.value || undefined })} />
        </label>
        {teams.length > 0 && (
          <label className="text-xs font-medium text-slate-600">
            Team
            <select className={input} value={filters.team_id ?? ""} onChange={(e) => set({ team_id: e.target.value || undefined })}>
              <option value="">All teams</option>
              {teams.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
          </label>
        )}
        <label className="text-xs font-medium text-slate-600">
          Direction
          <select className={input} value={filters.direction ?? ""} onChange={(e) => set({ direction: (e.target.value || undefined) as AnalyticsFilters["direction"] })}>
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

      <ErrorAlert error={download.error} />
      <div className="grid gap-4 md:grid-cols-2">
        {REPORTS.filter((r) => org || !r.orgOnly).map((r) => (
          <section key={r.name} className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-5">
            <div>
              <h2 className="font-semibold">{r.title}</h2>
              <p className="mt-1 text-sm text-slate-600">{r.text}</p>
            </div>
            <div className="mt-4">
              <Button variant="secondary" disabled={download.isPending} onClick={() => download.mutate(r.name)}>
                {download.isPending && download.variables === r.name ? "Preparing…" : "Download CSV"}
              </Button>
            </div>
          </section>
        ))}
      </div>

      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <h2 className="mb-3 text-sm font-medium text-slate-600">Quality by criterion</h2>
        <ErrorAlert error={quality.error} />
        {quality.data && quality.data.rows.length === 0 && (
          <p className="text-sm text-slate-500">No QA evaluations in this period.</p>
        )}
        {quality.data && quality.data.rows.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500">
                <tr>
                  <th className="py-2 pr-3 font-medium">Scorecard</th>
                  <th className="py-2 pr-3 font-medium">Criterion</th>
                  <th className="py-2 pr-3 text-right font-medium">Evaluations</th>
                  <th className="py-2 pr-3 text-right font-medium">Met</th>
                  <th className="py-2 pr-3 text-right font-medium">Partly</th>
                  <th className="py-2 pr-3 text-right font-medium">Not met</th>
                  <th className="py-2 pr-3 text-right font-medium">N/A</th>
                  <th className="py-2 pr-3 text-right font-medium">Undecided</th>
                  <th className="py-2 text-right font-medium">Pass rate</th>
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {quality.data.rows.map((q) => (
                  <tr key={`${q.scorecard}-${q.criterion_key}`} className="border-t border-slate-100">
                    <td className="py-2 pr-3">{q.scorecard}</td>
                    <td className="py-2 pr-3">{q.criterion}</td>
                    <td className="py-2 pr-3 text-right">{q.evaluations}</td>
                    <td className="py-2 pr-3 text-right">{q.met}</td>
                    <td className="py-2 pr-3 text-right">{q.partially_met}</td>
                    <td className="py-2 pr-3 text-right">{q.not_met}</td>
                    <td className="py-2 pr-3 text-right">{q.not_applicable}</td>
                    <td className="py-2 pr-3 text-right">{q.insufficient_evidence}</td>
                    <td className="py-2 text-right">{q.pass_rate_percent == null ? "—" : `${q.pass_rate_percent}%`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-slate-500">Pass rate = met out of the results that were judged (met, partly met, not met).</p>
          </div>
        )}
      </section>
    </div>
  );
}
