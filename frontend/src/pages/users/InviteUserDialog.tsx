import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { Button, ErrorAlert, SelectField, TextField } from "../../components/ui";
import { usersApi, type InviteInput } from "../../services/users";
import type { AssignableRole, User } from "../../types/auth";

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const EMPLOYEE_CODE_PATTERN = /^[A-Za-z0-9._-]{1,50}$/;

const EMPTY: InviteInput = { email: "", full_name: "", role: "agent", employee_code: "", phone: "" };

export function InviteUserDialog({
  onClose,
  onInvited,
}: {
  onClose(): void;
  onInvited(user: User): void;
}) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState<InviteInput>(EMPTY);
  const [touched, setTouched] = useState(false);
  const firstField = useRef<HTMLDivElement>(null);

  const invite = useMutation({
    mutationFn: usersApi.invite,
    onSuccess: async (user) => {
      await queryClient.invalidateQueries({ queryKey: ["users"] });
      onInvited(user);
    },
  });

  useEffect(() => {
    firstField.current?.querySelector("input")?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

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
    if (valid) invite.mutate(form);
  }

  return (
    <div className="fixed inset-0 z-10 flex items-center justify-center bg-slate-900/40 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="invite-title"
        className="w-full max-w-lg rounded-xl bg-white p-6 shadow-xl"
      >
        <h2 id="invite-title" className="text-lg font-semibold">
          Invite employee
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          They'll get an email with a one-time link to set their password.
        </p>
        <form onSubmit={onSubmit} className="mt-5 space-y-4" noValidate>
          <ErrorAlert error={invite.error} />
          <div ref={firstField}>
            <TextField
              label="Work email"
              type="email"
              value={form.email}
              error={touched ? errors.email : undefined}
              onChange={(e) => set("email")(e.target.value)}
            />
          </div>
          <TextField
            label="Full name"
            value={form.full_name}
            error={touched ? errors.full_name : undefined}
            onChange={(e) => set("full_name")(e.target.value)}
          />
          <SelectField
            label="Role"
            value={form.role}
            onChange={(e) => set("role")(e.target.value as AssignableRole)}
          >
            <option value="agent">Agent</option>
            <option value="supervisor">Supervisor</option>
            <option value="org_admin">Organization admin</option>
          </SelectField>
          <div className="grid gap-4 sm:grid-cols-2">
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
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={invite.isPending}>
              {invite.isPending ? "Sending…" : "Send invitation"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
