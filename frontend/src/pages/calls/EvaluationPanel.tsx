import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, SelectField, TextField } from "../../components/ui";
import { ApiError } from "../../services/api";
import { qaApi } from "../../services/qa";
import type { CallDetail } from "../../types/calls";
import type { CriterionResult, Evaluation, Score } from "../../types/qa";
import { percent, RESULT_LABEL, RESULT_STYLE, STATUS_LABEL } from "../qa/labels";

function clock(ms: number): string {
  const s = Math.floor(ms / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function ResultBadge({ value }: { value: CriterionResult }) {
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${RESULT_STYLE[value]}`}>{RESULT_LABEL[value]}</span>;
}

function points(value: string | null, max: number): string {
  return value === null ? `— / ${max}` : `${Number(value)} / ${max}`;
}

function resultsFor(score: Score): CriterionResult[] {
  const options: CriterionResult[] = score.kind === "scored" ? ["met", "partially_met", "not_met"] : ["met", "not_met"];
  if (score.allow_na) options.push("na"); // only where the scorecard allows it

  return options;
}

function OverrideDialog({
  evaluation,
  score,
  onClose,
}: {
  evaluation: Evaluation;
  score: Score;
  onClose(): void;
}) {
  const queryClient = useQueryClient();
  const options = resultsFor(score);
  const [result, setResult] = useState<CriterionResult>(
    options.includes(score.final_result) ? score.final_result : options[0]!,
  );
  const [pts, setPts] = useState(score.final_points ?? "");
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () =>
      qaApi.override(evaluation.id, score.criterion_key, {
        result,
        points: score.kind === "scored" && result !== "not_met" && result !== "na" && pts !== "" ? Number(pts) : null,
        reason,
      }),
    onSuccess: (updated) => {
      queryClient.setQueryData(["calls", evaluation.call_id, "evaluation"], updated);
      void queryClient.invalidateQueries({ queryKey: ["evaluations"] });
      onClose();
    },
  });
  const needsPoints = score.kind === "scored" && result === "partially_met";
  return (
    <Modal
      title={`Correct “${score.title}”`}
      description={`The AI said ${RESULT_LABEL[score.ai_result]}. Your correction and reason are kept in the history.`}
      onClose={onClose}
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <SelectField label="Result" value={result} onChange={(e) => setResult(e.target.value as CriterionResult)}>
          {options.map((o) => (
            <option key={o} value={o}>
              {RESULT_LABEL[o]}
            </option>
          ))}
        </SelectField>
        {score.kind === "scored" && (result === "met" || result === "partially_met") && (
          <TextField
            label={`Points (out of ${score.max_points})`}
            type="number"
            min={0}
            max={score.max_points}
            step="0.5"
            required={needsPoints}
            value={pts}
            onChange={(e) => setPts(e.target.value)}
            hint={result === "met" ? "Leave empty for full points." : "More than 0 and less than the maximum."}
          />
        )}
        <TextField label="Reason" required minLength={3} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
        <ErrorAlert error={save.error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? "Saving…" : "Save correction"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function ReasonDialog({
  title,
  label,
  required,
  onSubmit,
  onClose,
  pending,
  error,
}: {
  title: string;
  label: string;
  required: boolean;
  onSubmit(text: string): void;
  onClose(): void;
  pending: boolean;
  error: unknown;
}) {
  const [text, setText] = useState("");
  return (
    <Modal title={title} onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit(text);
        }}
      >
        <TextField label={label} required={required} minLength={required ? 3 : undefined} value={text} onChange={(e) => setText(e.target.value)} />
        <ErrorAlert error={error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={pending}>
            {pending ? "Saving…" : title}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function History({ evaluation }: { evaluation: Evaluation }) {
  if (evaluation.history.length === 0) return null;
  const titles = new Map(evaluation.scores.map((s) => [s.criterion_key, s.title]));
  return (
    <div>
      <h3 className="text-sm font-semibold text-slate-900">Review history</h3>
      <ol className="mt-2 space-y-1 text-xs text-slate-700">
        {evaluation.history.map((h, i) => (
          <li key={`${h.created_at}-${i}`}>
            <span className="text-slate-500">{new Date(h.created_at).toLocaleString()}</span> · {h.actor ?? "Someone"}{" "}
            {h.action === "override" && (
              <>
                changed “{titles.get(h.criterion_key ?? "") ?? h.criterion_key}” from{" "}
                {RESULT_LABEL[h.before.result as CriterionResult] ?? String(h.before.result)} to{" "}
                {RESULT_LABEL[h.after.result as CriterionResult] ?? String(h.after.result)}
              </>
            )}
            {h.action === "finalize" && "finalized the evaluation"}
            {h.action === "reopen" && "reopened the evaluation"}
            {h.reason && <>: “{h.reason}”</>}
          </li>
        ))}
      </ol>
    </div>
  );
}

function Body({ evaluation: ev, onSeek }: { evaluation: Evaluation; onSeek(ms: number): void }) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<Score | null>(null);
  const [dialog, setDialog] = useState<"finalize" | "reopen" | null>(null);
  const update = (updated: Evaluation) => {
    queryClient.setQueryData(["calls", ev.call_id, "evaluation"], updated);
    void queryClient.invalidateQueries({ queryKey: ["evaluations"] });
    void queryClient.invalidateQueries({ queryKey: ["calls", ev.call_id], exact: true });
    setDialog(null);
  };
  const finalize = useMutation({ mutationFn: (note: string) => qaApi.finalize(ev.id, note), onSuccess: update });
  const reopen = useMutation({ mutationFn: (reason: string) => qaApi.reopen(ev.id, reason), onSuccess: update });
  const undecided = ev.scores.filter((s) => s.final_result === "insufficient_evidence").length;
  const changed = ev.final_percent !== ev.ai_percent;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-3xl font-semibold text-slate-900">{percent(ev.final_percent)}</p>
          <p className="text-sm text-slate-600">
            {ev.final_points === null ? "No criteria decided yet" : `${Number(ev.final_points)} of ${Number(ev.final_max_points)} points`}
            {changed && <> · AI score {percent(ev.ai_percent)}</>}
          </p>
        </div>
        <div className="flex gap-2">
          {ev.can_review && (
            <Button disabled={undecided > 0} title={undecided ? "Decide every criterion first" : undefined} onClick={() => setDialog("finalize")}>
              Finalize
            </Button>
          )}
          {ev.can_reopen && (
            <Button variant="secondary" onClick={() => setDialog("reopen")}>
              Reopen
            </Button>
          )}
        </div>
      </div>
      {ev.final_critical_failed && (
        <p role="note" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">
          A critical criterion was not met:{" "}
          {ev.critical_fail_mode === "zero" ? "the score is set to 0." : `the score is capped at ${ev.cap_percent}%.`}
        </p>
      )}
      {ev.can_review && undecided > 0 && (
        <p role="note" className="rounded-md bg-violet-50 px-3 py-2 text-sm text-violet-900">
          {undecided === 1 ? "1 criterion" : `${undecided} criteria`} had no supporting evidence in the transcript. Decide
          {undecided === 1 ? " it" : " them"} before finalizing.
        </p>
      )}
      <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
        {ev.scores.map((s) => (
          <li key={s.criterion_key} className="space-y-1 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-medium text-slate-900">
                {s.title}
                {s.critical && <span className="ml-2 rounded bg-red-50 px-1.5 py-0.5 text-xs text-red-700">Critical</span>}
                {s.compliance && (
                  <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600">Adherence indicator</span>
                )}
              </p>
              <div className="flex items-center gap-2 text-sm">
                <ResultBadge value={s.final_result} />
                <span className="font-mono text-xs text-slate-600">{points(s.final_points, s.max_points)}</span>
                {ev.can_review && (
                  <button type="button" className="text-xs text-indigo-700 hover:underline" onClick={() => setEditing(s)}>
                    Correct
                  </button>
                )}
              </div>
            </div>
            {s.overridden && (
              <p className="text-xs text-slate-500">
                Corrected by a reviewer. AI said {RESULT_LABEL[s.ai_result]}
                {s.ai_points !== null ? ` (${Number(s.ai_points)} points)` : ""}.
              </p>
            )}
            {s.ai_explanation && <p className="text-xs text-slate-700">AI: {s.ai_explanation}</p>}
            {s.evidence.length > 0 && (
              <ul className="space-y-0.5">
                {s.evidence.map((e) => (
                  <li key={`${e.segment}-${e.quote}`}>
                    <button
                      type="button"
                      className="text-left text-xs text-slate-600 hover:text-indigo-700"
                      onClick={() => e.start_ms !== null && onSeek(e.start_ms)}
                      aria-label={`Play from ${clock(e.start_ms ?? 0)}: ${e.quote}`}
                    >
                      <span className="font-mono">{clock(e.start_ms ?? 0)}</span> {e.speaker ? `${e.speaker}: ` : ""}“{e.quote}”
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
      <History evaluation={ev} />
      <p className="text-xs text-slate-500">
        Scorecard “{ev.template_name}” (version {ev.template_version}) · scored by {ev.model}
        {ev.reviewed_by && ` · reviewed by ${ev.reviewed_by}`}
        {ev.estimated_cost_usd != null && ` · estimated cost $${ev.estimated_cost_usd}`}
      </p>
      {editing && <OverrideDialog evaluation={ev} score={editing} onClose={() => setEditing(null)} />}
      {dialog === "finalize" && (
        <ReasonDialog
          title="Finalize"
          label="Note for the record (optional)"
          required={false}
          pending={finalize.isPending}
          error={finalize.error}
          onSubmit={(t) => finalize.mutate(t)}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === "reopen" && (
        <ReasonDialog
          title="Reopen"
          label="Why is it being reopened?"
          required
          pending={reopen.isPending}
          error={reopen.error}
          onSubmit={(t) => reopen.mutate(t)}
          onClose={() => setDialog(null)}
        />
      )}
    </div>
  );
}

const WAITING: Partial<Record<CallDetail["status"], string>> = {
  analyzed:
    "Not scored yet. Calls are scored automatically once your organization has a default QA scorecard and an analysis model is selected.",
  evaluating: "Scoring the call against your QA scorecard. This page updates by itself.",
};

/** The call's QA evaluation: an AI draft until a reviewer finalizes it (QA-05 to QA-09). */
export function EvaluationPanel({ call, onSeek }: { call: CallDetail; onSeek(ms: number): void }) {
  const queryClient = useQueryClient();
  const evaluation = useQuery({
    queryKey: ["calls", call.id, "evaluation"],
    queryFn: () => qaApi.forCall(call.id),
    enabled: call.has_evaluation || call.status === "completed",
    retry: false,
  });
  // A new score arrives when the call moves on (e.g. evaluating → completed).
  useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: ["calls", call.id, "evaluation"] });
  }, [call.id, call.status, queryClient]);
  const shown = evaluation.data;
  const missing = evaluation.error instanceof ApiError && evaluation.error.status === 404;

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5" aria-labelledby="qa-heading">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="qa-heading" className="text-base font-semibold">
          QA evaluation
        </h2>
        {shown && (
          <span className="flex items-center gap-2 text-xs">
            <span className="rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-700">{STATUS_LABEL[shown.status]}</span>
            {shown.status !== "finalized" && <span className="text-slate-500">AI-generated assessment</span>}
          </span>
        )}
      </div>
      <div className="mt-3">
        {shown?.is_test_data && (
          <p role="note" className="mb-3 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900">
            Scored by the development test model: these are placeholders, not a real assessment.
          </p>
        )}
        {shown ? (
          <Body evaluation={shown} onSeek={onSeek} />
        ) : evaluation.isLoading ? (
          <p className="text-sm text-slate-500">Loading…</p>
        ) : call.status === "analyzed" && call.failure_message ? (
          <p role="alert" className="rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            QA scoring didn&apos;t complete: {call.failure_message}
          </p>
        ) : missing || !evaluation.isEnabled ? (
          <p className="text-sm text-slate-600">
            {WAITING[call.status] ??
              (call.status === "completed"
                ? "This call's evaluation will be visible here once a reviewer finalizes it."
                : "The call is scored after AI analysis.")}
          </p>
        ) : (
          <ErrorAlert error={evaluation.error} />
        )}
      </div>
    </section>
  );
}
