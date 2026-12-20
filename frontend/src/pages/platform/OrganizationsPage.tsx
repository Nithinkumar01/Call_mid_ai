import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, TextField } from "../../components/ui";
import { platformJobsApi } from "../../services/billing";
import { platformApi } from "../../services/organization";
import type { ChangeSubscriptionInput } from "../../types/billing";
import type { PlatformOrganization } from "../../types/organization";
import { formatDateTime } from "../../utils/format";

const STATUS_STYLE: Record<string, string> = {
  trial: "bg-sky-50 text-sky-700",
  active: "bg-emerald-50 text-emerald-700",
  past_due: "bg-amber-50 text-amber-700",
  suspended: "bg-red-50 text-red-700",
  cancelled: "bg-slate-100 text-slate-600",
};

function SuspendDialog({ org, onClose }: { org: PlatformOrganization; onClose(): void }) {
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");
  const suspend = useMutation({
    mutationFn: () => platformApi.suspend(org.id, reason.trim()),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["platform", "organizations"] });
      onClose();
    },
  });
  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (reason.trim().length >= 3) suspend.mutate();
  }
  return (
    <Modal
      title={`Suspend ${org.name}?`}
      description="Everyone in this organization is signed out at once and can't sign in until you reactivate it. Their data is kept."
      onClose={onClose}
    >
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <ErrorAlert error={suspend.error} />
        <TextField
          label="Reason (recorded in the audit log)"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="danger" disabled={suspend.isPending || reason.trim().length < 3}>
            {suspend.isPending ? "Suspending…" : "Suspend organization"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

const PLANS = [
  { code: "trial", label: "Free Trial" },
  { code: "starter", label: "Starter" },
  { code: "growth", label: "Growth" },
  { code: "enterprise", label: "Enterprise" },
];

/** BIL-04: set the plan and status by hand (billing is by invoice; nothing is charged here). */
function PlanDialog({ org, onClose }: { org: PlatformOrganization; onClose(): void }) {
  const queryClient = useQueryClient();
  const [plan, setPlan] = useState(org.plan_code ?? "starter");
  const [status, setStatus] = useState<ChangeSubscriptionInput["status"]>("active");
  const [end, setEnd] = useState("");
  const [reason, setReason] = useState("");
  const change = useMutation({
    mutationFn: () => {
      const at = end ? new Date(`${end}T23:59:59`).toISOString() : undefined;
      return platformJobsApi.changeSubscription(org.id, {
        plan_code: plan,
        status,
        reason: reason.trim(),
        ...(status === "trialing" ? { trial_ends_at: at } : { period_end: at }),
      });
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["platform", "organizations"] });
      onClose();
    },
  });
  const select = "mt-1 block w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm";
  return (
    <Modal
      title={`Plan for ${org.name}`}
      description="Starts a new subscription period (the old one is kept in the history). A plan smaller than what the organization already uses is refused."
      onClose={onClose}
    >
      <form
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          if (reason.trim().length >= 3) change.mutate();
        }}
        className="space-y-4"
        noValidate
      >
        <ErrorAlert error={change.error} />
        <label className="block text-sm font-medium text-slate-800">
          Plan
          <select className={select} value={plan} onChange={(e) => setPlan(e.target.value)}>
            {PLANS.map((p) => <option key={p.code} value={p.code}>{p.label}</option>)}
          </select>
        </label>
        <label className="block text-sm font-medium text-slate-800">
          Status
          <select className={select} value={status} onChange={(e) => setStatus(e.target.value as ChangeSubscriptionInput["status"])}>
            <option value="active">Active (paid by invoice)</option>
            <option value="trialing">Free trial</option>
            <option value="past_due">Payment overdue</option>
            <option value="cancelled">Cancelled</option>
          </select>
        </label>
        {status !== "cancelled" && (
          <TextField
            label={status === "trialing" ? "Trial ends on" : "Period ends on"}
            type="date"
            value={end}
            onChange={(e) => setEnd(e.target.value)}
            hint={status === "trialing" ? "Default: the plan's trial length." : "Default: 30 days from today."}
          />
        )}
        <TextField label="Reason (recorded in the audit log)" value={reason} onChange={(e) => setReason(e.target.value)} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={change.isPending || reason.trim().length < 3}>
            {change.isPending ? "Saving…" : "Save plan"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

export function OrganizationsPage() {
  const queryClient = useQueryClient();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [suspending, setSuspending] = useState<PlatformOrganization | null>(null);
  const [planFor, setPlanFor] = useState<PlatformOrganization | null>(null);
  const orgs = useQuery({
    queryKey: ["platform", "organizations", { q, status, page }],
    queryFn: () => platformApi.list({ q, status, page, page_size: 25 }),
    placeholderData: keepPreviousData,
  });
  const reactivate = useMutation({
    mutationFn: platformApi.reactivate,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["platform", "organizations"] }),
  });
  const total = orgs.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / 25));

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold">Organizations</h1>
        <p className="mt-1 text-sm text-slate-600">Every customer organization on the platform.</p>
      </header>
      <div className="flex flex-wrap gap-3">
        <input
          type="search"
          aria-label="Search organizations"
          placeholder="Search by name or slug"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setPage(1);
          }}
          className="w-full max-w-sm rounded-md border border-slate-300 px-3 py-2 text-sm"
        />
        <select
          aria-label="Filter by status"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setPage(1);
          }}
          className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All statuses</option>
          <option value="trial">Trial</option>
          <option value="active">Active</option>
          <option value="past_due">Past due</option>
          <option value="suspended">Suspended</option>
          <option value="cancelled">Cancelled</option>
        </select>
      </div>
      <ErrorAlert error={orgs.error ?? reactivate.error} />

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
            <tr>
              <th scope="col" className="px-4 py-3">Organization</th>
              <th scope="col" className="px-4 py-3">Status</th>
              <th scope="col" className="px-4 py-3">Plan</th>
              <th scope="col" className="px-4 py-3">Seats</th>
              <th scope="col" className="px-4 py-3">Last sign-in</th>
              <th scope="col" className="px-4 py-3 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {orgs.data?.items.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-6 text-center text-slate-500">
                  No organizations match.
                </td>
              </tr>
            )}
            {orgs.data?.items.map((o) => (
              <tr key={o.id}>
                <td className="px-4 py-3">
                  <p className="font-medium">{o.name}</p>
                  <p className="text-slate-500">Since {formatDateTime(o.created_at)}</p>
                </td>
                <td className="px-4 py-3">
                  <span className={`rounded px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[o.status] ?? ""}`}>
                    {o.status.replace("_", " ")}
                  </span>
                  {o.suspended_reason && <p className="mt-1 text-xs text-slate-500">{o.suspended_reason}</p>}
                </td>
                <td className="px-4 py-3">{o.plan_name ?? "—"}</td>
                <td className="px-4 py-3">
                  {o.seats_used}
                  {o.seat_limit != null ? ` / ${o.seat_limit}` : ""}
                </td>
                <td className="px-4 py-3 text-slate-600">{formatDateTime(o.last_activity_at)}</td>
                <td className="space-x-2 px-4 py-3 text-right whitespace-nowrap">
                  <Button variant="secondary" className="!py-1 text-xs" onClick={() => setPlanFor(o)}>
                    Plan
                  </Button>
                  {o.status === "suspended" ? (
                    <Button
                      variant="secondary"
                      className="!py-1 text-xs"
                      disabled={reactivate.isPending}
                      onClick={() => reactivate.mutate(o.id)}
                    >
                      Reactivate
                    </Button>
                  ) : o.status !== "cancelled" ? (
                    <Button variant="danger" className="!py-1 text-xs" onClick={() => setSuspending(o)}>
                      Suspend
                    </Button>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <nav aria-label="Pagination" className="flex items-center justify-between text-sm text-slate-600">
        <p>
          {total} organization{total === 1 ? "" : "s"} · page {page} of {pages}
        </p>
        <div className="flex gap-2">
          <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            Previous
          </Button>
          <Button variant="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>
            Next
          </Button>
        </div>
      </nav>

      {suspending && <SuspendDialog org={suspending} onClose={() => setSuspending(null)} />}
      {planFor && <PlanDialog org={planFor} onClose={() => setPlanFor(null)} />}
    </div>
  );
}
