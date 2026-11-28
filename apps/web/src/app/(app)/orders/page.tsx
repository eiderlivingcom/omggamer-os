"use client";

import { Fragment, useCallback, useEffect, useState } from "react";
import { Card, Empty, Notice, PageHeader, Pill, Stat, cx, fmtDate } from "@/components/ui";
import { money } from "@/components/status";
import { api, ApiError } from "@/lib/api";
import { useSession } from "@/lib/session";
import { OrderActions, OrderItems, PreorderPanel, TONE, countryName, flag, label, type Detail } from "./OrderDetail";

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
  title: string | null;
  more_items: number;
  quantity: number;
  sku: string | null;
  platform: string | null;
  country: string | null;
  supplier: string | null;
};
type Overview = { counts: Record<string, number>; revenue_30d: string; supplier_cost_30d: string; settings: { auto_fulfil: boolean; allow_loss: boolean } };


export default function OrdersPage() {
  const { can } = useSession();
  const manage = can("orders:manage");
  const [ov, setOv] = useState<Overview | null>(null);
  const [rows, setRows] = useState<OrderRow[] | null>(null);
  const [filter, setFilter] = useState("");
  const [q, setQ] = useState("");
  const [expanded, setExpanded] = useState<Record<string, Detail | "loading">>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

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

  async function loadDetail(id: string) {
    try {
      const d = await api<Detail>(`/orders/${id}`);
      setExpanded((x) => (id in x ? { ...x, [id]: d } : x));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not open the order.");
      setExpanded((x) => { const rest = { ...x }; delete rest[id]; return rest; });
    }
  }

  function toggle(id: string) {
    if (expanded[id]) {
      setExpanded((x) => { const rest = { ...x }; delete rest[id]; return rest; });
      return;
    }
    setExpanded((x) => ({ ...x, [id]: "loading" }));
    void loadDetail(id);
  }

  const openTab = (id: string) => window.open(`/orders/${id}`, "_blank", "noopener");

  async function act(id: string, path: string, ok: string, confirmText?: string) {
    if (confirmText && !window.confirm(confirmText)) return;
    setError(null);
    setNotice(null);
    try {
      await api(path, { method: "POST", json: {} });
      setNotice(ok);
      await load();
      if (expanded[id]) await loadDetail(id);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That did not work.");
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

      <Card
        title="Orders"
        aside={
          <div className="flex gap-2">
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Order number" aria-label="Search orders" className="h-8 w-36 rounded-md border border-ink-200 px-2 text-sm" />
            <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter by status" className="h-8 rounded-md border border-ink-200 bg-white px-2 text-sm">
              <option value="">All</option>
              {["needs_attention", "partially_fulfilled", "preorder", "processing", "awaiting_keys", "fulfilled", "refunded", "cancelled"].map((s) => <option key={s} value={s}>{label(s)}</option>)}
            </select>
          </div>
        }
      >
        {!rows ? <div className="h-32 animate-pulse rounded-lg bg-ink-50" /> : rows.length === 0 ? (
          <Empty title="No orders yet">Orders arrive when a customer pays for an OMGGamer product on a connected store.</Empty>
        ) : (
          <div className="-mx-5 -my-5 overflow-x-auto">
            <table className="w-full min-w-[960px] text-sm">
              <thead>
                <tr className="border-b border-ink-100 bg-ink-50/60 text-left text-xs font-medium text-ink-500">
                  <th className="w-10 py-2.5 pl-5"><span className="sr-only">Expand</span></th>
                  <th className="py-2.5 pr-4">Date</th>
                  <th className="py-2.5 pr-4">Order</th>
                  <th className="py-2.5 pr-4">Status</th>
                  <th className="py-2.5 pr-4">Title</th>
                  <th className="py-2.5 pr-4">SKU</th>
                  <th className="py-2.5 pr-4 text-right">Price</th>
                  <th className="py-2.5 pr-4">Platform</th>
                  <th className="py-2.5 pr-4">Supplier</th>
                  <th className="py-2.5 pr-5 text-center">Country</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((o) => {
                  const ex = expanded[o.id];
                  return (
                    <Fragment key={o.id}>
                      <tr onClick={() => openTab(o.id)} className={cx("cursor-pointer border-b border-ink-100 align-top hover:bg-ink-50", ex && "bg-brand-50/40")}>
                        <td className="py-3 pl-5">
                          <button
                            type="button"
                            onClick={(e) => { e.stopPropagation(); toggle(o.id); }}
                            aria-expanded={!!ex}
                            aria-label={ex ? "Collapse order" : "Expand order"}
                            className="-m-2 grid h-8 w-8 place-items-center rounded-md text-ink-500 hover:bg-ink-100 hover:text-ink-900"
                          >
                            <svg viewBox="0 0 20 20" className={cx("h-4 w-4 transition-transform", ex && "rotate-90")} fill="none" stroke="currentColor" strokeWidth="2" aria-hidden><path d="M7 4l6 6-6 6" /></svg>
                          </button>
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4 text-xs text-ink-500">{fmtDate(o.created_at)}</td>
                        <td className="py-3 pr-4"><a href={`/orders/${o.id}`} target="_blank" rel="noopener" onClick={(e) => e.stopPropagation()} className="font-mono font-semibold text-ink-900 hover:text-brand-700">#{o.order_number ?? o.external_order_id}</a></td>
                        <td className="py-3 pr-4"><Pill tone={TONE[o.status] ?? "muted"}>{label(o.status)}</Pill></td>
                        <td className="max-w-[22rem] py-3 pr-4">
                          <div className="truncate text-ink-900" title={o.title ?? undefined}>{o.title ?? "—"}{o.quantity > 1 && !o.more_items && <span className="text-ink-500"> x {o.quantity}</span>}</div>
                          {o.more_items > 0 && <div className="text-xs text-ink-500">and {o.more_items} more {o.more_items === 1 ? "item" : "items"}</div>}
                          {o.last_error && !["fulfilled", "refunded", "cancelled"].includes(o.status) && <div className="truncate text-xs text-rose-700" title={o.last_error}>{o.last_error}</div>}
                        </td>
                        <td className="py-3 pr-4 font-mono text-xs text-ink-700">{o.sku ?? "—"}</td>
                        <td className="whitespace-nowrap py-3 pr-4 text-right font-mono">{money(o.total, o.currency)}</td>
                        <td className="py-3 pr-4 text-ink-700">{o.platform ?? "—"}</td>
                        <td className="py-3 pr-4 text-ink-700">{o.supplier ?? "—"}</td>
                        <td className="py-3 pr-5 text-center">
                          {o.country ? <span title={countryName(o.country)} aria-label={countryName(o.country)} className="cursor-default text-lg leading-none">{flag(o.country) || o.country}</span> : <span className="text-ink-300">—</span>}
                        </td>
                      </tr>
                      {ex && (
                        <tr className="border-b border-ink-100 bg-ink-50/40">
                          <td colSpan={10} className="px-5 py-4">
                            {ex === "loading" ? <div className="h-24 animate-pulse rounded-lg bg-ink-100/60" /> : (
                              <div className="space-y-4">
                                {ex.status === "preorder" ? (
                                  <PreorderPanel open={ex} manage={manage} act={(path, ok, c) => act(o.id, path, ok, c)} />
                                ) : manage && <OrderActions open={ex} act={(path, ok, c) => act(o.id, path, ok, c)} />}
                                <div className="rounded-lg border border-ink-100 bg-white p-4"><OrderItems open={ex} tone={TONE} label={label} /></div>
                              </div>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
