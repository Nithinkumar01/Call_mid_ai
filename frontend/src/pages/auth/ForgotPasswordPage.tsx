import { useState, type FormEvent } from "react";
import { Link } from "react-router";

import { AuthCard, Button, ErrorAlert, SuccessAlert, TextField } from "../../components/ui";
import { authApi } from "../../services/auth";

export function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await authApi.forgotPassword(email);
      setSent(true);
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthCard
      title="Reset your password"
      subtitle="Enter your work email and we'll send you a reset link."
    >
      {sent ? (
        <SuccessAlert>
          If an account exists for <strong>{email}</strong>, a reset link is on its way. The link
          works once and expires soon, so use it right away.
        </SuccessAlert>
      ) : (
        <form onSubmit={onSubmit} className="space-y-4" noValidate>
          <ErrorAlert error={error} />
          <TextField
            label="Work email"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
          <Button type="submit" className="w-full" disabled={submitting || !email}>
            {submitting ? "Sending…" : "Send reset link"}
          </Button>
        </form>
      )}
      <p className="mt-6 text-center text-sm">
        <Link to="/login" className="font-medium text-indigo-600 hover:underline">
          Back to sign in
        </Link>
      </p>
    </AuthCard>
  );
}
