import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";

import { useAuth } from "../../auth/AuthContext";
import { LanguagePicker } from "../../components/LanguagePicker";
import { Button, ErrorAlert, SelectField, SuccessAlert, TextField } from "../../components/ui";
import { useOrgLogo } from "../../hooks/useOrgLogo";
import { organizationApi } from "../../services/organization";
import { INDUSTRIES, LANGUAGES } from "../../types/auth";
import type { Organization } from "../../types/organization";

function lines(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function timeZones(): string[] {
  const intl = Intl as typeof Intl & { supportedValuesOf?: (key: string) => string[] };
  return intl.supportedValuesOf?.("timeZone") ?? [];
}

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-6">
      <h2 className="text-lg font-semibold">{title}</h2>
      {hint && <p className="mt-1 text-sm text-slate-600">{hint}</p>}
      <div className="mt-4 space-y-4">{children}</div>
    </section>
  );
}

function Toggle({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange(value: boolean): void;
}) {
  return (
    <label className="flex items-center gap-2 text-sm text-slate-700">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

function OrganizationForm({ org }: { org: Organization }) {
  const queryClient = useQueryClient();
  const { reloadUser } = useAuth();
  const [form, setForm] = useState({
    name: org.name,
    industry: org.industry,
    country: org.country,
    timezone: org.timezone,
    default_language: org.default_language,
    retention_days_audio: String(org.retention_days_audio),
    retention_days_transcript: String(org.retention_days_transcript),
  });
  const [settings, setSettings] = useState(org.settings);
  // Edited as one item per line; turned into lists when saving.
  const [intentsText, setIntentsText] = useState(org.settings.intent_taxonomy.join("\n"));
  const [phrasesText, setPhrasesText] = useState(org.settings.tracked_phrases.join("\n"));
  const set = (key: keyof typeof form) => (value: string) => setForm((f) => ({ ...f, [key]: value }));

  const save = useMutation({
    mutationFn: () =>
      organizationApi.update({
        ...form,
        retention_days_audio: Number(form.retention_days_audio),
        retention_days_transcript: Number(form.retention_days_transcript),
        settings: { ...settings, intent_taxonomy: lines(intentsText), tracked_phrases: lines(phrasesText) },
      }),
    onSuccess: async (updated) => {
      queryClient.setQueryData(["organization"], updated);
      await reloadUser(); // the sidebar shows the organization name
    },
  });

  const max = org.max_retention_days;
  const zones = timeZones();
  const languageMissing = !settings.allowed_languages.includes(form.default_language);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="space-y-6" noValidate>
      <ErrorAlert error={save.error} />
      {save.isSuccess && <SuccessAlert>Settings saved.</SuccessAlert>}

      <Section title="Profile">
        <TextField label="Organization name" value={form.name} onChange={(e) => set("name")(e.target.value)} />
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField label="Industry" value={form.industry} onChange={(e) => set("industry")(e.target.value)}>
            {INDUSTRIES.map((i) => (
              <option key={i.value} value={i.value}>
                {i.label}
              </option>
            ))}
          </SelectField>
          <TextField
            label="Country (ISO code)"
            value={form.country}
            maxLength={2}
            onChange={(e) => set("country")(e.target.value.toUpperCase())}
          />
          <TextField
            label="Time zone"
            value={form.timezone}
            list="time-zones"
            hint="For example Asia/Kolkata"
            onChange={(e) => set("timezone")(e.target.value)}
          />
          <datalist id="time-zones">
            {zones.map((z) => (
              <option key={z} value={z} />
            ))}
          </datalist>
          <SelectField
            label="Default language"
            value={form.default_language}
            onChange={(e) => set("default_language")(e.target.value)}
          >
            {settings.allowed_languages.map((code) => (
              <option key={code} value={code}>
                {LANGUAGES[code] ?? code}
              </option>
            ))}
            {languageMissing && <option value={form.default_language}>{LANGUAGES[form.default_language]}</option>}
          </SelectField>
        </div>
      </Section>

      <Section title="Languages and uploads">
        <LanguagePicker
          legend="Languages your calls are in"
          value={settings.allowed_languages}
          onChange={(allowed_languages) => setSettings((s) => ({ ...s, allowed_languages }))}
        />
        {languageMissing && (
          <p role="alert" className="text-xs text-red-700">
            The default language must be one of these.
          </p>
        )}
        <Toggle
          label="Agents may upload their own call recordings"
          checked={settings.agents_can_upload}
          onChange={(agents_can_upload) => setSettings((s) => ({ ...s, agents_can_upload }))}
        />
        <SelectField
          label="Stereo recordings: agent's channel"
          value={settings.stereo_agent_channel}
          onChange={(e) =>
            setSettings((s) => ({ ...s, stereo_agent_channel: e.target.value as "left" | "right" }))
          }
        >
          <option value="left">Left channel is the agent, right is the customer</option>
          <option value="right">Right channel is the agent, left is the customer</option>
        </SelectField>
        <p className="text-xs text-slate-500">
          Used to label speakers in transcripts of stereo calls. Check one transcript after changing it.
        </p>
      </Section>

      <Section
        title="AI analysis"
        hint="How call transcripts are analysed. Changes apply to calls analysed from now on."
      >
        <div>
          <label htmlFor="intent-list" className="block text-sm font-medium text-slate-800">
            Call reasons (intents)
          </label>
          <textarea
            id="intent-list"
            rows={6}
            value={intentsText}
            onChange={(e) => setIntentsText(e.target.value)}
            aria-describedby="intent-list-hint"
            className="mt-1 block w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-sm"
          />
          <p id="intent-list-hint" className="mt-1 text-xs text-slate-500">
            One per line, e.g. billing or network_issue. The AI picks one of these for each call, or
            &ldquo;other&rdquo; with a short description.
          </p>
        </div>
        <div>
          <label htmlFor="phrase-list" className="block text-sm font-medium text-slate-800">
            Tracked phrases
          </label>
          <textarea
            id="phrase-list"
            rows={4}
            value={phrasesText}
            onChange={(e) => setPhrasesText(e.target.value)}
            aria-describedby="phrase-list-hint"
            className="mt-1 block w-full rounded-md border border-slate-300 px-3 py-2 text-sm"
          />
          <p id="phrase-list-hint" className="mt-1 text-xs text-slate-500">
            One per line, e.g. &ldquo;cancel my account&rdquo;. Found by exact word matching (not by AI) in
            every transcript, with who said it.
          </p>
        </div>
      </Section>

      <Section
        title="Data retention"
        hint={
          max != null
            ? `How long recordings and transcripts are kept. Your plan allows at most ${max} days.`
            : "How long recordings and transcripts are kept."
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField
            label="Keep recordings (days)"
            type="number"
            min={1}
            max={max ?? 3650}
            value={form.retention_days_audio}
            onChange={(e) => set("retention_days_audio")(e.target.value)}
          />
          <TextField
            label="Keep transcripts (days)"
            type="number"
            min={1}
            max={max ?? 3650}
            value={form.retention_days_transcript}
            onChange={(e) => set("retention_days_transcript")(e.target.value)}
          />
        </div>
      </Section>

      <Section
        title="Notifications"
        hint="Everyone gets these in the app (bell, top right). The switches decide which are also emailed. Plan-usage and trial warnings are always emailed to administrators."
      >
        <TextField
          label="Low QA score alert below (%)"
          type="number"
          min={0}
          max={100}
          value={String(settings.low_score_threshold)}
          onChange={(e) =>
            setSettings((s) => ({ ...s, low_score_threshold: Math.min(100, Math.max(0, Number(e.target.value) || 0)) }))
          }
          hint="Supervisors of the agent's team and administrators are alerted when an AI score is below this. Test-model scores never alert."
        />
        <Toggle
          label="Email: a low QA score"
          checked={settings.notifications.low_score}
          onChange={(low_score) =>
            setSettings((s) => ({ ...s, notifications: { ...s.notifications, low_score } }))
          }
        />
        <Toggle
          label="Email: a call was escalated"
          checked={settings.notifications.escalation}
          onChange={(escalation) =>
            setSettings((s) => ({ ...s, notifications: { ...s.notifications, escalation } }))
          }
        />
        <Toggle
          label="Email: a call has been processed"
          checked={settings.notifications.evaluation_ready}
          onChange={(evaluation_ready) =>
            setSettings((s) => ({ ...s, notifications: { ...s.notifications, evaluation_ready } }))
          }
        />
        <Toggle
          label="Email: a recording failed to process"
          checked={settings.notifications.processing_failed}
          onChange={(processing_failed) =>
            setSettings((s) => ({ ...s, notifications: { ...s.notifications, processing_failed } }))
          }
        />
        <Toggle
          label="Weekly summary (coming in a later release)"
          checked={settings.notifications.weekly_summary}
          onChange={(weekly_summary) =>
            setSettings((s) => ({ ...s, notifications: { ...s.notifications, weekly_summary } }))
          }
        />
      </Section>

      <div className="flex justify-end">
        <Button type="submit" disabled={save.isPending || languageMissing || !form.name.trim()}>
          {save.isPending ? "Saving…" : "Save settings"}
        </Button>
      </div>
    </form>
  );
}

const LOGO_TYPES = ["image/png", "image/jpeg", "image/webp"];
const LOGO_MAX_BYTES = 1024 * 1024;

function LogoSection() {
  const queryClient = useQueryClient();
  const url = useOrgLogo();
  const [localError, setLocalError] = useState<string | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["organization"] });
  const upload = useMutation({ mutationFn: organizationApi.uploadLogo, onSuccess: refresh });
  const remove = useMutation({ mutationFn: organizationApi.removeLogo, onSuccess: refresh });

  function choose(file: File | undefined) {
    setLocalError(null);
    if (!file) return;
    if (!LOGO_TYPES.includes(file.type)) setLocalError("Choose a PNG, JPEG or WebP image.");
    else if (file.size > LOGO_MAX_BYTES) setLocalError("The logo can be at most 1 MB.");
    else upload.mutate(file);
  }

  return (
    <Section title="Logo" hint="Shown in the sidebar for everyone in your organization. PNG, JPEG or WebP, up to 1 MB.">
      <ErrorAlert error={upload.error ?? remove.error} />
      {localError && <p className="text-sm text-red-700">{localError}</p>}
      <div className="flex items-center gap-4">
        {url ? (
          <img src={url} alt="Organization logo" className="h-16 w-16 rounded-md border border-slate-200 object-contain" />
        ) : (
          <div className="flex h-16 w-16 items-center justify-center rounded-md border border-dashed border-slate-300 text-xs text-slate-400">
            No logo
          </div>
        )}
        <label className="cursor-pointer rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium hover:bg-slate-50">
          {upload.isPending ? "Uploading…" : url ? "Replace logo" : "Upload logo"}
          <input
            type="file"
            accept={LOGO_TYPES.join(",")}
            className="sr-only"
            aria-label="Logo image"
            disabled={upload.isPending}
            onChange={(e) => {
              choose(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </label>
        {url && (
          <Button variant="danger" onClick={() => remove.mutate()} disabled={remove.isPending}>
            Remove
          </Button>
        )}
      </div>
    </Section>
  );
}

export function OrganizationPage() {
  const org = useQuery({ queryKey: ["organization"], queryFn: organizationApi.get });
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Organization settings</h1>
      <ErrorAlert error={org.error} />
      {org.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {org.data && <LogoSection />}
      {org.data && <OrganizationForm key={org.data.id} org={org.data} />}
    </div>
  );
}
