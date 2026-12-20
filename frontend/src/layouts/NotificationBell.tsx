import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { NotificationRow } from "../pages/notifications/NotificationsPage";
import { useMarkRead } from "../pages/notifications/shared";
import { notificationsApi } from "../services/analytics";

/** Unread count (polled every 30 s) with the latest few in a drop-down. */
export function NotificationBell() {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const count = useQuery({
    queryKey: ["notifications", "unread"],
    queryFn: () => notificationsApi.unreadCount(),
    refetchInterval: 30_000,
  });
  const latest = useQuery({
    queryKey: ["notifications", "latest"],
    queryFn: () => notificationsApi.list({ page_size: 5 }),
    enabled: open,
  });
  const markRead = useMarkRead();
  const unread = count.data?.unread ?? 0;

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  return (
    <div ref={box} className="relative">
      <button
        type="button"
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="relative rounded-md p-2 text-slate-600 hover:bg-slate-100"
      >
        <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
          <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
        </svg>
        {unread > 0 && (
          <span className="absolute -top-0.5 -right-0.5 min-w-5 rounded-full bg-indigo-600 px-1 text-center text-xs font-semibold text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 z-20 mt-2 w-96 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-lg">
          <div className="divide-y divide-slate-100">
            {latest.data?.items.map((item) => (
              <NotificationRow
                key={item.id}
                item={item}
                onOpen={(n) => {
                  if (n.read_at === null) markRead.mutate(n.id);
                  setOpen(false);
                }}
              />
            ))}
            {latest.data?.items.length === 0 && <p className="px-4 py-4 text-sm text-slate-500">No notifications yet.</p>}
            {latest.isPending && <p className="px-4 py-4 text-sm text-slate-500">Loading…</p>}
          </div>
          <Link to="/notifications" onClick={() => setOpen(false)} className="block border-t border-slate-200 px-4 py-2 text-center text-sm font-medium text-indigo-600 hover:bg-slate-50">
            See all notifications
          </Link>
        </div>
      )}
    </div>
  );
}
