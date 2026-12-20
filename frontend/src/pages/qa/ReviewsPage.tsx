import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { useAuth } from "../../auth/AuthContext";
import { Button, ErrorAlert, SelectField } from "../../components/ui";
import { qaApi, type EvaluationFilters } from "../../services/qa";
import { percent, STATUS_LABEL } from "./labels";

const PAGE_SIZE = 25;

/** The review queue (QA-08): evaluations needing a person first, newest first. */
export function ReviewsPage() {
  const { can } = useAuth();
  const reviewer = can("evaluations:review");
  const [status, setStatus] = useState<EvaluationFilters["status"]>("");
  const [needsReview, setNeedsReview] = useState<EvaluationFilters["needs_review"]>(reviewer ? "true" : "");
  const [page, setPage] = useState(1);
  const filters: EvaluationFilters = { status, needs_review: needsReview, page, page_size: PAGE_SIZE };
  const list = useQuery({
    queryKey: ["evaluations", filters],
    queryFn: () => qaApi.evaluations(filters),
    placeholderData: keepPreviousData,
  });
  const total = list.data?.total ?? 0;
  const lastPage = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold">{reviewer ? "QA reviews" : "My evaluations"}</h1>
        <p className="mt-1 text-sm text-slate-600">
          {reviewer
            ? "AI scores are drafts until a reviewer finalizes them. Open a call to correct or finalize its evaluation."
            : "Finalized QA evaluations of your calls."}
        </p>
      </header>
      {reviewer && (
        <div className="grid max-w-xl gap-3 sm:grid-cols-2">
          <SelectField
            label="Needs review"
            value={needsReview}
            onChange={(e) => {
              setNeedsReview(e.target.value as EvaluationFilters["needs_review"]);
              setPage(1);
            }}
          >
            <option value="true">Needs review</option>
            <option value="false">Doesn&apos;t need review</option>
            <option value="">All</option>
          </SelectField>
          <SelectField
            label="Status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as EvaluationFilters["status"]);
              setPage(1);
            }}
          >
            <option value="">Any</option>
            <option value="ai_completed">AI draft</option>
            <option value="in_review">In review</option>
            <option value="finalized">Finalized</option>
          </SelectField>
        </div>
      )}
      <ErrorAlert error={list.error} />
      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50 text-left text-xs font-semibold text-slate-600">
            <tr>
              <th scope="col" className="px-4 py-2">Agent</th>
              <th scope="col" className="px-4 py-2">Scorecard</th>
              <th scope="col" className="px-4 py-2">Score</th>
              <th scope="col" className="px-4 py-2">Status</th>
              <th scope="col" className="px-4 py-2">Scored</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {list.data?.items.map((e) => (
              <tr key={e.id}>
                <td className="px-4 py-2">
                  <Link to={`/calls/${e.call_id}`} className="text-indigo-700 hover:underline">
                    {e.agent_name}
                  </Link>
                </td>
                <td className="px-4 py-2">{e.template_name}</td>
                <td className="px-4 py-2">
                  {percent(e.final_percent)}
                  {e.final_critical_failed && <span className="ml-2 text-xs text-red-700">Critical failure</span>}
                </td>
                <td className="px-4 py-2">
                  {STATUS_LABEL[e.status]}
                  {e.needs_review && <span className="ml-2 rounded bg-violet-50 px-1.5 py-0.5 text-xs text-violet-700">Needs review</span>}
                  {e.is_test_data && <span className="ml-2 rounded bg-amber-50 px-1.5 py-0.5 text-xs text-amber-800">Test data</span>}
                </td>
                <td className="px-4 py-2 text-slate-600">{new Date(e.created_at).toLocaleString()}</td>
              </tr>
            ))}
            {list.data?.items.length === 0 && (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-slate-600">
                  Nothing here.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {lastPage > 1 && (
        <div className="flex items-center gap-2">
          <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            Previous
          </Button>
          <span className="text-sm text-slate-600">
            Page {page} of {lastPage}
          </span>
          <Button variant="secondary" disabled={page >= lastPage} onClick={() => setPage(page + 1)}>
            Next
          </Button>
        </div>
      )}
    </div>
  );
}
