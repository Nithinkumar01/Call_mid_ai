import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Button, ErrorAlert, SuccessAlert } from "../../components/ui";
import { platformJobsApi } from "../../services/billing";
import type { PlatformJob } from "../../types/billing";
import { formatDateTime } from "../calls/format";

const PAGE_SIZE = 25;
const KINDS: Record<PlatformJob["kind"], string> = {
  validate_recording: "Recording check",
  transcribe_call: "Transcription",
  analyze_call: "AI analysis",
  evaluate_call: "QA scoring",
};

/** PLT-02: processing failures across organizations, with retry. */
export function JobsPage() {
  const client = useQueryClient();
  const [status, setStatus] = useState("failed");
  const [kind, setKind] = useState("");
  const [page, setPage] = useState(1);
  const jobs = useQuery({
    queryKey: ["platform", "jobs", status, kind, page],
    queryFn: () => platformJobsApi.list({ status: status || undefined, kind: kind || undefined, page, page_size: PAGE_SIZE }),
    placeholderData: keepPreviousData,
  });
  const retry = useMutation({
    mutationFn: (id: string) => platformJobsApi.retry(id),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["platform", "jobs"] }),
  });
  const lastPage = Math.max(1, Math.ceil((jobs.data?.total ?? 0) / PAGE_SIZE));
  const summary = Object.entries(jobs.data?.failed_by_error ?? {}).sort((a, b) => b[1] - a[1]);
  const select = "mt-1 block rounded-md border border-slate-300 bg-white px-3 py-2 text-sm";

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold">Processing jobs</h1>
        <p className="mt-1 text-sm text-slate-600">
          Failures across all organizations (no call content is shown). A retry runs the step again for the call&apos;s
          organization, with the same rules as its admins, and is recorded in the audit log.
        </p>
      </header>

      {summary.length > 0 && (
        <section className="rounded-xl border border-slate-200 bg-white p-5">
          <h2 className="mb-2 text-sm font-medium text-slate-600">Failed jobs by error</h2>
          <ul className="flex flex-wrap gap-2 text-sm">
            {summary.map(([code, n]) => (
              <li key={code} className="rounded-full bg-red-50 px-3 py-1 text-red-800">
                <span className="font-mono">{code}</span> · {n}
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="flex flex-wrap gap-3">
        <label className="text-xs font-medium text-slate-600">
          Status
          <select className={select} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="failed">Failed</option>
            <option value="pending">Waiting</option>
            <option value="running">Running</option>
            <option value="succeeded">Succeeded</option>
            <option value="">All</option>
          </select>
        </label>
        <label className="text-xs font-medium text-slate-600">
          Step
          <select className={select} value={kind} onChange={(e) => { setKind(e.target.value); setPage(1); }}>
            <option value="">All steps</option>
            {Object.entries(KINDS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </label>
      </div>

      <ErrorAlert error={jobs.error ?? retry.error} />
      {retry.isSuccess && <SuccessAlert>Started again. The list updates as it runs.</SuccessAlert>}
      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500">
            <tr>
              <th className="px-4 py-2 font-medium">When</th>
              <th className="px-4 py-2 font-medium">Organization</th>
              <th className="px-4 py-2 font-medium">Step</th>
              <th className="px-4 py-2 font-medium">Status</th>
              <th className="px-4 py-2 font-medium">Error</th>
              <th className="px-4 py-2 font-medium">Attempts</th>
              <th className="px-4 py-2" />
            </tr>
          </thead>
          <tbody>
            {jobs.data?.items.map((j) => (
              <tr key={j.id} className="border-t border-slate-100 align-top">
                <td className="px-4 py-2 whitespace-nowrap">{formatDateTime(j.finished_at ?? j.created_at)}</td>
                <td className="px-4 py-2">{j.organization_name}</td>
                <td className="px-4 py-2">{KINDS[j.kind] ?? j.kind}</td>
                <td className="px-4 py-2">{j.status}</td>
                <td className="px-4 py-2">
                  {j.error_code && <span className="font-mono text-xs">{j.error_code}</span>}
                  {j.error_message && <p className="max-w-md truncate text-xs text-slate-500" title={j.error_message}>{j.error_message}</p>}
                </td>
                <td className="px-4 py-2 tabular-nums">{j.attempts}</td>
                <td className="px-4 py-2 text-right">
                  {j.retryable && (
                    <Button variant="secondary" disabled={retry.isPending} onClick={() => retry.mutate(j.id)}>
                      Retry
                    </Button>
                  )}
                </td>
              </tr>
            ))}
            {jobs.data?.items.length === 0 && (
              <tr><td colSpan={7} className="px-4 py-6 text-sm text-slate-500">No jobs match.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {lastPage > 1 && (
        <div className="flex items-center gap-3 text-sm">
          <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <span>Page {page} of {lastPage}</span>
          <Button variant="secondary" disabled={page >= lastPage} onClick={() => setPage(page + 1)}>Next</Button>
        </div>
      )}
    </div>
  );
}
