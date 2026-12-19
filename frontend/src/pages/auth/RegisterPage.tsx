import { useState, type FormEvent } from "react";
import { Link } from "react-router";

import { useAuth } from "../../auth/AuthContext";
import { AuthCard, Button, ErrorAlert, SelectField, TextField } from "../../components/ui";
import { INDUSTRIES } from "../../types/auth";
import { PASSWORD_HINT, passwordProblem } from "../../utils/password";

export function RegisterPage() {
  const { register } = useAuth();
  const [form, setForm] = useState({
    organization_name: "",
    industry: "bpo",
    full_name: "",
    email: "",
    password: "",
  });
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);

  const set = (key: keyof typeof form) => (value: string) => setForm((f) => ({ ...f, [key]: value }));
  const passwordError = passwordProblem(form.password);
  const complete =
    form.organization_name.trim() && form.full_name.trim() && form.email && form.password;

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await register({ ...form, accept_terms: true });
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthCard
      title="Create your organization"
      subtitle="Start with a free trial. You'll be the organization admin."
    >
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <ErrorAlert error={error} />
        <TextField
          label="Organization name"
          required
          autoComplete="organization"
          value={form.organization_name}
          onChange={(e) => set("organization_name")(e.target.value)}
        />
        <SelectField
          label="Industry"
          value={form.industry}
          onChange={(e) => set("industry")(e.target.value)}
        >
          {INDUSTRIES.map((i) => (
            <option key={i.value} value={i.value}>
              {i.label}
            </option>
          ))}
        </SelectField>
        <TextField
          label="Your full name"
          required
          autoComplete="name"
          value={form.full_name}
          onChange={(e) => set("full_name")(e.target.value)}
        />
        <TextField
          label="Work email"
          type="email"
          required
          autoComplete="email"
          value={form.email}
          onChange={(e) => set("email")(e.target.value)}
        />
        <TextField
          label="Password"
          type="password"
          required
          autoComplete="new-password"
          hint={PASSWORD_HINT}
          error={passwordError}
          value={form.password}
          onChange={(e) => set("password")(e.target.value)}
        />
        <label className="flex items-start gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={accepted}
            onChange={(e) => setAccepted(e.target.checked)}
          />
          I accept the terms of service on behalf of my organization.
        </label>
        <Button
          type="submit"
          className="w-full"
          disabled={submitting || !complete || !accepted || Boolean(passwordError)}
        >
          {submitting ? "Creating…" : "Create organization"}
        </Button>
      </form>
      <p className="mt-6 text-center text-sm text-slate-600">
        Already have an account?{" "}
        <Link to="/login" className="font-medium text-indigo-600 hover:underline">
          Sign in
        </Link>
      </p>
    </AuthCard>
  );
}
