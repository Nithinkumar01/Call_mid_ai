import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";

import { useAuth } from "../../auth/AuthContext";
import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, SelectField, TextField } from "../../components/ui";
import { callsApi, sendFile, UploadAbortedError } from "../../services/calls";
import { usersApi } from "../../services/users";
import { LANGUAGES } from "../../types/auth";
import type { CallDetail, Direction } from "../../types/calls";
import { fileExtension, formatBytes, localInputToIso } from "./format";

type Stage = "form" | "sending" | "finishing";

export function UploadCallDialog({
  onClose,
  onUploaded,
}: {
  onClose(): void;
  onUploaded(call: CallDetail): void;
}) {
  const { user, can } = useAuth();
  const queryClient = useQueryClient();
  const canPickAgent = can("users:read");
  const options = useQuery({ queryKey: ["calls", "upload-options"], queryFn: callsApi.options });
  const agents = useQuery({
    queryKey: ["users", "agents"],
    queryFn: () => usersApi.list({ role: "agent", status: "active", page_size: 100 }),
    enabled: canPickAgent,
  });

  const [agentId, setAgentId] = useState(canPickAgent ? "" : (user?.id ?? ""));
  const [file, setFile] = useState<File | null>(null);
  const [direction, setDirection] = useState<Direction>("inbound");
  const [startedAt, setStartedAt] = useState("");
  const [customerRef, setCustomerRef] = useState("");
  const [language, setLanguage] = useState("");
  const [tags, setTags] = useState("");
  const [consent, setConsent] = useState(false);
  const [stage, setStage] = useState<Stage>("form");
  const [progress, setProgress] = useState(0);
  const [fileError, setFileError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);

  const opts = options.data;

  function chooseFile(next: File | null) {
    setFile(next);
    setFileError(null);
    if (!next || !opts) return;
    if (!opts.extensions.includes(fileExtension(next.name))) {
      setFileError(`Choose an audio file: ${opts.extensions.map((e) => `.${e}`).join(", ")}.`);
    } else if (opts.max_file_bytes !== null && next.size > opts.max_file_bytes) {
      setFileError(`Files can be at most ${formatBytes(opts.max_file_bytes)} on your plan.`);
    }
  }

  const upload = useMutation({
    mutationFn: async () => {
      if (!file || !opts) throw new Error("Choose a file first.");
      const ticket = await callsApi.startUpload({
        agent_id: agentId,
        file_name: file.name,
        content_type: file.type,
        size_bytes: file.size,
        direction,
        started_at: localInputToIso(startedAt),
        customer_ref: customerRef.trim() || undefined,
        language: language || undefined,
        tags: tags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
        consent_confirmed: true,
        consent_statement_version: opts.consent_statement_version,
      });
      abort.current = new AbortController();
      setStage("sending");
      try {
        await sendFile(ticket, file, setProgress, abort.current.signal);
      } catch (error) {
        // The file never fully arrived: cancel, so the call doesn't linger as "uploading".
        await callsApi.cancel(ticket.call_id).catch(() => undefined);
        throw error;
      }
      setStage("finishing");
      return callsApi.complete(ticket.call_id);
    },
    onSuccess: async (call) => {
      await queryClient.invalidateQueries({ queryKey: ["calls"] });
      onUploaded(call);
    },
    onError: async () => {
      setStage("form");
      setProgress(0);
      await queryClient.invalidateQueries({ queryKey: ["calls"] });
    },
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (ready) upload.mutate();
  }

  function close() {
    if (stage === "sending") abort.current?.abort();
    else if (stage === "form") onClose();
  }

  const busy = stage !== "form";
  const ready = !!opts && !!agentId && !!file && !fileError && consent && !busy;
  const allowed = opts?.allowed_languages ?? [];

  return (
    <Modal
      title="Upload a call recording"
      description="The file goes straight to secure storage. We then check that it is real audio."
      onClose={close}
    >
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <ErrorAlert error={options.error ?? agents.error ?? (upload.error instanceof UploadAbortedError ? null : upload.error)} />
        {opts?.minutes_remaining === 0 && (
          <p role="alert" className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900">
            You&apos;ve used all of this month&apos;s call minutes on your plan.
          </p>
        )}
        {canPickAgent ? (
          <SelectField label="Agent" value={agentId} onChange={(e) => setAgentId(e.target.value)} disabled={busy}>
            <option value="">Choose the agent on this call</option>
            {agents.data?.items.map((a) => (
              <option key={a.id} value={a.id}>
                {a.full_name}
                {a.team ? ` · ${a.team.name}` : ""}
              </option>
            ))}
          </SelectField>
        ) : (
          <p className="text-sm text-slate-700">Agent: {user?.full_name} (you)</p>
        )}

        <div>
          <label htmlFor="call-file" className="block text-sm font-medium text-slate-800">
            Recording
          </label>
          <input
            id="call-file"
            type="file"
            accept={opts?.extensions.map((e) => `.${e}`).join(",")}
            disabled={busy}
            onChange={(e) => chooseFile(e.target.files?.[0] ?? null)}
            aria-describedby="call-file-hint"
            className="mt-1 block w-full text-sm"
          />
          <p id="call-file-hint" className="mt-1 text-xs text-slate-500">
            {opts
              ? `${opts.extensions.map((e) => e.toUpperCase()).join(", ")}; up to ${
                  opts.max_file_bytes === null ? "any size" : formatBytes(opts.max_file_bytes)
                } and ${opts.max_duration_minutes} minutes.`
              : "Loading…"}
            {file && !fileError && ` Selected: ${file.name} (${formatBytes(file.size)}).`}
          </p>
          {fileError && <p className="mt-1 text-xs text-red-700">{fileError}</p>}
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField
            label="Direction"
            value={direction}
            onChange={(e) => setDirection(e.target.value as Direction)}
            disabled={busy}
          >
            <option value="inbound">Inbound</option>
            <option value="outbound">Outbound</option>
          </SelectField>
          <TextField
            label="Call started (optional)"
            type="datetime-local"
            value={startedAt}
            onChange={(e) => setStartedAt(e.target.value)}
            disabled={busy}
          />
          <TextField
            label="Customer reference (optional)"
            value={customerRef}
            onChange={(e) => setCustomerRef(e.target.value)}
            hint="Your CRM or ticket ID — not a phone number or email."
            maxLength={64}
            disabled={busy}
          />
          <SelectField label="Language (optional)" value={language} onChange={(e) => setLanguage(e.target.value)} disabled={busy}>
            <option value="">Not specified</option>
            {allowed.map((code) => (
              <option key={code} value={code}>
                {LANGUAGES[code] ?? code}
              </option>
            ))}
          </SelectField>
        </div>
        <TextField
          label="Tags (optional)"
          value={tags}
          onChange={(e) => setTags(e.target.value)}
          hint="Separate with commas, e.g. billing, escalation."
          disabled={busy}
        />

        <label className="flex gap-3 rounded-md border border-slate-200 bg-slate-50 p-3 text-sm">
          <input
            type="checkbox"
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
            disabled={busy}
            className="mt-0.5"
          />
          <span>
            {opts?.consent_statement ?? "Loading the consent statement…"}
            <span className="mt-1 block text-xs text-slate-500">
              Your confirmation is recorded with your name and the time.
            </span>
          </span>
        </label>

        {busy && (
          <div>
            <div
              role="progressbar"
              aria-label="Upload progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(progress * 100)}
              className="h-2 overflow-hidden rounded bg-slate-200"
            >
              <div className="h-full bg-indigo-600 transition-all" style={{ width: `${progress * 100}%` }} />
            </div>
            <p className="mt-1 text-xs text-slate-600">
              {stage === "sending" ? `Uploading… ${Math.round(progress * 100)}%` : "Checking the file…"}
            </p>
          </div>
        )}

        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={close} disabled={stage === "finishing"}>
            {stage === "sending" ? "Cancel upload" : "Close"}
          </Button>
          <Button type="submit" disabled={!ready}>
            {busy ? "Uploading…" : "Upload"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
