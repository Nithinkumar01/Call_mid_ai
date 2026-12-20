import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { ErrorAlert } from "../../components/ui";
import { callsApi } from "../../services/calls";
import type { CallDetail, EvidenceQuote, Insight, Sentiment } from "../../types/calls";
import { formatDuration } from "./format";

const SENTIMENT_STYLE: Record<Sentiment, string> = {
  positive: "bg-emerald-50 text-emerald-700",
  neutral: "bg-slate-100 text-slate-700",
  negative: "bg-red-50 text-red-700",
  mixed: "bg-amber-50 text-amber-800",
};
const RESOLUTION: Record<string, string> = {
  resolved: "Resolved",
  partially_resolved: "Partly resolved",
  unresolved: "Unresolved",
  unknown: "Not clear from the call",
};
const ESCALATION: Record<string, string> = {
  none: "No escalation",
  requested: "Customer asked to escalate",
  occurred: "Escalated by the agent",
  both: "Requested and escalated",
};
const NOT_AVAILABLE: Record<string, string> = {
  speaker_roles_unknown: "Speaker roles aren't known for this call, so talk-time metrics can't be measured.",
  timestamps_unavailable: "This transcript has no timings, so talk-time metrics can't be measured.",
};

function label(text: string): string {
  return text.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

export function SentimentBadge({ value }: { value: Sentiment }) {
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${SENTIMENT_STYLE[value]}`}>{label(value)}</span>;
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="rounded-lg border border-slate-200 p-4">
      <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
      <div className="mt-2 space-y-2 text-sm text-slate-800">{children}</div>
    </div>
  );
}

function clock(ms: number): string {
  const s = Math.floor(ms / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** A verified quote; clicking plays the audio from that line. */
function Quotes({ items, onSeek }: { items: EvidenceQuote[]; onSeek(ms: number): void }) {
  if (items.length === 0) return <p className="text-xs text-slate-500">No verified evidence in the transcript.</p>;
  return (
    <ul className="space-y-1">
      {items.map((e) => (
        <li key={`${e.segment}-${e.quote}`}>
          <button
            type="button"
            onClick={() => e.start_ms !== null && onSeek(e.start_ms)}
            className="text-left text-xs text-slate-600 hover:text-indigo-700"
            aria-label={`Play from ${clock(e.start_ms ?? 0)}: ${e.quote}`}
          >
            <span className="font-mono">{clock(e.start_ms ?? 0)}</span> {e.speaker ? `${e.speaker}: ` : ""}“{e.quote}”
          </button>
        </li>
      ))}
    </ul>
  );
}

function LineLinks({ segments, times, onSeek }: { segments: number[]; times: Map<number, number>; onSeek(ms: number): void }) {
  return (
    <>
      {segments
        .filter((n) => times.has(n))
        .map((n) => (
          <button
            key={n}
            type="button"
            onClick={() => onSeek(times.get(n)!)}
            className="ml-1 font-mono text-xs text-indigo-700 hover:underline"
            aria-label={`Play line ${n} from ${clock(times.get(n)!)}`}
          >
            {clock(times.get(n)!)}
          </button>
        ))}
    </>
  );
}

function Numbers({ values }: { values: string[] }) {
  if (values.length === 0) return null;
  return (
    <p role="note" className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900">
      Check these numbers against the recording: {values.join(", ")} — they don&apos;t appear in the transcript.
    </p>
  );
}

function Body({ insight, times, onSeek }: { insight: Insight; times: Map<number, number>; onSeek(ms: number): void }) {
  const { summary, sentiment, intent, outcome, agent, tracked_phrases: phrases } = insight.result;
  const m = agent.metrics;
  return (
    <div className="space-y-4">
      <Card title="Summary">
        <p className="font-medium">{summary.short}</p>
        <p className="text-slate-700">{summary.detailed}</p>
        {summary.key_points.length > 0 && (
          <ul className="list-disc space-y-1 pl-5">
            {summary.key_points.map((k) => (
              <li key={k.point}>
                {k.point}
                <LineLinks segments={k.segments} times={times} onSeek={onSeek} />
              </li>
            ))}
          </ul>
        )}
        <Numbers values={summary.unverified_numbers} />
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Customer sentiment">
          <p className="flex flex-wrap items-center gap-2">
            <SentimentBadge value={sentiment.overall} />
            <span className="text-xs text-slate-600">
              score {sentiment.score.toFixed(2)} · {label(sentiment.start)} → {label(sentiment.end)} ({sentiment.trend})
            </span>
          </p>
          <p className="text-slate-700">{sentiment.rationale}</p>
          <Quotes items={sentiment.evidence} onSeek={onSeek} />
        </Card>

        <Card title="Reason for the call">
          <p>
            <span className="font-medium">{intent.primary === "other" ? `Other: ${intent.other_description}` : label(intent.primary)}</span>
            <span className="ml-2 text-xs text-slate-500">{intent.confidence} confidence</span>
          </p>
          {intent.secondary.length > 0 && <p className="text-xs text-slate-600">Also: {intent.secondary.map(label).join(", ")}</p>}
          {intent.topics.length > 0 && <p className="text-xs text-slate-600">Topics: {intent.topics.join(", ")}</p>}
          <Quotes items={intent.evidence} onSeek={onSeek} />
        </Card>
      </div>

      <Card title="Outcome">
        <p>
          <span className="font-medium">{RESOLUTION[outcome.resolution]}</span>
          {outcome.follow_up_required && <span className="ml-2 rounded bg-sky-50 px-1.5 text-xs text-sky-800">Follow-up needed</span>}
        </p>
        <p className="text-slate-700">{outcome.resolution_rationale}</p>
        {outcome.action_items.length > 0 && (
          <div>
            <p className="text-xs font-medium text-slate-500 uppercase">Action items</p>
            <ul className="list-disc space-y-1 pl-5">
              {outcome.action_items.map((a) => (
                <li key={a.description}>
                  {a.description} <span className="text-xs text-slate-500">({a.owner}{a.due ? `, ${a.due}` : ""})</span>
                  <LineLinks segments={a.segments} times={times} onSeek={onSeek} />
                </li>
              ))}
            </ul>
          </div>
        )}
        <Numbers values={outcome.unverified_numbers} />
        <div>
          <p className="text-xs font-medium text-slate-500 uppercase">Escalation</p>
          <p>
            {outcome.escalation.detected ? ESCALATION[outcome.escalation.kind] : "No escalation"}
            {outcome.escalation.unconfirmed_claim && (
              <span className="ml-2 text-xs text-amber-800">(the AI suggested one, but the transcript doesn&apos;t confirm it)</span>
            )}
          </p>
          {outcome.escalation.detected && (
            <>
              {outcome.escalation.reason && <p className="text-slate-700">{outcome.escalation.reason}</p>}
              <Quotes items={outcome.escalation.evidence} onSeek={onSeek} />
            </>
          )}
        </div>
        {outcome.issues.length > 0 && (
          <div>
            <p className="text-xs font-medium text-slate-500 uppercase">Complaints and objections</p>
            <ul className="space-y-2">
              {outcome.issues.map((i) => (
                <li key={i.description}>
                  <span className="rounded bg-slate-100 px-1.5 text-xs">{i.kind}</span> {i.description}
                  <Quotes items={i.evidence} onSeek={onSeek} />
                </li>
              ))}
            </ul>
          </div>
        )}
      </Card>

      <Card title="Agent">
        <p>
          Tone: <span className="font-medium">{label(agent.tone)}</span> · Empathy: {label(agent.empathy)} · Clarity:{" "}
          {label(agent.clarity)}
        </p>
        <p className="text-slate-700">{agent.tone_rationale}</p>
        {(["strengths", "improvements"] as const).map((kind) =>
          agent[kind].length > 0 ? (
            <div key={kind}>
              <p className="text-xs font-medium text-slate-500 uppercase">{kind === "strengths" ? "What went well" : "Could be better"}</p>
              <ul className="space-y-2">
                {agent[kind].map((o) => (
                  <li key={o.point}>
                    {o.point}
                    <Quotes items={o.evidence} onSeek={onSeek} />
                  </li>
                ))}
              </ul>
            </div>
          ) : null,
        )}
        <div>
          <p className="text-xs font-medium text-slate-500 uppercase">Measured from the transcript</p>
          {m.available ? (
            <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs sm:grid-cols-3">
              <dt className="text-slate-500">Agent talk share</dt>
              <dd>{m.agent_talk_share == null ? "—" : `${Math.round(m.agent_talk_share * 100)}%`}</dd>
              <dt className="text-slate-500">Longest agent monologue</dt>
              <dd>{formatDuration((m.longest_agent_monologue_ms ?? 0) / 1000)}</dd>
              <dt className="text-slate-500">Silences over 3 s</dt>
              <dd>{m.silences?.count ?? 0}</dd>
              <dt className="text-slate-500">Average response</dt>
              <dd>{m.agent_response_ms?.average == null ? "—" : `${(m.agent_response_ms.average / 1000).toFixed(1)} s`}</dd>
              <dt className="text-slate-500">Talked over the customer</dt>
              <dd>{m.agent_interruptions ?? 0}×</dd>
              <dt className="text-slate-500">Agent pace</dt>
              <dd>{m.agent_words_per_minute == null ? "—" : `${m.agent_words_per_minute} words/min`}</dd>
            </dl>
          ) : (
            <p className="text-xs text-slate-500">{NOT_AVAILABLE[m.reason ?? ""] ?? "Not available for this call."}</p>
          )}
        </div>
      </Card>

      {phrases.length > 0 && (
        <Card title="Tracked phrases">
          <ul className="space-y-1">
            {phrases.map((p) => (
              <li key={p.phrase} className="flex flex-wrap items-baseline gap-2">
                <span className="font-medium">“{p.phrase}”</span>
                {p.count === 0 ? (
                  <span className="text-xs text-slate-500">not said</span>
                ) : (
                  <>
                    <span className="text-xs text-slate-600">
                      {p.count}× ({Object.entries(p.by_speaker).map(([who, n]) => `${who} ${n}`).join(", ")})
                    </span>
                    {p.first_at_ms !== null && (
                      <button type="button" className="font-mono text-xs text-indigo-700 hover:underline" onClick={() => onSeek(p.first_at_ms!)}>
                        {clock(p.first_at_ms)}
                      </button>
                    )}
                  </>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

export function InsightsPanel({ call, onSeek }: { call: CallDetail; onSeek(ms: number): void }) {
  const insights = useQuery({
    queryKey: ["calls", call.id, "insights"],
    queryFn: () => callsApi.insights(call.id),
    enabled: call.has_insights,
  });
  // The transcript (shared cache with the transcript panel) gives each line's time.
  const transcript = useQuery({
    queryKey: ["calls", call.id, "transcript"],
    queryFn: () => callsApi.transcript(call.id),
    enabled: call.has_insights && call.has_transcript,
  });
  if (!call.has_insights) return null;
  const times = new Map((transcript.data?.segments ?? []).map((s) => [s.idx, s.start_ms]));
  const i = insights.data;
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5" aria-label="AI insights">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold">AI insights</h2>
        {i && (
          <p className="text-xs text-slate-500">
            {i.model} · prompt {i.prompt_version}
            {i.estimated_cost_usd !== null && ` · about $${i.estimated_cost_usd}`}
          </p>
        )}
      </div>
      <p className="mt-2 text-xs text-slate-600">
        AI-generated assessment, not verified facts. Only quotes found in the transcript are shown as evidence.
        {i && i.evidence_dropped > 0 && ` ${i.evidence_dropped} unsupported item${i.evidence_dropped === 1 ? " was" : "s were"} left out.`}
      </p>
      {i?.is_test_data && (
        <p role="note" className="mt-3 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          Test data: produced by the development mock model, not by a real AI model.
        </p>
      )}
      <div className="mt-4">
        <ErrorAlert error={insights.error} />
        {insights.isPending ? <p className="text-sm text-slate-600">Loading insights…</p> : i && <Body insight={i} times={times} onSeek={onSeek} />}
      </div>
    </section>
  );
}
