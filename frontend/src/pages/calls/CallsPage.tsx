import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { useAuth } from "../../auth/AuthContext";
import { Button, ErrorAlert } from "../../components/ui";
import { useOrgOptions } from "../../hooks/useOrgOptions";
import { callsApi, type CallFilters } from "../../services/calls";
import { LANGUAGES } from "../../types/auth";
import { STATUS_LABELS, type CallStatus, type CallSummary, type Direction } from "../../types/calls";
import { formatDateTime, formatDuration } from "./format";
import { SentimentBadge } from "./InsightsPanel";
import { UploadCallDialog } from "./UploadCallDialog";

const PAGE_SIZE = 25;

export function StatusBadge({ status }: { status: CallStatus }) {
  const tone =
    status === "failed"
      ? "bg-red-50 text-red-700"
      : status === "completed"
        ? "bg-emerald-50 text-emerald-700"
        : "bg-slate-100 text-slate-700";
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${tone}`}>{STATUS_LABELS[status]}</span>;
}

/** Calls still moving through upload and validation; the list refreshes while any exist. */
function inProgress(items: CallSummary[] | undefined): boolean {
  return !!items?.some((c) => ["uploading", "uploaded", "transcribing", "analyzing", "evaluating"].includes(c.status));
}

export function CallsPage() {
  const { can, user } = useAuth();
  const navigate = useNavigate();
  const { teams } = useOrgOptions();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<CallStatus | "">("");
  const [direction, setDirection] = useState<Direction | "">("");
  const [teamId, setTeamId] = useState("");
  const [pages, setPages] = useState<{ key: string; page: number }>({ key: "", page: 1 });
  const [uploading, setUploading] = useState(false);

  const filterKey = JSON.stringify({ q, status, direction, teamId });
  const page = pages.key === filterKey ? pages.page : 1;
  const filters: CallFilters = { q, status, direction, team_id: teamId || undefined, page, page_size: PAGE_SIZE };
  const calls = useQuery({
    queryKey: ["calls", filters],
    queryFn: () => callsApi.list(filters),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => (inProgress(query.state.data?.items) ? 3000 : false),
  });
  const total = calls.data?.total ?? 0;
  const lastPage = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const scopeText =
    user?.data_scope === "organization"
      ? "All calls in your organization."
      : user?.data_scope === "team"
        ? "Calls of the agents in the teams you supervise."
        : "Your calls.";

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Calls</h1>
          <p className="mt-1 text-sm text-slate-600">{scopeText}</p>
        </div>
        {can("calls:upload") && <Button onClick={() => setUploading(true)}>Upload recording</Button>}
      </header>

      <p className="rounded-md border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
        Uploaded recordings are checked, stored securely and transcribed with the model chosen in
        the platform&apos;s AI settings. AI analysis and QA scoring arrive in later releases.
      </p>

      <div className="flex flex-wrap gap-3">
        <input
          type="search"
          aria-label="Search calls"
          placeholder="Search by agent, customer reference or external ID"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="w-full max-w-sm rounded-md border border-slate-300 px-3 py-2 text-sm"
        />
        <select
          aria-label="Filter by status"
          value={status}
          onChange={(e) => setStatus(e.target.value as CallStatus | "")}
          className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">Any status</option>
          {(Object.keys(STATUS_LABELS) as CallStatus[]).map((s) => (
            <option key={s} value={s}>
              {STATUS_LABELS[s]}
            </option>
          ))}
        </select>
        <select
          aria-label="Filter by direction"
          value={direction}
          onChange={(e) => setDirection(e.target.value as Direction | "")}
          className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">Inbound and outbound</option>
          <option value="inbound">Inbound</option>
          <option value="outbound">Outbound</option>
        </select>
        {teams.length > 0 && (
          <select
            aria-label="Filter by team"
            value={teamId}
            onChange={(e) => setTeamId(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            <option value="">All teams</option>
            {teams.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        )}
      </div>
      <ErrorAlert error={calls.error} />

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
            <tr>
              <th scope="col" className="px-4 py-3">Call</th>
              <th scope="col" className="px-4 py-3">Agent</th>
              <th scope="col" className="px-4 py-3">Length</th>
              <th scope="col" className="px-4 py-3">Language</th>
              <th scope="col" className="px-4 py-3">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {calls.data?.items.length === 0 && (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-slate-500">
                  No calls to show.
                </td>
              </tr>
            )}
            {calls.data?.items.map((c) => (
              <tr key={c.id}>
                <td className="px-4 py-3">
                  <Link to={`/calls/${c.id}`} className="font-medium text-indigo-700 hover:underline">
                    {formatDateTime(c.started_at ?? c.created_at)}
                  </Link>
                  <p className="text-slate-500">
                    {c.direction === "inbound" ? "Inbound" : "Outbound"}
                    {c.customer_ref ? ` · ${c.customer_ref}` : ""}
                  </p>
                  {c.insight?.summary_short && (
                    <p className="mt-1 max-w-md text-xs text-slate-700">
                      {c.insight.is_test_data && <span className="mr-1 rounded bg-amber-100 px-1 text-amber-900">test</span>}
                      {c.insight.summary_short}
                    </p>
                  )}
                </td>
                <td className="px-4 py-3">
                  {c.agent.full_name}
                  {c.team && <p className="text-slate-500">{c.team.name}</p>}
                </td>
                <td className="px-4 py-3">{formatDuration(c.duration_seconds)}</td>
                <td className="px-4 py-3">{c.language ? (LANGUAGES[c.language] ?? c.language) : "—"}</td>
                <td className="px-4 py-3">
                  <StatusBadge status={c.status} />
                  {c.insight?.customer_sentiment && (
                    <span className="ml-1">
                      <SentimentBadge value={c.insight.customer_sentiment} />
                    </span>
                  )}
                  {c.failure_message && <p className="mt-1 text-xs text-red-700">{c.failure_message}</p>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {total > PAGE_SIZE && (
        <nav aria-label="Pagination" className="flex items-center justify-between text-sm">
          <span>
            Page {page} of {lastPage} ({total} calls)
          </span>
          <div className="flex gap-2">
            <Button variant="secondary" disabled={page <= 1} onClick={() => setPages({ key: filterKey, page: page - 1 })}>
              Previous
            </Button>
            <Button
              variant="secondary"
              disabled={page >= lastPage}
              onClick={() => setPages({ key: filterKey, page: page + 1 })}
            >
              Next
            </Button>
          </div>
        </nav>
      )}

      {uploading && (
        <UploadCallDialog
          onClose={() => setUploading(false)}
          onUploaded={(call) => void navigate(`/calls/${call.id}`)}
        />
      )}
    </div>
  );
}
