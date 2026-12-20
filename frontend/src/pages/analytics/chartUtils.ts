/** Validated reference-palette slots (light surface) and label helpers for the dashboard charts. */
export const SERIES = {
  blue: "#257de0",
  orange: "#f47230",
  red: "#ec4647",
  gray: "#a3a3a3",
  yellow: "#f2a600",
};

export function shortDate(iso: string): string {
  const [, m, d] = iso.split("-");
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${Number(d)} ${months[Number(m) - 1] ?? ""}`;
}
