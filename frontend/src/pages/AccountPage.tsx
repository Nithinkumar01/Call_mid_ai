import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { useAuth } from "../auth/AuthContext";
import { Button, ErrorAlert, SuccessAlert, TextField } from "../components/ui";
import { meApi } from "../services/auth";
import { formatDateTime } from "../utils/format";
import { PASSWORD_HINT, passwordProblem } from "../utils/password";

function ProfileForm() {
  const { user, reloadUser } = useAuth();
  const [fullName, setFullName] = useState(user?.full_name ?? "");
  const [phone, setPhone] = useState(user?.phone ?? "");
  const save = useMutation({
    mutationFn: () => meApi.update({ full_name: fullName, phone: phone.trim() || null }),
    onSuccess: () => reloadUser(),
  });

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
      className="space-y-4"
    >
      <ErrorAlert error={save.error} />
      {save.isSuccess && <SuccessAlert>Profile saved.</SuccessAlert>}
      <TextField label="Email" value={user?.email ?? ""} disabled readOnly />
      <TextField label="Full name" value={fullName} onChange={(e) => setFullName(e.target.value)} />
      <TextField
        label="Phone"
        type="tel"
        value={phone}
        onChange={(e) => setPhone(e.target.value)}
        hint="Optional. Leave empty to remove."
      />
      <Button type="submit" disabled={save.isPending || !fullName.trim()}>
        {save.isPending ? "Saving…" : "Save profile"}
      </Button>
    </form>
  );
}

function PasswordForm() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const change = useMutation({
    mutationFn: () => meApi.changePassword(current, next),
    onSuccess: () => {
      setCurrent("");
      setNext("");
    },
  });
  const problem = passwordProblem(next);

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    change.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="space-y-4">
      <ErrorAlert error={change.error} />
      {change.isSuccess && (
        <SuccessAlert>Password changed. Your other devices have been signed out.</SuccessAlert>
      )}
      <TextField
        label="Current password"
        type="password"
        autoComplete="current-password"
        value={current}
        onChange={(e) => setCurrent(e.target.value)}
      />
      <TextField
        label="New password"
        type="password"
        autoComplete="new-password"
        hint={PASSWORD_HINT}
        error={problem}
        value={next}
        onChange={(e) => setNext(e.target.value)}
      />
      <Button type="submit" disabled={change.isPending || !current || !next || Boolean(problem)}>
        {change.isPending ? "Changing…" : "Change password"}
      </Button>
    </form>
  );
}

function Sessions() {
  const { logout } = useAuth();
  const queryClient = useQueryClient();
  const sessions = useQuery({ queryKey: ["me", "sessions"], queryFn: meApi.sessions });
  const revoke = useMutation({
    mutationFn: meApi.revokeSession,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["me", "sessions"] }),
  });

  return (
    <div className="space-y-4">
      <ErrorAlert error={sessions.error ?? revoke.error} />
      {sessions.isPending && <p className="text-sm text-slate-500">Loading sessions…</p>}
      <ul className="divide-y divide-slate-200">
        {sessions.data?.map((s) => (
          <li key={s.id} className="flex items-center justify-between gap-4 py-3 text-sm">
            <div className="min-w-0">
              <p className="truncate font-medium">
                {s.user_agent ?? "Unknown device"}
                {s.current && (
                  <span className="ml-2 rounded bg-emerald-50 px-1.5 py-0.5 text-xs text-emerald-700">
                    This device
                  </span>
                )}
              </p>
              <p className="text-slate-500">
                {s.ip_address ?? "Unknown IP"} · signed in {formatDateTime(s.created_at)}
              </p>
            </div>
            {!s.current && (
              <Button
                variant="secondary"
                onClick={() => revoke.mutate(s.id)}
                disabled={revoke.isPending}
              >
                Sign out
              </Button>
            )}
          </li>
        ))}
      </ul>
      <Button variant="danger" onClick={() => void logout({ everywhere: true })}>
        Sign out of all devices
      </Button>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-6">
      <h2 className="mb-4 text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

export function AccountPage() {
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">My account</h1>
      <div className="grid gap-6 lg:grid-cols-2">
        <Section title="Profile">
          <ProfileForm />
        </Section>
        <Section title="Password">
          <PasswordForm />
        </Section>
      </div>
      <Section title="Active sessions">
        <Sessions />
      </Section>
    </div>
  );
}
