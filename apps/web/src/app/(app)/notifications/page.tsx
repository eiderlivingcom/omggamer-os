"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { DOT, markRead, type Note } from "@/components/notifications";
import { Button, Card, Empty, Notice, PageHeader, cx, fmtDate, relTime } from "@/components/ui";
import { api, ApiError } from "@/lib/api";

const KINDS: [string, string][] = [
  ["", "Everything"],
  ["order_new", "New orders"],
  ["order_attention", "Needs attention"],
  ["preorder", "Pre-orders"],
];

export default function NotificationsPage() {
  const [data, setData] = useState<{ unread: number; items: Note[] } | null>(null);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [kind, setKind] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api<{ unread: number; items: Note[] }>(`/notifications?limit=200${unreadOnly ? "&unread=true" : ""}`));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not load notifications.");
    }
  }, [unreadOnly]);
  useEffect(() => {
    void load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [load]);

  const items = (data?.items ?? []).filter((n) => !kind || n.kind === kind || (kind === "preorder" && n.kind.startsWith("preorder")));

  return (
    <>
      <PageHeader
        title="Notifications"
        description="New orders, orders that need a person, pre-orders whose product is back in stock, and pre-order payments."
        actions={data && data.unread > 0 ? <Button variant="ghost" onClick={async () => { await markRead("all"); void load(); }}>Mark all read</Button> : undefined}
      />
      {error && <div className="mb-4"><Notice tone="bad">{error}</Notice></div>}
      <Card
        title={data ? `${data.unread} unread` : "Notifications"}
        aside={
          <div className="flex flex-wrap items-center gap-2">
            <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Show" className="h-8 rounded-md border border-ink-200 bg-white px-2 text-sm">
              {KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
            <label className="flex items-center gap-2 text-sm text-ink-700"><input type="checkbox" checked={unreadOnly} onChange={(e) => setUnreadOnly(e.target.checked)} /> Unread only</label>
          </div>
        }
      >
        {!data ? <div className="h-32 animate-pulse rounded-lg bg-ink-50" /> : items.length === 0 ? (
          <Empty title="Nothing here">New orders, pre-order stock and problems show up here.</Empty>
        ) : (
          <ul className="-my-2 divide-y divide-ink-100">
            {items.map((n) => (
              <li key={n.id} className="flex gap-3 py-3">
                <span className={cx("mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full", n.read ? "bg-ink-200" : DOT[n.tone])} aria-hidden />
                <div className="min-w-0 flex-1">
                  <div className={cx("text-sm", n.read ? "text-ink-700" : "font-semibold text-ink-900")}>
                    {n.link ? (
                      <Link href={n.link} onClick={() => { if (!n.read) void markRead([n.id]); }} className="hover:text-brand-700">{n.title}</Link>
                    ) : n.title}
                  </div>
                  {n.body && <p className="mt-0.5 text-sm text-ink-500">{n.body}</p>}
                </div>
                <div className="shrink-0 text-right">
                  <div className="text-xs text-ink-500" title={fmtDate(n.created_at)}>{relTime(n.created_at)}</div>
                  {!n.read && (
                    <button type="button" className="mt-1 text-xs font-medium text-brand-700 hover:underline" onClick={async () => { await markRead([n.id]); void load(); }}>
                      Mark read
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
