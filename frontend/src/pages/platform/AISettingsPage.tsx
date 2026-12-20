import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, SelectField, SuccessAlert, TextField } from "../../components/ui";
import { aiSettingsApi } from "../../services/organization";
import {
  ANALYSIS_PRESETS,
  PRESETS,
  type AnalysisProfile,
  type AnalysisSettings,
  type AnalysisTestResult,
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

function TranscriptionProfileDialog({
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

interface ProfileLike {
  name: string;
  label: string;
  provider: string;
  model: string;
  base_url: string;
  api_key_env: string | null;
  notes: string;
}

/** The list of saved models with the "in use" choice; shared by both sections. */
function ModelTable<P extends ProfileLike>({
  title,
  profiles,
  active,
  keyStatus,
  offText,
  returns,
  onSelect,
  onEdit,
  onRemove,
}: {
  title: string;
  profiles: P[];
  active: string | null;
  keyStatus: Record<string, boolean>;
  offText: string;
  returns(profile: P): string;
  onSelect(name: string | null): void;
  onEdit(index: number): void;
  onRemove(index: number): void;
}) {
  return (
    <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
      <table className="min-w-full divide-y divide-slate-200 text-sm" aria-label={title}>
        <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
          <tr>
            <th scope="col" className="px-4 py-3">In use</th>
            <th scope="col" className="px-4 py-3">Model</th>
            <th scope="col" className="px-4 py-3">Details</th>
            <th scope="col" className="px-4 py-3">API key</th>
            <th scope="col" className="px-4 py-3"><span className="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-200">
          <tr>
            <td className="px-4 py-3">
              <input
                type="radio"
                name={`${title}-active`}
                aria-label={`No ${title.toLowerCase()} (off)`}
                checked={active === null}
                onChange={() => onSelect(null)}
              />
            </td>
            <td colSpan={4} className="px-4 py-3 text-slate-600">
              {offText}
            </td>
          </tr>
          {profiles.map((p, index) => (
            <tr key={p.name}>
              <td className="px-4 py-3">
                <input
                  type="radio"
                  name={`${title}-active`}
                  aria-label={`Use ${p.label}`}
                  checked={active === p.name}
                  onChange={() => onSelect(p.name)}
                />
              </td>
              <td className="px-4 py-3">
                <p className="font-medium">{p.label}</p>
                <p className="text-slate-500">{p.provider === "test" ? "Test provider" : `${p.model} · ${p.base_url}`}</p>
                {p.notes && <p className="text-xs text-amber-700">{p.notes}</p>}
              </td>
              <td className="px-4 py-3">{returns(p)}</td>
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
                <Button variant="secondary" onClick={() => onEdit(index)} aria-label={`Edit ${p.label}`}>
                  Edit
                </Button>{" "}
                <Button variant="danger" onClick={() => onRemove(index)} aria-label={`Remove ${p.label}`}>
                  Remove
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function PresetPicker<P extends { provider: string }>({
  title,
  presets,
  allowTest,
  onPick,
  onClose,
}: {
  title: string;
  presets: { id: string; title: string; summary: string; profile: P }[];
  allowTest: boolean;
  onPick(profile: P): void;
  onClose(): void;
}) {
  return (
    <Modal title={title} description="Pick a starting point; you can change every field." onClose={onClose}>
      <ul className="space-y-2">
        {presets
          .filter((preset) => preset.profile.provider !== "test" || allowTest)
          .map((preset) => (
            <li key={preset.id}>
              <button
                type="button"
                className="w-full rounded-md border border-slate-200 px-4 py-3 text-left hover:bg-slate-50"
                onClick={() => onPick(preset.profile)}
              >
                <span className="block font-medium">{preset.title}</span>
                <span className="block text-xs text-slate-600">{preset.summary}</span>
              </button>
            </li>
          ))}
      </ul>
    </Modal>
  );
}

function withProfile<P extends { name: string }>(
  settings: { active_profile: string | null; profiles: P[] },
  index: number | null,
  profile: P,
): { active_profile: string | null; profiles: P[] } {
  const profiles = [...settings.profiles];
  if (index === null) profiles.push(profile);
  else profiles[index] = profile;
  const renamed = index !== null && settings.profiles[index]?.name === settings.active_profile;
  return { profiles, active_profile: renamed ? profile.name : settings.active_profile };
}

function withoutProfile<P extends { name: string }>(
  settings: { active_profile: string | null; profiles: P[] },
  index: number,
): { active_profile: string | null; profiles: P[] } {
  const removed = settings.profiles[index]?.name;
  return {
    active_profile: settings.active_profile === removed ? null : settings.active_profile,
    profiles: settings.profiles.filter((_, i) => i !== index),
  };
}

function TranscriptionSection() {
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
  const store = (next: TranscriptionSettings) => save.mutate(next);

  return (
    <section aria-labelledby="stt-heading" className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 id="stt-heading" className="text-lg font-semibold">Transcription model</h2>
          <p className="text-sm text-slate-600">Turns call audio into text.</p>
        </div>
        <Button onClick={() => setChoosing(true)} disabled={!settings}>
          Add transcription model
        </Button>
      </div>
      <ErrorAlert error={query.error ?? save.error} />
      {save.isSuccess && <SuccessAlert>Saved. New transcriptions use the selected model.</SuccessAlert>}
      {settings && (
        <ModelTable
          title="Transcription model"
          profiles={settings.profiles}
          active={settings.active_profile}
          keyStatus={keyStatus}
          offText="None — transcription is off; calls wait at “Waiting for transcription”."
          returns={capabilities}
          onSelect={(name) => store({ ...settings, active_profile: name })}
          onEdit={(index) => setEditing({ profile: settings.profiles[index]!, index })}
          onRemove={(index) => store(withoutProfile(settings, index))}
        />
      )}
      {choosing && data && (
        <PresetPicker
          title="Add a transcription model"
          presets={PRESETS}
          allowTest={data.test_provider_allowed}
          onClose={() => setChoosing(false)}
          onPick={(profile) => {
            setChoosing(false);
            setEditing({ profile, index: null });
          }}
        />
      )}
      {editing && settings && data && (
        <TranscriptionProfileDialog
          initial={editing.profile}
          keyNames={data.available_key_names}
          testAllowed={data.test_provider_allowed}
          takenNames={settings.profiles.filter((_, i) => i !== editing.index).map((p) => p.name)}
          onClose={() => setEditing(null)}
          onSave={(profile) => {
            store(withProfile(settings, editing.index, profile));
            setEditing(null);
          }}
        />
      )}
    </section>
  );
}

function parseTypedExtras(text: string): Record<string, string | number | boolean> {
  const extras: Record<string, string | number | boolean> = {};
  for (const [key, value] of Object.entries(parseExtras(text))) {
    if (value === "true" || value === "false") extras[key] = value === "true";
    else if (value !== "" && !Number.isNaN(Number(value))) extras[key] = Number(value);
    else extras[key] = value;
  }
  return extras;
}

function AnalysisProfileDialog({
  initial,
  keyNames,
  testAllowed,
  takenNames,
  onSave,
  onClose,
}: {
  initial: AnalysisProfile;
  keyNames: string[];
  testAllowed: boolean;
  takenNames: string[];
  onSave(profile: AnalysisProfile): void;
  onClose(): void;
}) {
  const [p, setP] = useState<AnalysisProfile>(initial);
  const [extras, setExtras] = useState(
    Object.entries(initial.extra_params)
      .map(([k, v]) => `${k}=${String(v)}`)
      .join("\n"),
  );
  const [result, setResult] = useState<AnalysisTestResult | null>(null);
  const current = (): AnalysisProfile => ({ ...p, extra_params: parseTypedExtras(extras) });
  const check = useMutation({ mutationFn: () => aiSettingsApi.testAnalysis(current()), onSuccess: setResult });
  const set = <K extends keyof AnalysisProfile>(key: K, value: AnalysisProfile[K]) =>
    setP((prev) => ({ ...prev, [key]: value }));
  const isTest = p.provider === "test";
  const nameValid = /^[a-z0-9][a-z0-9-]{0,39}$/.test(p.name);
  const nameTaken = takenNames.includes(p.name);
  const modelMissing = !isTest && !p.model.trim();
  const price = (value: string) => (value.trim() === "" ? null : value.trim());
  const canSave = nameValid && !nameTaken && !modelMissing;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (canSave) onSave(current());
  }

  return (
    <Modal title="Analysis model" description="Saved models appear in the list; choose which one is used." onClose={onClose}>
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
        <SelectField label="Provider type" value={p.provider} onChange={(e) => set("provider", e.target.value as AnalysisProfile["provider"])}>
          <option value="openai_compatible">OpenAI-compatible chat API (OpenAI, Hugging Face, self-hosted)</option>
          {testAllowed && <option value="test">Mock model (development only)</option>}
        </SelectField>
        {!isTest && (
          <>
            <TextField
              label="API base URL"
              value={p.base_url}
              onChange={(e) => set("base_url", e.target.value)}
              hint="The service's /v1 address; requests go to {base}/chat/completions."
            />
            <TextField
              label="Model"
              value={p.model}
              onChange={(e) => set("model", e.target.value)}
              hint="Exactly as your provider names it."
              error={modelMissing ? "Enter the model name" : undefined}
            />
            <TextField
              label="API key variable"
              value={p.api_key_env ?? ""}
              onChange={(e) => set("api_key_env", e.target.value.trim() ? e.target.value.trim().toUpperCase() : null)}
              list="analysis-key-names"
              hint="Name only, starting with AI_KEY_. Leave empty if the server needs no key."
            />
            <datalist id="analysis-key-names">
              {keyNames.map((k) => (
                <option key={k} value={k} />
              ))}
            </datalist>
            <div className="grid gap-4 sm:grid-cols-2">
              <SelectField
                label="JSON output"
                value={p.structured_output}
                onChange={(e) => set("structured_output", e.target.value as AnalysisProfile["structured_output"])}
              >
                <option value="json_schema">JSON schema (strict, best)</option>
                <option value="json_object">JSON mode</option>
                <option value="none">Instructions only</option>
              </SelectField>
              <SelectField
                label="Token limit sent as"
                value={p.max_tokens_param}
                onChange={(e) => set("max_tokens_param", e.target.value as AnalysisProfile["max_tokens_param"])}
              >
                <option value="max_tokens">max_tokens</option>
                <option value="max_completion_tokens">max_completion_tokens</option>
              </SelectField>
              <TextField
                label="Max output tokens"
                type="number"
                min={256}
                value={p.max_output_tokens}
                onChange={(e) => set("max_output_tokens", Number(e.target.value))}
              />
              <TextField
                label="Context window (tokens)"
                type="number"
                min={2000}
                value={p.context_window_tokens}
                onChange={(e) => set("context_window_tokens", Number(e.target.value))}
              />
              <TextField
                label="Temperature"
                type="number"
                step="0.1"
                min={0}
                max={2}
                value={p.temperature}
                onChange={(e) => set("temperature", Number(e.target.value))}
              />
              <TextField
                label="Timeout (seconds)"
                type="number"
                min={10}
                value={p.timeout_seconds}
                onChange={(e) => set("timeout_seconds", Number(e.target.value))}
              />
              <TextField
                label="Input price (USD per 1M tokens)"
                inputMode="decimal"
                value={p.input_price_per_million ?? ""}
                onChange={(e) => set("input_price_per_million", price(e.target.value))}
                hint="From your provider's pricing page; 0 for self-hosted."
              />
              <TextField
                label="Output price (USD per 1M tokens)"
                inputMode="decimal"
                value={p.output_price_per_million ?? ""}
                onChange={(e) => set("output_price_per_million", price(e.target.value))}
                hint="Leave empty if unknown: cost is then shown as unknown."
              />
            </div>
            <label className="block text-sm font-medium text-slate-800" htmlFor="analysis-extras">
              Extra parameters (one key=value per line)
            </label>
            <textarea
              id="analysis-extras"
              value={extras}
              onChange={(e) => setExtras(e.target.value)}
              rows={2}
              className="block w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-sm"
            />
          </>
        )}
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
            {result.ok && (
              <span className="block text-xs">
                {result.model} · {result.input_tokens} + {result.output_tokens} tokens ·{" "}
                {result.estimated_cost_usd === null ? "cost unknown (no prices entered)" : `about $${result.estimated_cost_usd}`}
              </span>
            )}
          </div>
        )}
        <div className="flex justify-between gap-2 pt-2">
          <Button variant="secondary" onClick={() => check.mutate()} disabled={check.isPending || modelMissing}>
            {check.isPending ? "Testing…" : "Test connection"}
          </Button>
          <div className="flex gap-2">
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!canSave}>
              Save model
            </Button>
          </div>
        </div>
      </form>
    </Modal>
  );
}

function analysisDetails(p: AnalysisProfile): string {
  if (p.provider === "test") return "Test data only";
  const prices =
    p.input_price_per_million === null || p.output_price_per_million === null
      ? "prices not entered"
      : `$${p.input_price_per_million} / $${p.output_price_per_million} per 1M tokens`;
  return `${p.structured_output.replace("_", " ")} · ${prices}`;
}

function AnalysisSection() {
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: ["platform", "ai", "analysis"], queryFn: aiSettingsApi.analysis });
  const [editing, setEditing] = useState<{ profile: AnalysisProfile; index: number | null } | null>(null);
  const [choosing, setChoosing] = useState(false);
  const save = useMutation({
    mutationFn: aiSettingsApi.saveAnalysis,
    onSuccess: (data) => queryClient.setQueryData(["platform", "ai", "analysis"], data),
  });
  const data = query.data;
  const settings = data?.settings;
  const keyStatus = Object.fromEntries((data?.status ?? []).map((s) => [s.name, s.key_configured]));
  const store = (next: AnalysisSettings) => save.mutate(next);

  return (
    <section aria-labelledby="llm-heading" className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 id="llm-heading" className="text-lg font-semibold">Analysis model</h2>
          <p className="text-sm text-slate-600">
            Reads transcripts and produces call insights (summary, sentiment, intent, action items).
          </p>
        </div>
        <Button onClick={() => setChoosing(true)} disabled={!settings}>
          Add analysis model
        </Button>
      </div>
      <ErrorAlert error={query.error ?? save.error} />
      {save.isSuccess && <SuccessAlert>Saved. New analyses use the selected model.</SuccessAlert>}
      {settings && (
        <ModelTable
          title="Analysis model"
          profiles={settings.profiles}
          active={settings.active_profile}
          keyStatus={keyStatus}
          offText="None — AI analysis is off; calls stay at “Transcribed”."
          returns={analysisDetails}
          onSelect={(name) => store({ ...settings, active_profile: name })}
          onEdit={(index) => setEditing({ profile: settings.profiles[index]!, index })}
          onRemove={(index) => store(withoutProfile(settings, index))}
        />
      )}
      {choosing && data && (
        <PresetPicker
          title="Add an analysis model"
          presets={ANALYSIS_PRESETS}
          allowTest={data.test_provider_allowed}
          onClose={() => setChoosing(false)}
          onPick={(profile) => {
            setChoosing(false);
            setEditing({ profile, index: null });
          }}
        />
      )}
      {editing && settings && data && (
        <AnalysisProfileDialog
          initial={editing.profile}
          keyNames={data.available_key_names}
          testAllowed={data.test_provider_allowed}
          takenNames={settings.profiles.filter((_, i) => i !== editing.index).map((p) => p.name)}
          onClose={() => setEditing(null)}
          onSave={(profile) => {
            store(withProfile(settings, editing.index, profile));
            setEditing(null);
          }}
        />
      )}
    </section>
  );
}

export function AISettingsPage() {
  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-semibold">AI settings</h1>
        <p className="mt-1 text-sm text-slate-600">
          Choose the models used for every new transcription and analysis. Switching models is a settings change.
        </p>
      </header>
      <p className="rounded-md border border-slate-200 bg-white px-4 py-3 text-sm text-slate-700">
        API keys never pass through the browser. Put each key in the server&apos;s <code>.env</code> file as{" "}
        <code>AI_KEY_&lt;NAME&gt;</code> and restart the API and worker; here you only name the variable.
      </p>
      <TranscriptionSection />
      <AnalysisSection />
    </div>
  );
}
