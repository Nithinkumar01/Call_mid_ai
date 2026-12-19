import { useState, type FormEvent } from "react";
import { Link } from "react-router";

import { useAuth } from "../../auth/AuthContext";
import { AuthCard, Button, ErrorAlert, TextField } from "../../components/ui";

export function LoginPage() {
  const { login, notice } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await login(email, password);
      // RedirectIfAuthenticated sends the user on (to ?next= when present).
    } catch (err) {
      setError(err);
      setPassword("");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthCard title="Sign in" subtitle="Welcome back. Sign in to your organization.">
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        {notice && !error && (
          <p role="status" className="rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-800">
            {notice}
          </p>
        )}
        <ErrorAlert error={error} />
        <TextField
          label="Work email"
          type="email"
          autoComplete="username"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <TextField
          label="Password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <div className="flex justify-end text-sm">
          <Link to="/forgot-password" className="font-medium text-indigo-600 hover:underline">
            Forgot password?
          </Link>
        </div>
        <Button type="submit" className="w-full" disabled={submitting || !email || !password}>
          {submitting ? "Signing in…" : "Sign in"}
        </Button>
      </form>
      <p className="mt-6 text-center text-sm text-slate-600">
        New to CallMind AI?{" "}
        <Link to="/register" className="font-medium text-indigo-600 hover:underline">
          Create an organization
        </Link>
      </p>
    </AuthCard>
  );
}
