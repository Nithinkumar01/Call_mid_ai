import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { useAuth } from "../../auth/AuthContext";
import { Modal } from "../../components/Modal";
import { Button, ErrorAlert, TextField } from "../../components/ui";
import { branchesApi, type BranchInput } from "../../services/organization";
import type { Branch } from "../../types/organization";

const CODE_PATTERN = /^[A-Za-z0-9._-]{1,32}$/;

function BranchDialog({ branch, onClose }: { branch: Branch | null; onClose(): void }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState<BranchInput>({
    name: branch?.name ?? "",
    code: branch?.code ?? "",
    city: branch?.city ?? "",
    address: branch?.address ?? "",
    phone: branch?.phone ?? "",
    timezone: branch?.timezone ?? "",
  });
  const [touched, setTouched] = useState(false);
  const save = useMutation({
    mutationFn: () => (branch ? branchesApi.update(branch.id, form) : branchesApi.create(form)),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["branches"] });
      onClose();
    },
  });
  const set = (key: keyof BranchInput) => (value: string) => setForm((f) => ({ ...f, [key]: value }));
  const errors = {
    name: form.name.trim() ? undefined : "Enter a name.",
    code: CODE_PATTERN.test(form.code) ? undefined : "Letters, numbers, dot, dash or underscore (max 32).",
  };

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    if (!errors.name && !errors.code) save.mutate();
  }

  return (
    <Modal title={branch ? "Edit branch" : "Add branch"} onClose={onClose}>
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <ErrorAlert error={save.error} />
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField label="Name" value={form.name} error={touched ? errors.name : undefined} onChange={(e) => set("name")(e.target.value)} />
          <TextField label="Code" value={form.code} error={touched ? errors.code : undefined} onChange={(e) => set("code")(e.target.value)} />
          <TextField label="City" value={form.city} onChange={(e) => set("city")(e.target.value)} />
          <TextField label="Phone" type="tel" value={form.phone} onChange={(e) => set("phone")(e.target.value)} />
        </div>
        <TextField label="Address" value={form.address} onChange={(e) => set("address")(e.target.value)} />
        <TextField
          label="Time zone (optional)"
          hint="Leave empty to use the organization's time zone."
          value={form.timezone}
          onChange={(e) => set("timezone")(e.target.value)}
        />
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? "Saving…" : "Save branch"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

export function BranchesPage() {
  const { can } = useAuth();
  const canManage = can("branches:manage");
  const queryClient = useQueryClient();
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<Branch | "new" | null>(null);
  const branches = useQuery({
    queryKey: ["branches", q],
    queryFn: () => branchesApi.list({ q, page_size: 100 }),
  });
  const remove = useMutation({
    mutationFn: branchesApi.remove,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["branches"] }),
  });

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Branches</h1>
          <p className="mt-1 text-sm text-slate-600">Locations your employees and teams work from.</p>
        </div>
        {canManage && <Button onClick={() => setEditing("new")}>Add branch</Button>}
      </header>

      <input
        type="search"
        aria-label="Search branches"
        placeholder="Search by name, code or city"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        className="w-full max-w-sm rounded-md border border-slate-300 px-3 py-2 text-sm"
      />
      <ErrorAlert error={branches.error ?? remove.error} />

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
            <tr>
              <th scope="col" className="px-4 py-3">Branch</th>
              <th scope="col" className="px-4 py-3">City</th>
              <th scope="col" className="px-4 py-3">Employees</th>
              <th scope="col" className="px-4 py-3">Teams</th>
              {canManage && <th scope="col" className="px-4 py-3 text-right">Actions</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {branches.data?.items.length === 0 && (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-slate-500">
                  {q ? "No branches match." : "No branches yet."}
                </td>
              </tr>
            )}
            {branches.data?.items.map((b) => (
              <tr key={b.id}>
                <td className="px-4 py-3">
                  <p className="font-medium">{b.name}</p>
                  <p className="text-slate-500">{b.code}</p>
                </td>
                <td className="px-4 py-3 text-slate-700">{b.city ?? "—"}</td>
                <td className="px-4 py-3">{b.employee_count}</td>
                <td className="px-4 py-3">{b.team_count}</td>
                {canManage && (
                  <td className="px-4 py-3 text-right">
                    <div className="flex justify-end gap-2">
                      <Button variant="secondary" className="!py-1 text-xs" onClick={() => setEditing(b)}>
                        Edit
                      </Button>
                      <Button
                        variant="danger"
                        className="!py-1 text-xs"
                        disabled={remove.isPending}
                        onClick={() => {
                          if (window.confirm(`Delete branch ${b.name}?`)) remove.mutate(b.id);
                        }}
                      >
                        Delete
                      </Button>
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {editing && (
        <BranchDialog branch={editing === "new" ? null : editing} onClose={() => setEditing(null)} />
      )}
    </div>
  );
}
