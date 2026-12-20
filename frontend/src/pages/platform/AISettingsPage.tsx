import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, SelectField, SuccessAlert, TextField } from "../../components/ui";
import { aiSettingsApi } from "../../services/organization";
import {
  PRESETS,
  type ProfileTestResult,
  type TranscriptionProfile,
  type TranscriptionSettings,
} from "../../types/ai";

function capabilities(p: TranscriptionProfile): string {
  if (p.provider === "test") return "Test data only";
  const parts = [p.supports_timestamps ? "Timestamps" : "Text only"];
  if (p.supports_speakers) parts.push("speakers");
  return parts.join(" + ");
}

function parseExtras(text: string): Record<string, string> {
  const extras: Record<string, string> = {};
  for (const line of text.split("\n")) {
    const [key, ...rest] = line.split("=");
    if (key?.trim()) extras[key.trim()] = rest.join("=").trim();
  }
  return extras;
}

function ProfileDialog({
  initial,
  keyNames,
  testAllowed,
  takenNames,
  onSave,
  onClose,
}: {
  initial: TranscriptionProfile;
  keyNames: string[];
  testAllowed: boolean;
  takenNames: string[];
  onSave(profile: TranscriptionProfile): void;
  onClose(): void;
}) {
  const [p, setP] = useState<TranscriptionProfile>(initial);
  const [extras, setExtras] = useState(
    Object.entries(initial.extra_params)
      .map(([k, v]) => `${k}=${v}`)
      .join("\n"),
  );
  const [result, setResult] = useState<ProfileTestResult | null>(null);
  const check = useMutation({
    mutationFn: () => aiSettingsApi.testProfile({ ...p, extra_params: parseExtras(extras) }),
    onSuccess: setResult,
  });
  const set = <K extends keyof TranscriptionProfile>(key: K, value: TranscriptionProfile[K]) =>
    setP((current) => ({ ...current, [key]: value }));
  const isTest = p.provider === "test";
  const nameTaken = takenNames.includes(p.name);
  const nameValid = /^[a-z0-9][a-z0-9-]{0,39}$/.test(p.name);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (nameValid && !nameTaken) onSave({ ...p, extra_params: parseExtras(extras) });
  }

  return (
    <Modal title="Transcription model" description="Saved models appear in the list; choose which one is used." onClose={onClose}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField label="Display name" value={p.label} onChange={(e) => set("label", e.target.value)} />
          <TextField
            label="ID"
            value={p.name}
            onChange={(e) => set("name", e.target.value.toLowerCase())}
            error={!nameValid ? "Lowercase letters, digits and dashes" : nameTaken ? "Another model uses this ID" : undefined}
          />
        </div>
        <SelectField label="Provider type" value={p.provider} onChange={(e) => set("provider", e.target.value as TranscriptionProfile["provider"])}>
          <option value="openai_compatible">OpenAI-compatible API (OpenAI, Hugging Face, self-hosted)</option>
          {testAllowed && <option value="test">Test provider (development only)</option>}
        </SelectField>
        {!isTest && (
          <>
            <TextField
              label="API base URL"
              value={p.base_url}
              onChange={(e) => set("base_url", e.target.value)}
              hint="The service's /v1 address; requests go to {base}/audio/transcriptions."
            />
            <TextField label="Model" value={p.model} onChange={(e) => set("model", e.target.value)} />
            <TextField
              label="API key variable"
              value={p.api_key_env ?? ""}
              onChange={(e) => set("api_key_env", e.target.value.trim() ? e.target.value.trim().toUpperCase() : null)}
              list="ai-key-names"
              hint="Name only, starting with AI_KEY_. Put the key itself in the server's .env file. Leave empty if the server needs no key."
            />
            <datalist id="ai-key-names">
              {keyNames.map((k) => (
                <option key={k} value={k} />
              ))}
            </datalist>
            <div className="grid gap-4 sm:grid-cols-2">
              <SelectField
                label="Response format"
                value={p.response_format}
                onChange={(e) => set("response_format", e.target.value as TranscriptionProfile["response_format"])}
              >
                <option value="diarized_json">diarized_json (speakers + timestamps)</option>
                <option value="verbose_json">verbose_json (timestamps)</option>
                <option value="json">json (text only)</option>
              </SelectField>
              <SelectField
                label="Language hint sent as"
                value={p.language_param}
                onChange={(e) => set("language_param", e.target.value as TranscriptionProfile["language_param"])}
              >
                <option value="language">language</option>
                <option value="languages">languages[]</option>
                <option value="none">not sent</option>
              </SelectField>
              <TextField
                label="Max upload (MB)"
                type="number"
                min={1}
                value={p.max_upload_mb}
                onChange={(e) => set("max_upload_mb", Number(e.target.value))}
              />
              <TextField
                label="Timeout (seconds)"
                type="number"
                min={10}
                value={p.timeout_seconds}
                onChange={(e) => set("timeout_seconds", Number(e.target.value))}
              />
            </div>
            <label className="block text-sm font-medium text-slate-800" htmlFor="extras">
              Extra parameters (one key=value per line)
            </label>
            <textarea
              id="extras"
              value={extras}
              onChange={(e) => setExtras(e.target.value)}
              rows={2}
              className="block w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-sm"
            />
          </>
        )}
        <div className="flex flex-wrap gap-4 text-sm">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={p.supports_timestamps} onChange={(e) => set("supports_timestamps", e.target.checked)} />
            Returns timestamps
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={p.supports_speakers} onChange={(e) => set("supports_speakers", e.target.checked)} />
            Separates speakers
          </label>
          <TextField
            label="Chunk length (minutes)"
            type="number"
            min={1}
            value={p.chunk_minutes}
            onChange={(e) => set("chunk_minutes", Number(e.target.value))}
          />
        </div>
        <TextField label="Notes" value={p.notes} onChange={(e) => set("notes", e.target.value)} />

        <ErrorAlert error={check.error} />
        {result && (
          <div
            role="status"
            className={`rounded-md border px-4 py-3 text-sm ${
              result.ok ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-red-200 bg-red-50 text-red-800"
            }`}
          >
            {result.ok ? "Working" : "Not working"}: {result.message} ({result.latency_ms} ms)
          </div>
        )}
        <div className="flex justify-between gap-2 pt-2">
          <Button variant="secondary" onClick={() => check.mutate()} disabled={check.isPending}>
            {check.isPending ? "Testing…" : "Test connection"}
          </Button>
          <div className="flex gap-2">
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!nameValid || nameTaken}>
              Save model
            </Button>
          </div>
        </div>
      </form>
    </Modal>
  );
}

export function AISettingsPage() {
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: ["platform", "ai"], queryFn: aiSettingsApi.transcription });
  const [editing, setEditing] = useState<{ profile: TranscriptionProfile; index: number | null } | null>(null);
  const [choosing, setChoosing] = useState(false);
  const save = useMutation({
    mutationFn: aiSettingsApi.saveTranscription,
    onSuccess: (data) => queryClient.setQueryData(["platform", "ai"], data),
  });
  const data = query.data;
  const settings = data?.settings;
  const keyStatus = Object.fromEntries((data?.status ?? []).map((s) => [s.name, s.key_configured]));

  function store(next: TranscriptionSettings) {
    save.mutate(next);
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">AI settings</h1>
          <p className="mt-1 text-sm text-slate-600">
            Choose the speech-to-text model used for every new transcription. AI analysis models are added here in
            the next phase.
          </p>
        </div>
        <Button onClick={() => setChoosing(true)} disabled={!settings}>
          Add model
        </Button>
      </header>
      <p className="rounded-md border border-slate-200 bg-white px-4 py-3 text-sm text-slate-700">
        API keys never pass through the browser. Put each key in the server&apos;s <code>.env</code> file as{" "}
        <code>AI_KEY_&lt;NAME&gt;</code> and restart the API and worker; here you only name the variable.
      </p>
      <ErrorAlert error={query.error ?? save.error} />
      {save.isSuccess && <SuccessAlert>Saved. New transcriptions use the selected model.</SuccessAlert>}

      {settings && (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
              <tr>
                <th scope="col" className="px-4 py-3">In use</th>
                <th scope="col" className="px-4 py-3">Model</th>
                <th scope="col" className="px-4 py-3">Returns</th>
                <th scope="col" className="px-4 py-3">API key</th>
                <th scope="col" className="px-4 py-3"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              <tr>
                <td className="px-4 py-3">
                  <input
                    type="radio"
                    name="active"
                    aria-label="No model (transcription off)"
                    checked={settings.active_profile === null}
                    onChange={() => store({ ...settings, active_profile: null })}
                  />
                </td>
                <td colSpan={4} className="px-4 py-3 text-slate-600">
                  None — transcription is off; calls wait at “Waiting for transcription”.
                </td>
              </tr>
              {settings.profiles.map((p, index) => (
                <tr key={p.name}>
                  <td className="px-4 py-3">
                    <input
                      type="radio"
                      name="active"
                      aria-label={`Use ${p.label}`}
                      checked={settings.active_profile === p.name}
                      onChange={() => store({ ...settings, active_profile: p.name })}
                    />
                  </td>
                  <td className="px-4 py-3">
                    <p className="font-medium">{p.label}</p>
                    <p className="text-slate-500">{p.provider === "test" ? "Test provider" : `${p.model} · ${p.base_url}`}</p>
                    {p.notes && <p className="text-xs text-amber-700">{p.notes}</p>}
                  </td>
                  <td className="px-4 py-3">{capabilities(p)}</td>
                  <td className="px-4 py-3">
                    {p.api_key_env === null ? (
                      "Not needed"
                    ) : keyStatus[p.name] ? (
                      <span className="text-emerald-700">{p.api_key_env} is set</span>
                    ) : (
                      <span className="text-red-700">{p.api_key_env} is missing</span>
                    )}
                  </td>
                  <td className="px-4 py-3 text-right whitespace-nowrap">
                    <Button variant="secondary" onClick={() => setEditing({ profile: p, index })}>
                      Edit
                    </Button>{" "}
                    <Button
                      variant="danger"
                      onClick={() =>
                        store({
                          active_profile: settings.active_profile === p.name ? null : settings.active_profile,
                          profiles: settings.profiles.filter((_, i) => i !== index),
                        })
                      }
                    >
                      Remove
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {choosing && data && (
        <Modal title="Add a transcription model" description="Pick a starting point; you can change every field." onClose={() => setChoosing(false)}>
          <ul className="space-y-2">
            {PRESETS.filter((preset) => preset.profile.provider !== "test" || data.test_provider_allowed).map((preset) => (
              <li key={preset.id}>
                <button
                  type="button"
                  className="w-full rounded-md border border-slate-200 px-4 py-3 text-left hover:bg-slate-50"
                  onClick={() => {
                    setChoosing(false);
                    setEditing({ profile: preset.profile, index: null });
                  }}
                >
                  <span className="block font-medium">{preset.title}</span>
                  <span className="block text-xs text-slate-600">{preset.summary}</span>
                </button>
              </li>
            ))}
          </ul>
        </Modal>
      )}

      {editing && settings && data && (
        <ProfileDialog
          initial={editing.profile}
          keyNames={data.available_key_names}
          testAllowed={data.test_provider_allowed}
          takenNames={settings.profiles.filter((_, i) => i !== editing.index).map((p) => p.name)}
          onClose={() => setEditing(null)}
          onSave={(profile) => {
            const profiles = [...settings.profiles];
            if (editing.index === null) profiles.push(profile);
            else profiles[editing.index] = profile;
            const renamed = editing.index !== null && settings.profiles[editing.index]?.name === settings.active_profile;
            store({ profiles, active_profile: renamed ? profile.name : settings.active_profile });
            setEditing(null);
          }}
        />
      )}
    </div>
  );
}
