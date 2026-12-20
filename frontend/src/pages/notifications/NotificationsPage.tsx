import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { Button, ErrorAlert } from "../../components/ui";
import { notificationsApi } from "../../services/analytics";
import type { NotificationItem } from "../../types/analytics";
import { formatDateTime } from "../calls/format";
import { ALERT, TYPE_LABELS, useMarkRead } from "./shared";

const PAGE_SIZE = 25;

export function NotificationRow({ item, onOpen }: { item: NotificationItem; onOpen: (item: NotificationItem) => void }) {
  const unread = item.read_at === null;
  const tone = ALERT.includes(item.type) ? "bg-amber-50 text-amber-800" : "bg-slate-100 text-slate-700";
  const content = (
    <>
      <div className="flex items-center gap-2">
        {unread && <span className="h-2 w-2 shrink-0 rounded-full bg-indigo-600" aria-label="Unread" />}
        <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${tone}`}>{TYPE_LABELS[item.type] ?? item.type}</span>
        <span className="text-xs text-slate-500">{formatDateTime(item.created_at)}</span>
      </div>
      <p className={`mt-1 text-sm ${unread ? "font-semibold text-slate-900" : "text-slate-800"}`}>{item.title}</p>
      <p className="text-sm text-slate-600">{item.body}</p>
    </>
  );
  return item.link ? (
    <Link to={item.link} onClick={() => onOpen(item)} className="block px-4 py-3 hover:bg-slate-50">
      {content}
    </Link>
  ) : (
    <button type="button" onClick={() => onOpen(item)} className="block w-full px-4 py-3 text-left hover:bg-slate-50">
      {content}
    </button>
  );
}

/** NOT-01: everything addressed to the signed-in user. */
export function NotificationsPage() {
  const client = useQueryClient();
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [page, setPage] = useState(1);
  const list = useQuery({
    queryKey: ["notifications", "list", unreadOnly, page],
    queryFn: () => notificationsApi.list({ unread_only: unreadOnly, page, page_size: PAGE_SIZE }),
    placeholderData: keepPreviousData,
  });
  const markRead = useMarkRead();
  const readAll = useMutation({
    mutationFn: () => notificationsApi.markAllRead(),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const total = list.data?.total ?? 0;
  const lastPage = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Notifications</h1>
          <p className="mt-1 text-sm text-slate-600">
            {list.data ? `${list.data.unread} unread` : " "} · Email delivery follows your
            organization&apos;s notification settings.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" checked={unreadOnly} onChange={(e) => { setUnreadOnly(e.target.checked); setPage(1); }} />
            Unread only
          </label>
          <Button variant="secondary" disabled={!list.data?.unread || readAll.isPending} onClick={() => readAll.mutate()}>
            Mark all as read
          </Button>
        </div>
      </header>
      <ErrorAlert error={list.error ?? readAll.error ?? markRead.error} />
      <section className="divide-y divide-slate-100 overflow-hidden rounded-xl border border-slate-200 bg-white">
        {list.data?.items.map((item) => (
          <NotificationRow key={item.id} item={item} onOpen={(n) => n.read_at === null && markRead.mutate(n.id)} />
        ))}
        {list.data && list.data.items.length === 0 && (
          <p className="px-4 py-6 text-sm text-slate-500">{unreadOnly ? "Nothing unread." : "No notifications yet."}</p>
        )}
        {list.isPending && <p className="px-4 py-6 text-sm text-slate-500">Loading…</p>}
      </section>
      {lastPage > 1 && (
        <div className="flex items-center gap-3 text-sm">
          <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <span>Page {page} of {lastPage}</span>
          <Button variant="secondary" disabled={page >= lastPage} onClick={() => setPage(page + 1)}>Next</Button>
        </div>
      )}
    </div>
  );
}
