import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useAuth } from "../../auth/AuthContext";
import { Button, ErrorAlert, SuccessAlert } from "../../components/ui";
import { usersApi, type UserFilters } from "../../services/users";
import { ROLE_LABELS, type AssignableRole, type User, type UserStatus } from "../../types/auth";
import { formatDateTime } from "../../utils/format";
import { useOrgOptions } from "../../hooks/useOrgOptions";
import { EditUserDialog } from "./EditUserDialog";
import { InviteUserDialog } from "./InviteUserDialog";

const PAGE_SIZE = 25;

const STATUS_LABEL: Record<UserStatus, string> = {
  active: "Active",
  invited: "Invited",
  disabled: "Deactivated",
};

const STATUS_STYLE: Record<UserStatus, string> = {
  active: "bg-emerald-50 text-emerald-700",
  invited: "bg-amber-50 text-amber-700",
  disabled: "bg-slate-100 text-slate-600",
};

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return debounced;
}

function RowActions({ user, isSelf, onEdit }: { user: User; isSelf: boolean; onEdit(): void }) {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const done = (message: string) => async () => {
    await queryClient.invalidateQueries({ queryKey: ["users"] });
    setNotice(message);
  };
  const deactivate = useMutation({
    mutationFn: () => usersApi.deactivate(user.id),
    onSuccess: done("Deactivated"),
  });
  const reactivate = useMutation({
    mutationFn: () => usersApi.reactivate(user.id),
    onSuccess: done("Reactivated"),
  });
  const resend = useMutation({
    mutationFn: () => usersApi.resendInvite(user.id),
    onSuccess: done("Invitation sent"),
  });
  const setRole = useMutation({
    mutationFn: (role: AssignableRole) => usersApi.setRoles(user.id, [role]),
    onSuccess: done("Role updated"),
  });
  const error = deactivate.error ?? reactivate.error ?? resend.error ?? setRole.error;
  const busy = deactivate.isPending || reactivate.isPending || resend.isPending || setRole.isPending;
  const currentRole = (user.roles[0] ?? "agent") as AssignableRole;

  if (isSelf) {
    return (
      <div className="flex items-center justify-end gap-2">
        <span className="text-xs text-slate-400">You</span>
        <Button variant="secondary" className="!py-1 text-xs" onClick={onEdit}>
          Edit
        </Button>
      </div>
    );
  }

  return (
    <div className="flex flex-col items-end gap-1">
      <div className="flex flex-wrap justify-end gap-2">
        <Button
          variant="secondary"
          className="!py-1 text-xs"
          aria-label={`Edit ${user.full_name}`}
          onClick={onEdit}
        >
          Edit
        </Button>
        <label className="sr-only" htmlFor={`role-${user.id}`}>
          Role for {user.full_name}
        </label>
        <select
          id={`role-${user.id}`}
          value={currentRole}
          disabled={busy || user.status === "disabled"}
          onChange={(e) => setRole.mutate(e.target.value as AssignableRole)}
          className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs"
        >
          <option value="agent">Agent</option>
          <option value="supervisor">Supervisor</option>
          <option value="org_admin">Organization admin</option>
        </select>
        {user.status === "invited" && (
          <Button variant="secondary" className="!py-1 text-xs" disabled={busy} onClick={() => resend.mutate()}>
            Resend invite
          </Button>
        )}
        {user.status === "disabled" ? (
          <Button variant="secondary" className="!py-1 text-xs" disabled={busy} onClick={() => reactivate.mutate()}>
            Reactivate
          </Button>
        ) : (
          <Button
            variant="danger"
            className="!py-1 text-xs"
            disabled={busy}
            onClick={() => {
              if (window.confirm(`Deactivate ${user.full_name}? They will be signed out immediately.`)) {
                deactivate.mutate();
              }
            }}
          >
            Deactivate
          </Button>
        )}
      </div>
      {error ? (
        <p role="alert" className="max-w-xs text-right text-xs text-red-700">
          {(error as Error).message}
        </p>
      ) : (
        notice && <p className="text-xs text-emerald-700">{notice}</p>
      )}
    </div>
  );
}

export function UsersPage() {
  const { user: me, can } = useAuth();
  const canManage = can("users:manage");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState<UserStatus | "">("");
  const [paging, setPaging] = useState({ key: "", page: 1 });
  const [teamId, setTeamId] = useState("");
  const [editing, setEditing] = useState<User | null>(null);
  const [inviting, setInviting] = useState(false);
  const { teams } = useOrgOptions();
  const [invited, setInvited] = useState<string | null>(null);
  const q = useDebounced(search.trim(), 300);

  // The page belongs to one set of filters: changing them starts again from page 1.
  const filterKey = `${q}|${status}|${teamId}`;
  const page = paging.key === filterKey ? paging.page : 1;
  const setPage = (next: number) => setPaging({ key: filterKey, page: next });

  const filters: UserFilters = { q, status, team_id: teamId, page, page_size: PAGE_SIZE };
  const users = useQuery({
    queryKey: ["users", filters],
    queryFn: () => usersApi.list(filters),
    placeholderData: keepPreviousData,
  });
  const total = users.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Employees</h1>
          <p className="mt-1 text-sm text-slate-600">
            {canManage
              ? "Invite employees, assign roles and manage access."
              : "Employees you can see."}
          </p>
        </div>
        {canManage && <Button onClick={() => setInviting(true)}>Invite employee</Button>}
      </header>

      {invited && <SuccessAlert>Invitation sent to {invited}.</SuccessAlert>}

      <div className="flex flex-wrap gap-3">
        <input
          type="search"
          aria-label="Search employees"
          placeholder="Search by name, email or employee code"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="w-full max-w-sm rounded-md border border-slate-300 px-3 py-2 text-sm"
        />
        <select
          aria-label="Filter by status"
          value={status}
          onChange={(e) => setStatus(e.target.value as UserStatus | "")}
          className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All statuses</option>
          <option value="active">Active</option>
          <option value="invited">Invited</option>
          <option value="disabled">Deactivated</option>
        </select>
        {teams.length > 0 && (
          <select
            aria-label="Filter by team"
            value={teamId}
            onChange={(e) => setTeamId(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            <option value="">All teams</option>
            {teams.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        )}
      </div>

      <ErrorAlert error={users.error} />

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
            <tr>
              <th scope="col" className="px-4 py-3">Name</th>
              <th scope="col" className="px-4 py-3">Employee code</th>
              <th scope="col" className="px-4 py-3">Role</th>
              <th scope="col" className="px-4 py-3">Team</th>
              <th scope="col" className="px-4 py-3">Status</th>
              <th scope="col" className="px-4 py-3">Last sign-in</th>
              {canManage && <th scope="col" className="px-4 py-3 text-right">Actions</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {users.isPending && (
              <tr>
                <td colSpan={7} className="px-4 py-6 text-center text-slate-500">
                  Loading employees…
                </td>
              </tr>
            )}
            {users.data?.items.length === 0 && (
              <tr>
                <td colSpan={7} className="px-4 py-6 text-center text-slate-500">
                  No employees match.
                </td>
              </tr>
            )}
            {users.data?.items.map((u) => (
              <tr key={u.id}>
                <td className="px-4 py-3">
                  <p className="font-medium">{u.full_name}</p>
                  <p className="text-slate-500">{u.email}</p>
                </td>
                <td className="px-4 py-3 text-slate-700">{u.employee_code ?? "—"}</td>
                <td className="px-4 py-3">{u.roles.map((r) => ROLE_LABELS[r] ?? r).join(", ")}</td>
                <td className="px-4 py-3 text-slate-700">{u.team?.name ?? "—"}</td>
                <td className="px-4 py-3">
                  <span className={`rounded px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[u.status]}`}>
                    {STATUS_LABEL[u.status]}
                  </span>
                </td>
                <td className="px-4 py-3 text-slate-600">{formatDateTime(u.last_login_at)}</td>
                {canManage && (
                  <td className="px-4 py-3 text-right">
                    <RowActions user={u} isSelf={u.id === me?.id} onEdit={() => setEditing(u)} />
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <nav aria-label="Pagination" className="flex items-center justify-between text-sm text-slate-600">
        <p>
          {total} employee{total === 1 ? "" : "s"} · page {page} of {pages}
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

      {editing && <EditUserDialog user={editing} onClose={() => setEditing(null)} />}

      {inviting && (
        <InviteUserDialog
          onClose={() => setInviting(false)}
          onInvited={(user) => {
            setInviting(false);
            setInvited(user.email);
          }}
        />
      )}
    </div>
  );
}
