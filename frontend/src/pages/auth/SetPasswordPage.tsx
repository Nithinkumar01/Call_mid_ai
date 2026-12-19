import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { AuthCard, Button, ErrorAlert, SuccessAlert, TextField } from "../../components/ui";
import { ApiError } from "../../services/api";
import { authApi } from "../../services/auth";
import { PASSWORD_HINT, passwordProblem } from "../../utils/password";

const COPY = {
  reset: {
    title: "Choose a new password",
    subtitle: "You'll be signed out on all devices.",
    action: "Set new password",
    done: "Your password has been changed. You can now sign in with it.",
    invalid: "This reset link is invalid or has expired. Request a new one.",
    retry: { to: "/forgot-password", label: "Request a new link" },
  },
  invite: {
    title: "Accept your invitation",
    subtitle: "Choose a password to activate your account.",
    action: "Activate account",
    done: "Your account is active. Sign in to get started.",
    invalid: "This invitation link is invalid or has expired. Ask your admin to resend it.",
    retry: { to: "/login", label: "Go to sign in" },
  },
} as const;

/** Handles both /reset-password and /accept-invite links: both carry a one-time ?token=. */
export function SetPasswordPage({ mode }: { mode: keyof typeof COPY }) {
  const copy = COPY[mode];
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);

  const passwordError = passwordProblem(password);
  const mismatch = confirm.length > 0 && confirm !== password ? "Passwords don't match." : undefined;
  const tokenRejected = error instanceof ApiError && error.code === "invalid_token";

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await authApi.resetPassword(token, password);
      setDone(true);
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  }

  if (!token || tokenRejected) {
    return (
      <AuthCard title={copy.title}>
        <div role="alert" className="rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
          {copy.invalid}
        </div>
        <p className="mt-6 text-center text-sm">
          <Link to={copy.retry.to} className="font-medium text-indigo-600 hover:underline">
            {copy.retry.label}
          </Link>
        </p>
      </AuthCard>
    );
  }

  if (done) {
    return (
      <AuthCard title={copy.title}>
        <SuccessAlert>{copy.done}</SuccessAlert>
        <p className="mt-6 text-center text-sm">
          <Link to="/login" className="font-medium text-indigo-600 hover:underline">
            Sign in
          </Link>
        </p>
      </AuthCard>
    );
  }

  return (
    <AuthCard title={copy.title} subtitle={copy.subtitle}>
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <ErrorAlert error={error} />
        <TextField
          label="New password"
          type="password"
          autoComplete="new-password"
          hint={PASSWORD_HINT}
          error={passwordError}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <TextField
          label="Confirm password"
          type="password"
          autoComplete="new-password"
          error={mismatch}
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
        <Button
          type="submit"
          className="w-full"
          disabled={submitting || !password || password !== confirm || Boolean(passwordError)}
        >
          {submitting ? "Saving…" : copy.action}
        </Button>
      </form>
    </AuthCard>
  );
}
