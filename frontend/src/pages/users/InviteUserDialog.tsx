import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { LanguagePicker } from "../../components/LanguagePicker";
import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, SelectField, TextField } from "../../components/ui";
import { useOrgOptions } from "../../hooks/useOrgOptions";
import { usersApi, type InviteInput } from "../../services/users";
import { EMPLOYEE_CODE_PATTERN } from "../../utils/validation";
import type { AssignableRole, User } from "../../types/auth";

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;


const EMPTY: Required<InviteInput> = {
  email: "",
  full_name: "",
  role: "agent",
  employee_code: "",
  phone: "",
  team_id: "",
  branch_id: "",
  languages: [],
  hire_date: "",
};

export function InviteUserDialog({
  onClose,
  onInvited,
}: {
  onClose(): void;
  onInvited(user: User): void;
}) {
  const queryClient = useQueryClient();
  const { teams, branches } = useOrgOptions();
  const [form, setForm] = useState(EMPTY);
  const [touched, setTouched] = useState(false);

  const invite = useMutation({
    mutationFn: usersApi.invite,
    onSuccess: async (user) => {
      await queryClient.invalidateQueries({ queryKey: ["users"] });
      await queryClient.invalidateQueries({ queryKey: ["teams"] });
      onInvited(user);
    },
  });

  const errors = {
    email: !EMAIL_PATTERN.test(form.email) ? "Enter a valid email address." : undefined,
    full_name: !form.full_name.trim() ? "Enter the employee's name." : undefined,
    employee_code:
      form.employee_code && !EMPLOYEE_CODE_PATTERN.test(form.employee_code)
        ? "Letters, numbers, dot, dash and underscore only."
        : undefined,
  };
  const valid = !errors.email && !errors.full_name && !errors.employee_code;
  const set = (key: keyof InviteInput) => (value: string) => setForm((f) => ({ ...f, [key]: value }));

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    // Only agents have a primary team.
    if (valid) invite.mutate({ ...form, team_id: form.role === "agent" ? form.team_id : "" });
  }

  return (
    <Modal
      title="Invite employee"
      description="They'll get an email with a one-time link to set their password."
      onClose={onClose}
    >
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <ErrorAlert error={invite.error} />
        <TextField
          label="Work email"
          type="email"
          value={form.email}
          error={touched ? errors.email : undefined}
          onChange={(e) => set("email")(e.target.value)}
        />
        <TextField
          label="Full name"
          value={form.full_name}
          error={touched ? errors.full_name : undefined}
          onChange={(e) => set("full_name")(e.target.value)}
        />
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField
            label="Role"
            value={form.role}
            onChange={(e) => set("role")(e.target.value as AssignableRole)}
          >
            <option value="agent">Agent</option>
            <option value="supervisor">Supervisor</option>
            <option value="org_admin">Organization admin</option>
          </SelectField>
          {form.role === "agent" && (
            <SelectField label="Team" value={form.team_id} onChange={(e) => set("team_id")(e.target.value)}>
              <option value="">No team yet</option>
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
            label="Employee code (optional)"
            value={form.employee_code}
            error={touched ? errors.employee_code : undefined}
            onChange={(e) => set("employee_code")(e.target.value)}
          />
          <TextField
            label="Phone (optional)"
            type="tel"
            value={form.phone}
            onChange={(e) => set("phone")(e.target.value)}
          />
          <TextField
            label="Hire date (optional)"
            type="date"
            value={form.hire_date}
            onChange={(e) => set("hire_date")(e.target.value)}
          />
        </div>
        <LanguagePicker
          legend="Languages spoken"
          value={form.languages}
          onChange={(languages) => setForm((f) => ({ ...f, languages }))}
        />
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={invite.isPending}>
            {invite.isPending ? "Sending…" : "Send invitation"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
