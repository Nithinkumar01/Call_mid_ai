import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import { useAuth } from "../../auth/AuthContext";
import { Button, ErrorAlert } from "../../components/ui";
import { analyticsApi } from "../../services/analytics";
import { teamsApi } from "../../services/organization";
import { usersApi } from "../../services/users";
import type { MemberRole, TeamDetail, TeamMember } from "../../types/organization";
import { TeamForm } from "./TeamsPage";

function pct(value: string | null | undefined): string {
  return value == null ? "—" : `${Number(value).toFixed(1)}%`;
}

/** TEAM-03: the team's last 30 days (same numbers and rules as the dashboard). */
function TeamPerformance({ teamId }: { teamId: string }) {
  const overview = useQuery({
    queryKey: ["analytics", "overview", { team_id: teamId }],
    queryFn: () => analyticsApi.overview({ team_id: teamId }),
  });
  const agents = useQuery({
    queryKey: ["analytics", "agents", { team_id: teamId }],
    queryFn: () => analyticsApi.agents({ team_id: teamId }),
  });
  const o = overview.data;
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5">
      <h2 className="text-sm font-medium text-slate-600">Performance, last 30 days</h2>
      <ErrorAlert error={overview.error ?? agents.error} />
      {o && (
        <dl className="mt-3 grid gap-3 sm:grid-cols-4">
          {[
            ["Calls", String(o.calls.total)],
            ["Talk time", `${Number(o.calls.total_minutes).toFixed(0)} min`],
            ["Average QA score", pct(o.qa.average_percent)],
            ["Escalation rate", pct(o.escalations.rate_percent)],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-slate-500">{label}</dt>
              <dd className="text-xl font-semibold tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
      )}
      {agents.data && agents.data.rows.length > 0 && (
        <table className="mt-4 w-full text-left text-sm">
          <thead className="text-xs text-slate-500">
            <tr>
              <th className="py-1 pr-3 font-medium">Agent</th>
              <th className="py-1 pr-3 text-right font-medium">Calls</th>
              <th className="py-1 pr-3 text-right font-medium">Avg QA</th>
              <th className="py-1 text-right font-medium">Escalations</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {agents.data.rows.map((r) => (
              <tr key={r.id ?? r.name} className="border-t border-slate-100">
                <td className="py-1 pr-3">{r.name}</td>
                <td className="py-1 pr-3 text-right">{r.calls}</td>
                <td className="py-1 pr-3 text-right">{pct(r.average_qa_percent)}</td>
                <td className="py-1 text-right">{r.escalations}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="mt-3 text-xs text-slate-500">Results from the test AI model are left out. Full filters are on the dashboard.</p>
    </section>
  );
}

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return debounced;
}

function AddMember({ team }: { team: TeamDetail }) {
  const queryClient = useQueryClient();
  const [role, setRole] = useState<MemberRole>("agent");
  const [q, setQ] = useState("");
  const [userId, setUserId] = useState("");
  const query = useDebounced(q.trim(), 300);
  // Supervisors can be org admins too; the API enforces the exact rule.
  const candidates = useQuery({
    queryKey: ["users", "candidates", role, query],
    queryFn: () =>
      usersApi.list({ q: query, role: role === "agent" ? "agent" : "", page_size: 20 }),
  });
  const memberIds = new Set([...team.agents, ...team.supervisors].map((m) => m.user_id));
  const options = (candidates.data?.items ?? []).filter(
    (u) =>
      !memberIds.has(u.id) &&
      u.status !== "disabled" &&
      (role === "agent" || u.roles.some((r) => r === "supervisor" || r === "org_admin")),
  );
  const selected = options.find((u) => u.id === userId);
  const add = useMutation({
    mutationFn: () => teamsApi.addMember(team.id, userId, role),
    onSuccess: (updated) => {
      queryClient.setQueryData(["teams", team.id], updated);
      void queryClient.invalidateQueries({ queryKey: ["users"] });
      setUserId("");
      setQ("");
    },
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (userId) add.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="space-y-3 rounded-xl border border-slate-200 bg-white p-5">
      <h2 className="font-semibold">Add to team</h2>
      <ErrorAlert error={add.error} />
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="block font-medium text-slate-800">As</span>
          <select
            value={role}
            onChange={(e) => {
              setRole(e.target.value as MemberRole);
              setUserId("");
            }}
            className="mt-1 rounded-md border border-slate-300 bg-white px-3 py-2"
          >
            <option value="agent">Agent</option>
            <option value="supervisor">Supervisor</option>
          </select>
        </label>
        <label className="text-sm">
          <span className="block font-medium text-slate-800">Find employee</span>
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Name, email or code"
            className="mt-1 rounded-md border border-slate-300 px-3 py-2"
          />
        </label>
        <label className="text-sm">
          <span className="block font-medium text-slate-800">Employee</span>
          <select
            value={userId}
            onChange={(e) => setUserId(e.target.value)}
            className="mt-1 min-w-56 rounded-md border border-slate-300 bg-white px-3 py-2"
          >
            <option value="">Select…</option>
            {options.map((u) => (
              <option key={u.id} value={u.id}>
                {u.full_name}
                {u.team ? ` (in ${u.team.name})` : ""}
              </option>
            ))}
          </select>
        </label>
        <Button type="submit" disabled={!userId || add.isPending}>
          {add.isPending ? "Adding…" : "Add"}
        </Button>
      </div>
      {role === "agent" && selected?.team && (
        <p className="text-xs text-amber-700">
          {selected.full_name} will move from {selected.team.name}: an agent belongs to one team.
        </p>
      )}
    </form>
  );
}

function MemberList({
  title,
  members,
  team,
  canManage,
  empty,
}: {
  title: string;
  members: TeamMember[];
  team: TeamDetail;
  canManage: boolean;
  empty: string;
}) {
  const queryClient = useQueryClient();
  const remove = useMutation({
    mutationFn: (userId: string) => teamsApi.removeMember(team.id, userId),
    onSuccess: (updated) => {
      queryClient.setQueryData(["teams", team.id], updated);
      void queryClient.invalidateQueries({ queryKey: ["users"] });
    },
  });
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5">
      <h2 className="font-semibold">
        {title} <span className="text-sm font-normal text-slate-500">({members.length})</span>
      </h2>
      <ErrorAlert error={remove.error} />
      {members.length === 0 ? (
        <p className="mt-3 text-sm text-slate-500">{empty}</p>
      ) : (
        <ul className="mt-3 divide-y divide-slate-200">
          {members.map((m) => (
            <li key={m.user_id} className="flex items-center justify-between gap-4 py-2 text-sm">
              <div>
                <p className="font-medium">{m.full_name}</p>
                <p className="text-slate-500">
                  {m.email}
                  {m.employee_code ? ` · ${m.employee_code}` : ""}
                  {m.status !== "active" ? ` · ${m.status}` : ""}
                </p>
              </div>
              {canManage && (
                <Button
                  variant="secondary"
                  className="!py-1 text-xs"
                  disabled={remove.isPending}
                  aria-label={`Remove ${m.full_name}`}
                  onClick={() => remove.mutate(m.user_id)}
                >
                  Remove
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function TeamDetailPage() {
  const { teamId = "" } = useParams();
  const { can } = useAuth();
  const canManage = can("teams:manage");
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const team = useQuery({ queryKey: ["teams", teamId], queryFn: () => teamsApi.get(teamId) });
  const archive = useMutation({
    mutationFn: (archived: boolean) =>
      archived ? teamsApi.unarchive(teamId) : teamsApi.archive(teamId),
    onSuccess: (updated) => {
      queryClient.setQueryData(["teams", teamId], updated);
      void queryClient.invalidateQueries({ queryKey: ["teams"] });
    },
  });

  if (team.isPending) return <p className="text-sm text-slate-500">Loading team…</p>;
  if (!team.data) return <ErrorAlert error={team.error} />;
  const t = team.data;
  const archived = Boolean(t.archived_at);

  return (
    <div className="space-y-6">
      <Link to="/teams" className="text-sm font-medium text-indigo-600 hover:underline">
        ← All teams
      </Link>
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">
            {t.name}
            {archived && (
              <span className="ml-2 rounded bg-slate-100 px-2 py-0.5 align-middle text-xs text-slate-600">
                Archived
              </span>
            )}
          </h1>
          {t.description && <p className="mt-1 text-sm text-slate-600">{t.description}</p>}
        </div>
        {canManage && (
          <div className="flex gap-2">
            <Button variant="secondary" onClick={() => setEditing(true)}>
              Edit
            </Button>
            <Button
              variant={archived ? "secondary" : "danger"}
              disabled={archive.isPending}
              onClick={() => archive.mutate(archived)}
            >
              {archived ? "Restore team" : "Archive team"}
            </Button>
          </div>
        )}
      </header>
      <ErrorAlert error={archive.error} />

      {can("analytics:read") && <TeamPerformance teamId={t.id} />}
      {canManage && !archived && <AddMember team={t} />}
      <div className="grid gap-6 lg:grid-cols-2">
        <MemberList
          title="Supervisors"
          members={t.supervisors}
          team={t}
          canManage={canManage}
          empty="No supervisors assigned."
        />
        <MemberList
          title="Agents"
          members={t.agents}
          team={t}
          canManage={canManage}
          empty="No agents in this team yet."
        />
      </div>

      {editing && (
        <TeamForm team={t} onClose={() => setEditing(false)} onSaved={() => setEditing(false)} />
      )}
    </div>
  );
}
