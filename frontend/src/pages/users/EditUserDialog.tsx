import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { LanguagePicker } from "../../components/LanguagePicker";
import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, SelectField, TextField } from "../../components/ui";
import { useOrgOptions } from "../../hooks/useOrgOptions";
import { usersApi } from "../../services/users";
import type { User } from "../../types/auth";
import { EMPLOYEE_CODE_PATTERN } from "../../utils/validation";

export function EditUserDialog({ user, onClose }: { user: User; onClose(): void }) {
  const queryClient = useQueryClient();
  const { teams, branches } = useOrgOptions();
  const isAgent = user.roles.includes("agent");
  const [form, setForm] = useState({
    full_name: user.full_name,
    phone: user.phone ?? "",
    employee_code: user.employee_code ?? "",
    branch_id: user.branch_id ?? "",
    team_id: user.team?.id ?? "",
    hire_date: user.hire_date ?? "",
  });
  const [languages, setLanguages] = useState(user.languages);
  const set = (key: keyof typeof form) => (value: string) => setForm((f) => ({ ...f, [key]: value }));
  const codeError =
    form.employee_code && !EMPLOYEE_CODE_PATTERN.test(form.employee_code)
      ? "Letters, numbers, dot, dash and underscore only."
      : undefined;

  const save = useMutation({
    mutationFn: () => {
      const nullable = (v: string) => (v.trim() ? v : null);
      return usersApi.update(user.id, {
        full_name: form.full_name,
        phone: nullable(form.phone),
        employee_code: nullable(form.employee_code),
        branch_id: nullable(form.branch_id),
        hire_date: nullable(form.hire_date),
        languages,
        ...(isAgent ? { team_id: nullable(form.team_id) } : {}),
      });
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["users"] });
      await queryClient.invalidateQueries({ queryKey: ["teams"] });
      onClose();
    },
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (form.full_name.trim() && !codeError) save.mutate();
  }

  return (
    <Modal title={`Edit ${user.full_name}`} description={user.email} onClose={onClose}>
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <ErrorAlert error={save.error} />
        <TextField label="Full name" value={form.full_name} onChange={(e) => set("full_name")(e.target.value)} />
        <div className="grid gap-4 sm:grid-cols-2">
          {isAgent && (
            <SelectField label="Team" value={form.team_id} onChange={(e) => set("team_id")(e.target.value)}>
              <option value="">No team</option>
              {teams.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </SelectField>
          )}
          <SelectField label="Branch" value={form.branch_id} onChange={(e) => set("branch_id")(e.target.value)}>
            <option value="">No branch</option>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </SelectField>
          <TextField
            label="Employee code"
            value={form.employee_code}
            error={codeError}
            onChange={(e) => set("employee_code")(e.target.value)}
          />
          <TextField label="Phone" type="tel" value={form.phone} onChange={(e) => set("phone")(e.target.value)} />
          <TextField label="Hire date" type="date" value={form.hire_date} onChange={(e) => set("hire_date")(e.target.value)} />
        </div>
        <LanguagePicker legend="Languages spoken" value={languages} onChange={setLanguages} />
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={save.isPending || !form.full_name.trim()}>
            {save.isPending ? "Saving…" : "Save changes"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
