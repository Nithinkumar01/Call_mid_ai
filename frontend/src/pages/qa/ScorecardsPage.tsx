import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useAuth } from "../../auth/AuthContext";
import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, SelectField, TextField } from "../../components/ui";
import { qaApi } from "../../services/qa";
import type { Criterion, Template, TemplateInput } from "../../types/qa";

function blankCriterion(n: number): Criterion {
  return {
    key: `criterion_${n}`,
    title: "",
    description: "",
    guidance: "",
    kind: "scored",
    max_points: 10,
    allow_na: false,
    critical: false,
    compliance: false,
  };
}

function slug(text: string, fallback: string): string {
  const s = text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 40);
  return /^[a-z][a-z0-9_]{1,39}$/.test(s) ? s : fallback;
}

const EMPTY: TemplateInput = {
  name: "",
  description: "",
  criteria: [blankCriterion(1)],
  critical_fail_mode: "zero",
  cap_percent: null,
};

function Checkbox({ label, checked, onChange }: { label: string; checked: boolean; onChange(v: boolean): void }) {
  return (
    <label className="flex items-center gap-2 text-sm text-slate-800">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

function CriterionEditor({
  value,
  index,
  onChange,
  onRemove,
  isNew,
}: {
  value: Criterion;
  index: number;
  onChange(c: Criterion): void;
  onRemove?: (() => void) | undefined;
  isNew: boolean;
}) {
  const set = <K extends keyof Criterion>(k: K, v: Criterion[K]) => onChange({ ...value, [k]: v });
  return (
    <fieldset className="space-y-3 rounded-lg border border-slate-200 p-3">
      <legend className="px-1 text-xs font-semibold text-slate-600">Criterion {index + 1}</legend>
      <TextField
        label="Title"
        required
        maxLength={200}
        value={value.title}
        onChange={(e) =>
          onChange({ ...value, title: e.target.value, key: isNew ? slug(e.target.value, value.key) : value.key })
        }
      />
      <TextField
        label="How to judge it"
        hint="What counts as met. The AI and reviewers both read this."
        maxLength={1000}
        value={value.guidance}
        onChange={(e) => set("guidance", e.target.value)}
      />
      <div className="grid gap-3 sm:grid-cols-2">
        <SelectField label="Type" value={value.kind} onChange={(e) => set("kind", e.target.value as Criterion["kind"])}>
          <option value="scored">Points (can be partly met)</option>
          <option value="yes_no">Yes / no</option>
        </SelectField>
        <TextField
          label="Points"
          type="number"
          min={1}
          max={100}
          required
          value={value.max_points}
          onChange={(e) => set("max_points", Number(e.target.value))}
        />
      </div>
      <div className="flex flex-wrap gap-4">
        <Checkbox label="N/A allowed" checked={value.allow_na} onChange={(v) => set("allow_na", v)} />
        <Checkbox label="Critical (failing it zeroes or caps the score)" checked={value.critical} onChange={(v) => set("critical", v)} />
        <Checkbox label="Compliance (adherence indicator)" checked={value.compliance} onChange={(v) => set("compliance", v)} />
      </div>
      <p className="text-xs text-slate-500">ID: {value.key}</p>
      {onRemove && (
        <Button variant="danger" onClick={onRemove}>
          Remove criterion
        </Button>
      )}
    </fieldset>
  );
}

function TemplateDialog({ template, onClose }: { template: Template | null; onClose(): void }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState<TemplateInput>(
    template
      ? {
          name: template.name,
          description: template.description,
          criteria: template.criteria,
          critical_fail_mode: template.critical_fail_mode,
          cap_percent: template.cap_percent,
        }
      : EMPTY,
  );
  const existingKeys = new Set(template?.criteria.map((c) => c.key) ?? []);
  const save = useMutation({
    mutationFn: () => (template ? qaApi.update(template.id, form) : qaApi.create(form)),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["qa", "templates"] });
      onClose();
    },
  });
  const total = form.criteria.reduce((sum, c) => sum + (Number(c.max_points) || 0), 0);
  return (
    <Modal
      title={template ? `Edit “${template.name}”` : "New scorecard"}
      description={
        template
          ? `Saving creates version ${template.current_version + 1}. Calls already scored keep the version they used.`
          : "The first scorecard becomes your organization's default: every analysed call is scored with it."
      }
      onClose={onClose}
    >
      <form
        className="max-h-[70vh] space-y-4 overflow-y-auto pr-1"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <TextField label="Name" required minLength={2} maxLength={120} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <TextField label="Description" maxLength={500} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        <div className="grid gap-3 sm:grid-cols-2">
          <SelectField
            label="When a critical criterion is not met"
            value={form.critical_fail_mode}
            onChange={(e) =>
              setForm({
                ...form,
                critical_fail_mode: e.target.value as TemplateInput["critical_fail_mode"],
                cap_percent: e.target.value === "cap" ? (form.cap_percent ?? 50) : null,
              })
            }
          >
            <option value="zero">The score becomes 0</option>
            <option value="cap">The score is capped</option>
          </SelectField>
          {form.critical_fail_mode === "cap" && (
            <TextField
              label="Cap (%)"
              type="number"
              min={0}
              max={100}
              required
              value={form.cap_percent ?? ""}
              onChange={(e) => setForm({ ...form, cap_percent: Number(e.target.value) })}
            />
          )}
        </div>
        {form.criteria.map((c, i) => (
          <CriterionEditor
            key={i}
            index={i}
            value={c}
            isNew={!existingKeys.has(c.key)}
            onChange={(next) => setForm({ ...form, criteria: form.criteria.map((x, j) => (j === i ? next : x)) })}
            onRemove={
              form.criteria.length > 1 ? () => setForm({ ...form, criteria: form.criteria.filter((_, j) => j !== i) }) : undefined
            }
          />
        ))}
        <div className="flex items-center justify-between">
          <Button
            variant="secondary"
            disabled={form.criteria.length >= 50}
            onClick={() => setForm({ ...form, criteria: [...form.criteria, blankCriterion(form.criteria.length + 1)] })}
          >
            Add criterion
          </Button>
          <span className="text-sm text-slate-600">Total: {total} points</span>
        </div>
        <ErrorAlert error={save.error} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? "Saving…" : template ? "Save new version" : "Create scorecard"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

export function ScorecardsPage() {
  const { can } = useAuth();
  const canManage = can("qa_templates:manage");
  const queryClient = useQueryClient();
  const [view, setView] = useState<"active" | "archived">("active");
  const [editing, setEditing] = useState<Template | "new" | null>(null);
  const templates = useQuery({ queryKey: ["qa", "templates", view], queryFn: () => qaApi.templates(view) });
  const action = useMutation({
    mutationFn: ({ id, kind }: { id: string; kind: "default" | "archive" | "unarchive" }) =>
      kind === "default" ? qaApi.setDefault(id) : kind === "archive" ? qaApi.archive(id) : qaApi.unarchive(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["qa", "templates"] }),
  });

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">QA scorecards</h1>
          <p className="mt-1 text-sm text-slate-600">
            The default scorecard is used to score every analysed call. Editing saves a new version; past scores keep theirs.
          </p>
        </div>
        {canManage && <Button onClick={() => setEditing("new")}>New scorecard</Button>}
      </header>
      <div className="flex gap-2" role="group" aria-label="Show">
        {(["active", "archived"] as const).map((v) => (
          <Button key={v} variant={view === v ? "primary" : "secondary"} aria-pressed={view === v} onClick={() => setView(v)}>
            {v === "active" ? "Active" : "Archived"}
          </Button>
        ))}
      </div>
      <ErrorAlert error={templates.error ?? action.error} />
      {templates.data?.length === 0 && (
        <p className="text-sm text-slate-600">
          {view === "active" ? "No scorecards yet. Calls are scored once one exists." : "No archived scorecards."}
        </p>
      )}
      <ul className="space-y-3">
        {templates.data?.map((t) => (
          <li key={t.id} className="rounded-xl border border-slate-200 bg-white p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold">
                  {t.name}
                  {t.is_default && <span className="ml-2 rounded-full bg-indigo-50 px-2 py-0.5 text-xs text-indigo-700">Default</span>}
                </h2>
                <p className="text-sm text-slate-600">
                  {t.criteria.length} criteria · {t.max_score} points · version {t.current_version} · used by {t.evaluations}{" "}
                  {t.evaluations === 1 ? "evaluation" : "evaluations"}
                </p>
                {t.description && <p className="mt-1 text-sm text-slate-700">{t.description}</p>}
              </div>
              {canManage && (
                <div className="flex flex-wrap gap-2">
                  {t.status === "active" && (
                    <Button variant="secondary" onClick={() => setEditing(t)}>
                      Edit
                    </Button>
                  )}
                  {t.status === "active" && !t.is_default && (
                    <Button variant="secondary" disabled={action.isPending} onClick={() => action.mutate({ id: t.id, kind: "default" })}>
                      Make default
                    </Button>
                  )}
                  {t.status === "active" ? (
                    <Button
                      variant="danger"
                      disabled={action.isPending}
                      onClick={() => {
                        if (!t.is_default || window.confirm("Archive the default scorecard? New calls won't be scored until another is the default."))
                          action.mutate({ id: t.id, kind: "archive" });
                      }}
                    >
                      Archive
                    </Button>
                  ) : (
                    <Button variant="secondary" disabled={action.isPending} onClick={() => action.mutate({ id: t.id, kind: "unarchive" })}>
                      Restore
                    </Button>
                  )}
                </div>
              )}
            </div>
            <ul className="mt-3 divide-y divide-slate-100 text-sm">
              {t.criteria.map((c) => (
                <li key={c.key} className="flex flex-wrap justify-between gap-2 py-1.5">
                  <span>
                    {c.title}
                    {c.critical && <span className="ml-2 text-xs text-red-700">Critical</span>}
                    {c.compliance && <span className="ml-2 text-xs text-slate-500">Adherence indicator</span>}
                    {c.allow_na && <span className="ml-2 text-xs text-slate-500">N/A allowed</span>}
                  </span>
                  <span className="text-slate-600">{c.kind === "yes_no" ? `Yes/no · ${c.max_points}` : `0–${c.max_points}`}</span>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
      {editing && <TemplateDialog template={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
