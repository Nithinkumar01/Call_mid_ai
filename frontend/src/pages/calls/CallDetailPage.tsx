import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useAuth } from "../../auth/AuthContext";
import { Button, ErrorAlert } from "../../components/ui";
import { callsApi } from "../../services/calls";
import { LANGUAGES } from "../../types/auth";
import type { CallDetail, Playback, SpeakerRole, Transcript } from "../../types/calls";
import { StatusBadge } from "./CallsPage";
import { EvaluationPanel } from "./EvaluationPanel";
import { InsightsPanel } from "./InsightsPanel";
import { qaApi } from "../../services/qa";
import { formatBytes, formatDateTime, formatDuration } from "./format";

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium tracking-wide text-slate-500 uppercase">{label}</dt>
      <dd className="mt-1 text-sm text-slate-900">{children}</dd>
    </div>
  );
}

function StatusExplanation({ call }: { call: CallDetail }) {
  if (call.status === "failed") {
    return (
      <div role="alert" className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
        <p className="font-medium">{call.failure_message ?? "This call couldn't be processed."}</p>
        {call.failure_code === "duplicate_recording" && typeof call.failure_details?.existing_call_id === "string" && (
          <Link className="mt-1 inline-block underline" to={`/calls/${call.failure_details.existing_call_id}`}>
            Open the existing call
          </Link>
        )}
      </div>
    );
  }
  const text: Partial<Record<CallDetail["status"], string>> = {
    uploading: "The upload hasn't finished yet.",
    uploaded: "We're checking that the file is valid audio. This usually takes a few seconds.",
    queued:
      "The recording is valid and stored securely, and is waiting for transcription. If no transcription model has been chosen yet, a platform admin selects one in AI settings; waiting calls are then transcribed automatically.",
    transcribing: "Transcribing the recording. This page updates by itself.",
    transcribed:
      "The transcript is ready. It will be analysed by AI once an analysis model is selected in the platform's AI settings.",
    analyzing: "Analysing the transcript. This page updates by itself.",
    analyzed:
      "AI analysis is ready. The call is scored automatically once your organization has a default QA scorecard.",
    evaluating: "Scoring the call against your QA scorecard. This page updates by itself.",
  };
  if (call.status === "analyzed" && call.failure_message) return null; // shown in the QA panel
  if (call.status === "transcribed" && call.failure_message) {
    // Analysis failed, but the transcript is fine: say why, without calling the call failed.
    return (
      <p role="alert" className="rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
        AI analysis didn&apos;t complete: {call.failure_message} The transcript below is unaffected.
      </p>
    );
  }
  const message = text[call.status];
  return message ? (
    <p className="rounded-md border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">{message}</p>
  ) : null;
}

interface SeekRequest {
  ms: number;
  nonce: number; // the same position can be requested twice
}

/** Owns the <audio> element; applies seek requests once the media is ready. */
function AudioPlayer({ url, seek }: { url: string; seek: SeekRequest | null }) {
  const ref = useRef<HTMLAudioElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || !seek) return;
    const apply = () => {
      el.currentTime = seek.ms / 1000;
      void el.play().catch(() => undefined);
    };
    if (el.readyState >= 1) {
      apply();
      return;
    }
    el.addEventListener("loadedmetadata", apply, { once: true });
    return () => el.removeEventListener("loadedmetadata", apply);
  }, [seek]);
  return (
    <audio ref={ref} controls autoPlay src={url} className="w-full" aria-label="Call recording">
      Your browser can&apos;t play this recording.
    </audio>
  );
}

/** The short-lived playback link is requested only when needed (REC-06). */
function usePlayer(call: CallDetail) {
  const [playback, setPlayback] = useState<Playback | null>(null);
  const [seekRequest, setSeekRequest] = useState<SeekRequest | null>(null);
  const load = useMutation({
    mutationFn: () => callsApi.playback(call.id),
    onSuccess: setPlayback,
  });
  function seek(ms: number) {
    setSeekRequest({ ms, nonce: Date.now() });
    if (!playback && !load.isPending) load.mutate();
  }
  return { playback, load, seek, seekRequest };
}

type PlayerState = ReturnType<typeof usePlayer>;

function Player({ call, player }: { call: CallDetail; player: PlayerState }) {
  const recording = call.recording;
  if (!recording) return null;
  if (recording.status === "purged") {
    return (
      <p className="text-sm text-slate-600">
        {recording.purge_reason === "retention"
          ? `The audio was deleted on ${formatDateTime(recording.purged_at)} under your organization's retention policy.`
          : "The audio for this call has been deleted."}
      </p>
    );
  }
  if (!call.can_play) return null;
  const { playback, load } = player;
  return (
    <div className="space-y-2">
      <ErrorAlert error={load.error} />
      {playback ? (
        <>
          {/* The link expires after a few minutes; every playback is recorded in the audit log. */}
          <AudioPlayer url={playback.url} seek={player.seekRequest} />
          <p className="text-xs text-slate-500">
            This secure link expires at {new Date(playback.expires_at).toLocaleTimeString()}.
          </p>
        </>
      ) : (
        <Button onClick={() => load.mutate()} disabled={load.isPending}>
          {load.isPending ? "Loading…" : "Play recording"}
        </Button>
      )}
    </div>
  );
}

const SPEAKER_STYLE: Record<SpeakerRole, string> = {
  agent: "bg-indigo-50 text-indigo-700",
  customer: "bg-amber-50 text-amber-800",
  unknown: "bg-slate-100 text-slate-600",
};
const SPEAKER_NOTE: Record<Transcript["speaker_source"], string> = {
  channel: "Speakers come from the stereo recording: one channel per party.",
  provider: "Speakers were separated by the model; who is the agent is estimated.",
  none: "This model doesn't separate speakers.",
};

function clock(ms: number): string {
  const total = Math.floor(ms / 1000);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function TranscriptPanel({ call, player }: { call: CallDetail; player: PlayerState }) {
  const transcript = useQuery({
    queryKey: ["calls", call.id, "transcript"],
    queryFn: () => callsApi.transcript(call.id),
    enabled: call.has_transcript,
  });
  if (!call.has_transcript) return null;
  if (transcript.isPending) return <p className="text-sm text-slate-600">Loading transcript…</p>;
  if (transcript.error) return <ErrorAlert error={transcript.error} />;
  const t = transcript.data;
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5" aria-label="Transcript">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold">Transcript</h2>
        <p className="text-xs text-slate-500">
          {t.language ? `${LANGUAGES[t.language] ?? t.language} · ` : ""}
          {t.word_count} words · {t.model || t.provider} ({t.profile})
        </p>
      </div>
      {t.is_test_data && (
        <p role="note" className="mt-3 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          Test data: produced by the development test provider, not by a real speech-to-text model.
        </p>
      )}
      <p className="mt-2 text-xs text-slate-500">{SPEAKER_NOTE[t.speaker_source]}</p>
      <ol className="mt-3 max-h-[28rem] space-y-1 overflow-y-auto">
        {t.segments.map((s) => (
          <li key={s.idx}>
            <button
              type="button"
              disabled={!call.can_play}
              onClick={() => player.seek(s.start_ms)}
              className="flex w-full gap-3 rounded-md px-2 py-1.5 text-left text-sm hover:bg-slate-50 disabled:cursor-default"
              aria-label={`${clock(s.start_ms)} ${s.speaker}: ${s.text}`}
            >
              <span className="w-12 shrink-0 font-mono text-xs text-slate-500">{clock(s.start_ms)}</span>
              <span className={`h-fit shrink-0 rounded px-1.5 text-xs font-medium capitalize ${SPEAKER_STYLE[s.speaker]}`}>
                {s.speaker}
              </span>
              <span className="text-slate-900">{s.text}</span>
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function CallDetailPage() {
  const { callId = "" } = useParams();
  const { can } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const call = useQuery({
    queryKey: ["calls", callId],
    queryFn: () => callsApi.get(callId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "uploading" || status === "uploaded" || status === "transcribing" || status === "analyzing" || status === "evaluating"
        ? 2000
        : false;
    },
  });
  const remove = useMutation({
    mutationFn: () => callsApi.remove(callId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["calls"] });
      void navigate("/calls");
    },
  });

  if (call.isPending) return <p className="text-sm text-slate-600">Loading…</p>;
  if (call.error) {
    return (
      <div className="space-y-4">
        <ErrorAlert error={call.error} />
        <Link to="/calls" className="text-sm text-indigo-700 hover:underline">
          Back to calls
        </Link>
      </div>
    );
  }
  return <CallView call={call.data} canDelete={can("calls:delete")} remove={remove} />;
}

function CallView({
  call: c,
  canDelete,
  remove,
}: {
  call: CallDetail;
  canDelete: boolean;
  remove: { isPending: boolean; error: unknown; mutate(): void };
}) {
  const queryClient = useQueryClient();
  const player = usePlayer(c);
  const reprocess = useMutation({
    mutationFn: () => callsApi.reprocess(c.id),
    onSuccess: async (updated) => {
      queryClient.setQueryData(["calls", c.id], updated);
      await queryClient.invalidateQueries({ queryKey: ["calls", c.id, "transcript"] });
    },
  });
  const reanalyze = useMutation({
    mutationFn: () => callsApi.reanalyze(c.id),
    onSuccess: async (updated) => {
      queryClient.setQueryData(["calls", c.id], updated);
      await queryClient.invalidateQueries({ queryKey: ["calls", c.id, "insights"] });
    },
  });
  const reevaluate = useMutation({
    mutationFn: () => qaApi.reevaluate(c.id),
    onSuccess: async (updated) => {
      queryClient.setQueryData(["calls", c.id], updated);
      await queryClient.invalidateQueries({ queryKey: ["calls", c.id, "evaluation"] });
    },
  });
  const rec = c.recording;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link to="/calls" className="text-sm text-indigo-700 hover:underline">
            ← Calls
          </Link>
          <h1 className="mt-2 text-2xl font-semibold">
            {c.direction === "inbound" ? "Inbound" : "Outbound"} call with {c.agent.full_name}
          </h1>
          <p className="mt-1 flex items-center gap-2 text-sm text-slate-600">
            <StatusBadge status={c.status} /> {formatDateTime(c.started_at ?? c.created_at)}
          </p>
        </div>
        <div className="flex gap-2">
        {c.can_reanalyze && (
          <Button variant="secondary" disabled={reanalyze.isPending} onClick={() => reanalyze.mutate()}>
            {reanalyze.isPending ? "Starting…" : c.has_insights ? "Analyse again" : "Analyse now"}
          </Button>
        )}
        {c.can_reevaluate && (
          <Button variant="secondary" disabled={reevaluate.isPending} onClick={() => reevaluate.mutate()}>
            {reevaluate.isPending ? "Starting…" : c.has_evaluation ? "Score again" : "Score now"}
          </Button>
        )}
        {c.can_reprocess && (
          <Button variant="secondary" disabled={reprocess.isPending} onClick={() => reprocess.mutate()}>
            {reprocess.isPending ? "Starting…" : c.has_transcript ? "Transcribe again" : "Transcribe now"}
          </Button>
        )}
        {canDelete && (
          <Button
            variant="danger"
            disabled={remove.isPending}
            onClick={() => {
              if (window.confirm("Delete this call and its audio? This can't be undone.")) remove.mutate();
            }}
          >
            Delete call
          </Button>
        )}
        </div>
      </header>
      <ErrorAlert error={remove.error ?? reprocess.error ?? reanalyze.error ?? reevaluate.error} />
      <StatusExplanation call={c} />

      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <h2 className="text-base font-semibold">Recording</h2>
        <div className="mt-3">
          <Player call={c} player={player} />
        </div>
        {rec && (
          <dl className="mt-4 grid gap-4 sm:grid-cols-3">
            <Field label="File">{rec.original_filename}</Field>
            <Field label="Size">{formatBytes(rec.size_bytes ?? rec.declared_size_bytes)}</Field>
            <Field label="Length">{formatDuration(rec.duration_seconds)}</Field>
            <Field label="Format">{[rec.container_format, rec.codec].filter(Boolean).join(" · ") || "—"}</Field>
            <Field label="Channels">
              {rec.channels === null ? "—" : rec.channels === 1 ? "Mono" : rec.channels === 2 ? "Stereo" : rec.channels}
            </Field>
            <Field label="Sample rate">{rec.sample_rate ? `${rec.sample_rate / 1000} kHz` : "—"}</Field>
          </dl>
        )}
      </section>

      <InsightsPanel call={c} onSeek={player.seek} />

      <EvaluationPanel call={c} onSeek={player.seek} />

      <TranscriptPanel call={c} player={player} />

      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <h2 className="text-base font-semibold">Details</h2>
        <dl className="mt-4 grid gap-4 sm:grid-cols-3">
          <Field label="Agent">{c.agent.full_name}</Field>
          <Field label="Team">{c.team?.name ?? "—"}</Field>
          <Field label="Language">{c.language ? (LANGUAGES[c.language] ?? c.language) : "Not specified"}</Field>
          <Field label="Customer reference">{c.customer_ref ?? "—"}</Field>
          <Field label="External ID">{c.external_id ?? "—"}</Field>
          <Field label="Tags">{c.tags.length ? c.tags.join(", ") : "—"}</Field>
          <Field label="Uploaded by">
            {c.uploaded_by.full_name} · {formatDateTime(c.created_at)}
          </Field>
          <Field label="Recording consent">
            Confirmed by {c.consent_confirmed_by.full_name} · {formatDateTime(c.consent_confirmed_at)}
          </Field>
        </dl>
      </section>
    </div>
  );
}
