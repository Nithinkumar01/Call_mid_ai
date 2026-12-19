import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useAuth } from "../../auth/AuthContext";
import { Button, ErrorAlert } from "../../components/ui";
import { callsApi } from "../../services/calls";
import { LANGUAGES } from "../../types/auth";
import type { CallDetail, Playback } from "../../types/calls";
import { StatusBadge } from "./CallsPage";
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
      "The recording is valid and stored securely. Transcription and AI analysis arrive in a later release; this call will be processed then.",
  };
  const message = text[call.status];
  return message ? (
    <p className="rounded-md border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">{message}</p>
  ) : null;
}

function Player({ call }: { call: CallDetail }) {
  const [playback, setPlayback] = useState<Playback | null>(null);
  const load = useMutation({ mutationFn: () => callsApi.playback(call.id), onSuccess: setPlayback });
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
  return (
    <div className="space-y-2">
      <ErrorAlert error={load.error} />
      {playback ? (
        <>
          {/* The link expires after a few minutes; every playback is recorded in the audit log. */}
          <audio controls autoPlay src={playback.url} className="w-full" aria-label="Call recording">
            Your browser can&apos;t play this recording.
          </audio>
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
      return status === "uploading" || status === "uploaded" ? 2000 : false;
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
  const c = call.data;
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
        {can("calls:delete") && (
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
      </header>
      <ErrorAlert error={remove.error} />
      <StatusExplanation call={c} />

      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <h2 className="text-base font-semibold">Recording</h2>
        <div className="mt-3">
          <Player call={c} />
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
