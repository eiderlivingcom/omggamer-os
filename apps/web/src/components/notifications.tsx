"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { Icon } from "./icon";
import { cx, relTime } from "./ui";

export type Note = {
  id: string;
  kind: string;
  title: string;
  body: string;
  link: string | null;
  tone: "info" | "ok" | "warn" | "bad";
  read: boolean;
  created_at: string;
};

export const DOT: Record<Note["tone"], string> = {
  info: "bg-brand-500",
  ok: "bg-emerald-500",
  warn: "bg-amber-500",
  bad: "bg-rose-500",
};

export async function markRead(ids: string[] | "all") {
  await api("/notifications/read", { method: "POST", json: ids === "all" ? { all: true } : { ids } });
}

/** Bell with the unread count; opens the latest notifications. Polls every 30 seconds. */
export function NotificationBell({ dark = false }: { dark?: boolean }) {
  const router = useRouter();
  const [data, setData] = useState<{ unread: number; items: Note[] } | null>(null);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      setData(await api<{ unread: number; items: Note[] }>("/notifications?limit=12"));
    } catch {
      /* not allowed or offline: keep the last state */
    }
  }, []);
  useEffect(() => {
    void load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [load]);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  async function go(n: Note) {
    setOpen(false);
    if (!n.read) await markRead([n.id]).catch(() => undefined);
    void load();
    if (n.link) router.push(n.link);
  }

  const unread = data?.unread ?? 0;
  return (
    <div className="relative" ref={box}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        className={cx(
          "relative grid h-10 w-10 place-items-center rounded-lg transition",
          dark ? "text-ink-300 hover:bg-navy-800 hover:text-white" : "text-ink-600 hover:bg-ink-100 hover:text-ink-900",
        )}
      >
        <Icon name="bell" className="h-5 w-5" />
        {unread > 0 && (
          <span className="absolute right-1 top-1 grid h-[18px] min-w-[18px] place-items-center rounded-full bg-rose-500 px-1 text-[10px] font-bold tabular-nums text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 z-50 mt-2 w-[min(380px,calc(100vw-2rem))] overflow-hidden rounded-xl border border-ink-100 bg-white text-ink-900 shadow-xl">
          <div className="flex items-center justify-between border-b border-ink-100 px-4 py-3">
            <span className="text-sm font-semibold">Notifications</span>
            {unread > 0 && (
              <button
                type="button"
                className="text-xs font-medium text-brand-700 hover:underline"
                onClick={async () => {
                  await markRead("all").catch(() => undefined);
                  void load();
                }}
              >
                Mark all read
              </button>
            )}
          </div>
          {!data?.items.length ? (
            <p className="px-4 py-8 text-center text-sm text-ink-500">Nothing yet. New orders, pre-order stock and problems show up here.</p>
          ) : (
            <ul className="max-h-[420px] divide-y divide-ink-100 overflow-y-auto">
              {data.items.map((n) => (
                <li key={n.id}>
                  <button type="button" onClick={() => go(n)} className={cx("flex w-full gap-3 px-4 py-3 text-left hover:bg-ink-50", !n.read && "bg-brand-50/40")}>
                    <span className={cx("mt-1.5 h-2 w-2 shrink-0 rounded-full", n.read ? "bg-ink-200" : DOT[n.tone])} aria-hidden />
                    <span className="min-w-0 flex-1">
                      <span className={cx("block text-sm", n.read ? "text-ink-700" : "font-semibold text-ink-900")}>{n.title}</span>
                      {n.body && <span className="mt-0.5 line-clamp-2 block text-xs text-ink-500">{n.body}</span>}
                      <span className="mt-1 block text-[11px] text-ink-400">{relTime(n.created_at)}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          <Link href="/notifications" onClick={() => setOpen(false)} className="block border-t border-ink-100 px-4 py-2.5 text-center text-sm font-medium text-brand-700 hover:bg-ink-50">
            See all notifications
          </Link>
        </div>
      )}
    </div>
  );
}
