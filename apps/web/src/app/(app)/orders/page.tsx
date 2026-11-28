"use client";

import { useCallback, useEffect, useState } from "react";
import { Card, Empty, Notice, PageHeader, Pill, Stat, cx, fmtDate } from "@/components/ui";
import { money } from "@/components/status";
import { api, ApiError } from "@/lib/api";
import { useSession } from "@/lib/session";
import { OrderDetail, type Detail } from "./OrderDetail";

type OrderRow = {
  id: string;
  external_order_id: string;
  order_number: string | null;
  status: string;
  store_status: string | null;
  currency: string;
  total: string;
  attempts: number;
  last_error: string | null;
  created_at: string;
  fulfilled_at: string | null;
};
type Overview = { counts: Record<string, number>; revenue_30d: string; supplier_cost_30d: string; settings: { auto_fulfil: boolean; allow_loss: boolean } };

const TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  received: "info", processing: "info", awaiting_keys: "info", fulfilled: "ok", partially_fulfilled: "warn",
  needs_attention: "bad", cancelled: "muted", refunded: "muted", delivered: "ok", purchased: "info", pending: "muted",
  purchasing: "info", failed: "bad", completed: "ok", unknown: "warn", canceled: "muted",
};
const label = (s: string) => s.replace(/_/g, " ");

export default function OrdersPage() {
  const { can } = useSession();
  const manage = can("orders:manage");
  const [ov, setOv] = useState<Overview | null>(null);
  const [rows, setRows] = useState<OrderRow[] | null>(null);
  const [filter, setFilter] = useState("");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try {
      const params = new URLSearchParams({ limit: "200" });
      if (filter) params.set("status", filter);
      if (q.trim()) params.set("q", q.trim());
      const [o, r] = await Promise.all([api<Overview>("/orders/overview"), api<OrderRow[]>(`/orders?${params}`)]);
      setOv(o);
      setRows(r);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load orders.");
    }
  }, [filter, q]);
  useEffect(() => {
    void load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, [load]);

  async function show(id: string) {
    try {
      setOpen(await api<Detail>(`/orders/${id}`));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not open the order.");
    }
  }

  async function act(path: string, ok: string, confirmText?: string, body: unknown = {}) {
    if (confirmText && !window.confirm(confirmText)) return;
    setError(null);
    setNotice(null);
    try {
      await api(path, { method: "POST", json: body });
      setNotice(ok);
      await load();
      if (open) await show(open.id);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That did not work.");
    }
  }

  async function refresh() {
    if (!open) return;
    setRefreshing(true);
    setError(null);
    try {
      setOpen(await api<Detail>(`/orders/${open.id}/refresh-details`, { method: "POST", json: {} }));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not reach the store.");
    } finally {
      setRefreshing(false);
    }
  }

  async function setting(changes: Partial<Overview["settings"]>) {
    try {
      await api("/orders/settings", { method: "PUT", json: changes });
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save.");
    }
  }

  const attention = (ov?.counts.needs_attention ?? 0) + (ov?.counts.partially_fulfilled ?? 0);

  return (
    <>
      <PageHeader
        title="Orders"
        description="Paid WooCommerce orders are bought once from the supplier with the cheapest in-stock offer (Kinguin or Foxreload), and the keys are delivered to the customer’s order. Keys are stored encrypted and never shown here."
      />
      {error && <div className="mb-4"><Notice tone="bad">{error}</Notice></div>}
      {notice && <div className="mb-4"><Notice tone="ok">{notice}</Notice></div>}

      <div className="mb-6 grid grid-cols-2 gap-x-6 gap-y-5 rounded-xl border border-ink-100 bg-white p-5 shadow-sm sm:grid-cols-3 lg:grid-cols-6">
        <Stat label="Fulfilled" value={ov?.counts.fulfilled ?? 0} />
        <Stat label="In progress" value={(ov?.counts.received ?? 0) + (ov?.counts.processing ?? 0) + (ov?.counts.awaiting_keys ?? 0)} />
        <Stat label="Needs attention" value={attention} tone={attention ? "bad" : undefined} />
        <Stat label="Refunded" value={ov?.counts.refunded ?? 0} />
        <Stat label="Revenue (30 days)" value={ov ? money(ov.revenue_30d) : "—"} hint="fulfilled orders" />
        <Stat label="Supplier cost (30 days)" value={ov ? money(ov.supplier_cost_30d) : "—"} />
      </div>

      {manage && ov && (
        <Card title="Fulfilment settings" className="mb-6">
          <div className="flex flex-wrap gap-6 text-sm">
            <label className="flex items-center gap-2"><input type="checkbox" checked={ov.settings.auto_fulfil} onChange={(e) => setting({ auto_fulfil: e.target.checked })} /> Buy and deliver automatically when an order is paid</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={ov.settings.allow_loss} onChange={(e) => setting({ allow_loss: e.target.checked })} /> Also buy when the supplier cost is above the sale price</label>
          </div>
        </Card>
      )}

      <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <Card
          title="Orders"
          aside={
            <div className="flex gap-2">
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Order number" aria-label="Search orders" className="h-8 w-32 rounded-md border border-ink-200 px-2 text-sm" />
              <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter" className="h-8 rounded-md border border-ink-200 bg-white px-2 text-sm">
                <option value="">All</option>
                {["needs_attention", "partially_fulfilled", "processing", "awaiting_keys", "fulfilled", "refunded", "cancelled"].map((s) => <option key={s} value={s}>{label(s)}</option>)}
              </select>
            </div>
          }
        >
          {!rows ? <div className="h-32 animate-pulse rounded-lg bg-ink-50" /> : rows.length === 0 ? (
            <Empty title="No orders yet">Orders arrive when a customer pays for an OMGGamer product on a connected store.</Empty>
          ) : (
            <ul className="divide-y divide-ink-100">
              {rows.map((o) => (
                <li key={o.id}>
                  <button onClick={() => show(o.id)} className={cx("flex w-full items-center gap-3 py-2.5 text-left text-sm hover:bg-ink-50", open?.id === o.id && "bg-brand-50/50")}>
                    <span className="w-20 font-mono font-semibold">#{o.order_number ?? o.external_order_id}</span>
                    <Pill tone={TONE[o.status] ?? "muted"}>{label(o.status)}</Pill>
                    <span className="flex-1 truncate text-xs text-rose-700">{o.status !== "fulfilled" ? o.last_error : ""}</span>
                    <span className="font-mono">{money(o.total, o.currency)}</span>
                    <span className="w-28 text-right text-xs text-ink-500">{fmtDate(o.created_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {open ? (
          <OrderDetail open={open} manage={manage} tone={TONE} label={label} act={act} refresh={refresh} refreshing={refreshing} />
        ) : (
          <Card><Empty title="Select an order">Its profit, customer, purchase details and log appear here.</Empty></Card>
        )}
      </div>
    </>
  );
}
