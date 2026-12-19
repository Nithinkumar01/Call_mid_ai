import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { useAuth } from "../../auth/AuthContext";
import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, SelectField, TextField } from "../../components/ui";
import { branchesApi, teamsApi, type TeamFilters } from "../../services/organization";
import type { Branch, Team } from "../../types/organization";

/** Shared by the team create and edit dialogs. */
export function TeamForm({
  team,
  onSaved,
  onClose,
}: {
  team: Team | null;
  onSaved(id: string): void;
  onClose(): void;
}) {
  const queryClient = useQueryClient();
  const [name, setName] = useState(team?.name ?? "");
  const [description, setDescription] = useState(team?.description ?? "");
  const [branchId, setBranchId] = useState(team?.branch_id ?? "");
  const branches = useQuery({
    queryKey: ["branches", "all"],
    queryFn: () => branchesApi.list({ page_size: 100 }),
  });
  const save = useMutation({
    mutationFn: () => {
      const input = { name, description, branch_id: branchId };
      return team ? teamsApi.update(team.id, input) : teamsApi.create(input);
    },
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: ["teams"] });
      onSaved(saved.id);
    },
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (name.trim()) save.mutate();
  }

  return (
    <Modal title={team ? "Edit team" : "Create team"} onClose={onClose}>
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <ErrorAlert error={save.error} />
        <TextField label="Team name" value={name} onChange={(e) => setName(e.target.value)} />
        <TextField
          label="Description (optional)"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
        <SelectField label="Branch" value={branchId} onChange={(e) => setBranchId(e.target.value)}>
          <option value="">No branch</option>
          {branches.data?.items.map((b: Branch) => (
            <option key={b.id} value={b.id}>
              {b.name} ({b.code})
            </option>
          ))}
        </SelectField>
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={save.isPending || !name.trim()}>
            {save.isPending ? "Saving…" : team ? "Save team" : "Create team"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

export function TeamsPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const canManage = can("teams:manage");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<NonNullable<TeamFilters["status"]>>("active");
  const [creating, setCreating] = useState(false);
  const teams = useQuery({
    queryKey: ["teams", { q, status }],
    queryFn: () => teamsApi.list({ q, status, page_size: 100 }),
    placeholderData: keepPreviousData,
  });

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Teams</h1>
          <p className="mt-1 text-sm text-slate-600">
            {canManage
              ? "Group agents into teams and assign their supervisors."
              : "The teams you supervise."}
          </p>
        </div>
        {canManage && <Button onClick={() => setCreating(true)}>Create team</Button>}
      </header>

      <div className="flex flex-wrap gap-3">
        <input
          type="search"
          aria-label="Search teams"
          placeholder="Search teams"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="w-full max-w-sm rounded-md border border-slate-300 px-3 py-2 text-sm"
        />
        <select
          aria-label="Filter teams"
          value={status}
          onChange={(e) => setStatus(e.target.value as NonNullable<TeamFilters["status"]>)}
          className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="active">Active teams</option>
          <option value="archived">Archived teams</option>
          <option value="all">All teams</option>
        </select>
      </div>
      <ErrorAlert error={teams.error} />

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
            <tr>
              <th scope="col" className="px-4 py-3">Team</th>
              <th scope="col" className="px-4 py-3">Agents</th>
              <th scope="col" className="px-4 py-3">Supervisors</th>
              <th scope="col" className="px-4 py-3">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {teams.data?.items.length === 0 && (
              <tr>
                <td colSpan={4} className="px-4 py-6 text-center text-slate-500">
                  No teams to show.
                </td>
              </tr>
            )}
            {teams.data?.items.map((t) => (
              <tr key={t.id}>
                <td className="px-4 py-3">
                  <Link to={`/teams/${t.id}`} className="font-medium text-indigo-700 hover:underline">
                    {t.name}
                  </Link>
                  {t.description && <p className="text-slate-500">{t.description}</p>}
                </td>
                <td className="px-4 py-3">{t.agent_count}</td>
                <td className="px-4 py-3 text-slate-700">
                  {t.supervisors.map((s) => s.full_name).join(", ") || "—"}
                </td>
                <td className="px-4 py-3">{t.archived_at ? "Archived" : "Active"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {creating && (
        <TeamForm
          team={null}
          onClose={() => setCreating(false)}
          onSaved={(id) => void navigate(`/teams/${id}`)}
        />
      )}
    </div>
  );
}
