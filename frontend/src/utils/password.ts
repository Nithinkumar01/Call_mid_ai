export const PASSWORD_HINT = "At least 10 characters. A passphrase of a few words works well.";

/** Mirrors the server's length rule for instant feedback; the server checks the rest. */
export function passwordProblem(password: string): string | undefined {
  if (password.length > 0 && password.length < 10) return "Use at least 10 characters.";
  if (password.length > 128) return "Use at most 128 characters.";
  return undefined;
}
