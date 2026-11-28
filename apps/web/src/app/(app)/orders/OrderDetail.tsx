"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { Button, Card, Notice, Pill, cx, fmtDate } from "@/components/ui";
import { money } from "@/components/status";

type Str = string | null | undefined;

export type OrderDetails = {
  unavailable?: boolean;
  checked_at?: string;
  customer?: { id?: number; name?: Str; email?: Str; phone?: Str; company?: Str; registered?: Str; orders?: number | null };
  billing?: { address_1?: Str; address_2?: Str; city?: Str; state?: Str; postcode?: Str; country?: Str };
  client?: { ip?: Str; user_agent?: Str; device?: Str; created_via?: Str; geo_country?: Str };
  payment?: { method?: Str; method_title?: Str; transaction_id?: Str; paid_at?: Str; fee?: Str; net?: Str; fee_currency?: Str };
  totals?: {
    subtotal?: Str; discount?: Str; tax?: Str;
    fees?: { name?: Str; total?: Str }[];
    coupons?: { code?: Str; discount?: Str }[];
    other_items?: { name?: Str; quantity?: number; total?: Str }[];
  };
  attribution?: { source_type?: Str; utm_source?: Str; utm_medium?: Str; utm_campaign?: Str; referrer?: Str; entry_page?: Str; pages_viewed?: Str; visits?: Str };
  created_at?: Str;
  customer_note?: Str;
  admin_url?: Str;
};

export type DetailItem = {
  id: string; external_item_id: string; name: string | null; product_id: string | null; quantity: number;
  unit_price: string; supplier_cost: string | null; supplier_currency: string | null; status: string; keys: number;
  last_error: string | null; supplier: string | null; seller: string | null; offer_ref: string | null;
  cost: string | null; cost_basis: "paid" | "planned" | "unknown"; revenue: string; payment_fee: string;
  profit: string | null; margin: string | null;
};

export type OrderMoney = {
  sold: string; omg_items: string; supplier_cost: string | null; cost_basis: "paid" | "planned";
  payment_fee: string | null; profit: string | null; margin: string | null; deposit?: string | null;
};

export type PreorderRow = {
  id: string; order_id: string; order_item_id: string; status: string; quantity: number; currency: string;
  full_price: string; deposit: string; total: string; paid: string; balance: string;
  balance_order_id: string | null; balance_external_id: string | null; pay_url: string | null; gift_code: string | null;
  stock_seen_at: string | null; notified_at: string | null; due_at: string | null; resolved_at: string | null;
  note: string | null; created_at: string;
};

export type Detail = {
  id: string; external_order_id: string; order_number: string | null; status: string; store_status: string | null;
  currency: string; total: string; attempts: number; last_error: string | null; created_at: string; fulfilled_at: string | null;
  items: DetailItem[];
  money: OrderMoney;
  details: OrderDetails;
  preorders?: PreorderRow[];
  paid_by_preorder?: PreorderRow[];
  supplier_orders: { id: string; reference: string; external_order_id: string | null; supplier?: string | null; status: string; total_price: string | null; payment_price: string | null; keys_returned_at: string | null; last_error: string | null; created_at: string }[];
  events: { event: string; message: string; created_at: string }[];
};

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

export const TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  received: "info", processing: "info", awaiting_keys: "info", fulfilled: "ok", partially_fulfilled: "warn",
  needs_attention: "bad", cancelled: "muted", refunded: "muted", delivered: "ok", purchased: "info", pending: "muted",
  purchasing: "info", failed: "bad", completed: "ok", unknown: "warn", canceled: "muted", preorder: "info",
  waiting: "muted", stock_available: "ok", notified: "info", balance_paid: "ok", wallet: "muted", gift_card: "muted",
  closed: "muted",
};
const LABELS: Record<string, string> = {
  preorder: "pre-order", waiting: "waiting for stock", stock_available: "back in stock", notified: "customer notified",
  balance_paid: "balance paid", wallet: "deposit to balance", gift_card: "gift code sent",
};
export const label = (s: string) => LABELS[s] ?? s.replace(/_/g, " ");

/** Browser and operating system from a user agent, good enough for staff to read at a glance. */
export function readAgent(ua: Str): { browser: string; os: string } | null {
  if (!ua) return null;
  const pick = (rules: [RegExp, string][]) => {
    for (const [re, name] of rules) {
      const m = ua.match(re);
      if (m) return m[1] ? `${name} ${m[1].split(/[._]/)[0]}` : name;
    }
    return "Unknown";
  };
  const browser = pick([
    [/Edg(?:e|A|iOS)?\/([\d.]+)/, "Edge"],
    [/OPR\/([\d.]+)/, "Opera"],
    [/SamsungBrowser\/([\d.]+)/, "Samsung Internet"],
    [/Firefox\/([\d.]+)/, "Firefox"],
    [/FxiOS\/([\d.]+)/, "Firefox"],
    [/CriOS\/([\d.]+)/, "Chrome"],
    [/Chrome\/([\d.]+)/, "Chrome"],
    [/Version\/([\d.]+).*Safari/, "Safari"],
  ]);
  const os = pick([
    [/Windows NT 10/, "Windows 10/11"],
    [/Windows NT ([\d.]+)/, "Windows"],
    [/iPhone OS ([\d_]+)/, "iOS"],
    [/iPad.*OS ([\d_]+)/, "iPadOS"],
    [/Android ([\d.]+)/, "Android"],
    [/Mac OS X ([\d_]+)/, "macOS"],
    [/CrOS/, "ChromeOS"],
    [/Linux/, "Linux"],
  ]);
  return { browser, os };
}

export const flag = (cc: Str) =>
  cc && /^[A-Z]{2}$/i.test(cc) ? String.fromCodePoint(...[...cc.toUpperCase()].map((c) => 0x1f1a5 + c.charCodeAt(0))) : "";

function Rows({ rows }: { rows: [string, ReactNode][] }) {
  const shown = rows.filter(([, v]) => v !== null && v !== undefined && v !== "" && v !== false);
  if (!shown.length) return <p className="text-sm text-ink-500">Nothing recorded.</p>;
  return (
    <dl className="grid grid-cols-[minmax(0,7.5rem)_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
      {shown.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-ink-500">{k}</dt>
          <dd className="min-w-0 break-words text-ink-900">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Figure({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: ReactNode; tone?: "ok" | "bad" }) {
  return (
    <div className="min-w-0">
      <div className="text-xs font-medium text-ink-500">{label}</div>
      <div className={cx("mt-1 font-mono text-xl font-semibold tabular-nums", tone === "bad" ? "text-rose-600" : tone === "ok" ? "text-emerald-700" : "text-ink-900")}>{value}</div>
      {hint && <div className="mt-0.5 text-xs text-ink-500">{hint}</div>}
    </div>
  );
}

/** Deposit, balance, today's supplier cost and the staff actions of a pre-order (deposit) order. */
export function PreorderPanel({
  open, manage, act,
}: {
  open: Pick<Detail, "items" | "currency" | "preorders">;
  manage: boolean;
  act: (path: string, ok: string, confirmText?: string) => void;
}) {
  const rows = open.preorders ?? [];
  if (!rows.length) return <Notice tone="info">This pre-order has no deposit lines recorded.</Notice>;
  return (
    <div className="space-y-3">
      {rows.map((p) => {
        const item = open.items.find((i) => i.id === p.order_item_id);
        const cost = item?.cost != null ? Number(item.cost) : null;
        const profit = cost != null ? Number(p.total) - cost : null;
        const live = ["waiting", "stock_available", "notified"].includes(p.status);
        return (
          <div key={p.id} className="rounded-lg border border-brand-200 bg-brand-50/40 p-4">
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold text-ink-900">Pre-order{rows.length > 1 && item?.name ? `: ${item.name}` : ""}</span>
              <Pill tone={TONE[p.status] ?? "muted"}>{label(p.status)}</Pill>
              {p.due_at && p.status === "notified" && <span className="text-xs text-ink-500">Pay by {fmtDate(p.due_at)}, then the deposit moves to their balance</span>}
            </div>
            <div className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3 xl:grid-cols-5">
              <Figure label="Locked price" value={money(p.total, p.currency)} hint={p.quantity > 1 ? `${p.quantity} x ${money(p.full_price, p.currency)}` : undefined} />
              <Figure label="Deposit paid" value={money(p.paid, p.currency)} hint="10%" />
              <Figure label="Balance due" value={money(p.balance, p.currency)} />
              <Figure
                label="Supplier cost now"
                value={cost != null ? money(String(cost), p.currency) : "—"}
                hint={item?.supplier ? `${item.supplier}${item.seller ? ` (${item.seller})` : ""}` : "no supplier stock"}
              />
              <Figure label={profit != null && profit < 0 ? "Loss if bought now" : "Profit if bought now"} value={profit != null ? money(profit.toFixed(2), p.currency) : "—"} tone={profit != null ? (profit < 0 ? "bad" : "ok") : undefined} />
            </div>
            {p.balance_order_id && (
              <p className="mt-3 text-sm"><Link className="font-medium text-brand-700 hover:underline" href={`/orders/${p.balance_order_id}`}>Open the balance order</Link></p>
            )}
            {p.status === "notified" && p.pay_url && <p className="mt-2 break-all text-xs text-ink-500">Customer pay link: {p.pay_url}</p>}
            {p.gift_code && <p className="mt-2 text-sm text-ink-700">Gift code ending {p.gift_code} sent to the customer.</p>}
            {p.note && <p className="mt-2 text-xs text-ink-500">{p.note}</p>}
            {manage && live && (
              <div className="mt-4 flex flex-wrap gap-2">
                <Button
                  onClick={() =>
                    act(
                      `/preorders/${p.id}/notify`,
                      "Balance payment created and the customer told.",
                      `${p.status === "notified" ? "Send the pay link again" : "Tell the customer it is available"} and ask for ${money(p.balance, p.currency)}?${profit != null && profit < 0 ? " Buying it now makes a loss." : ""}`,
                    )
                  }
                >
                  {p.status === "notified" ? "Notify again" : "Notify customer"}
                </Button>
                <Button variant="ghost" onClick={() => act(`/preorders/${p.id}/wallet`, "Deposit moved to the customer's OMG balance.", `Move the ${money(p.paid, p.currency)} deposit to the customer's OMG balance? This closes the pre-order.`)}>
                  Move deposit to balance
                </Button>
                <Button variant="ghost" onClick={() => act(`/preorders/${p.id}/gift-card`, "Gift code created and emailed.", `Turn the ${money(p.paid, p.currency)} deposit into a gift code for the customer? This closes the pre-order.`)}>
                  Send gift code
                </Button>
                <Button variant="ghost" onClick={() => act(`/preorders/${p.id}/close`, "Pre-order closed.", "Close this pre-order without moving any money (for example after refunding it in WooCommerce)?")}>
                  Close
                </Button>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

const profitTone = (p: Str): "ok" | "bad" | undefined => (p == null ? undefined : Number(p) < 0 ? "bad" : "ok");

export const countryName = (cc: Str) => {
  if (!cc) return "";
  try {
    return new Intl.DisplayNames(undefined, { type: "region" }).of(cc.toUpperCase()) ?? cc;
  } catch {
    return cc;
  }
};

export function OrderActions({ open, act }: { open: Pick<Detail, "id" | "status">; act: (path: string, ok: string, confirmText?: string) => void }) {
  const done = ["fulfilled", "cancelled", "refunded"].includes(open.status);
  return (
          <div className="flex flex-wrap gap-2">
            {!done && <Button onClick={() => act(`/orders/${open.id}/retry`, "Retry queued.")}>Retry</Button>}
            <Button variant="ghost" onClick={() => act(`/orders/${open.id}/resend-keys`, "Keys will be sent to the store again.")}>Resend keys to store</Button>
            {!["fulfilled", "refunded"].includes(open.status) && <Button variant="ghost" onClick={() => act(`/orders/${open.id}/resolve`, "Marked as handled.", "Mark this order as handled by hand?")}>Mark handled</Button>}
            {!["cancelled", "refunded"].includes(open.status) && <Button variant="ghost" onClick={() => act(`/orders/${open.id}/cancel`, "Order cancelled.", "Cancel this order? Only possible before anything was bought.")}>Cancel</Button>}
            {open.status !== "refunded" && <Button variant="danger" onClick={() => act(`/orders/${open.id}/refund`, "Refund recorded. Refund the payment in WooCommerce.", "Mark this order refunded? Unused Kinguin keys are returned to Kinguin (within 24 hours, unclaimed keys only, once per order); Foxreload keys cannot be returned through the API.")}>Refund</Button>}
          </div>
  );
}

export function OrderItems({ open, tone, label }: { open: Pick<Detail, "items" | "currency">; tone: Record<string, Tone>; label: (s: string) => string }) {
  const cur = open.currency;
  return (
        <ul className="divide-y divide-ink-100">
          {open.items.map((i) => (
            <li key={i.id} className="py-3 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium text-ink-900">
                    {i.product_id ? <Link className="hover:text-brand-700" href={`/catalogue/${i.product_id}`}>{i.name}</Link> : i.name}
                    {i.quantity > 1 && <span className="ml-1 text-ink-500">x {i.quantity}</span>}
                  </div>
                  <div className="mt-0.5 text-xs text-ink-500">
                    {i.supplier ? (
                      <>
                        {i.cost_basis === "paid" ? "Bought from" : "Will buy from"} <span className="font-medium text-ink-700">{i.supplier}</span>
                        {i.seller && <>, seller {i.seller}</>}
                        {i.offer_ref && <span className="font-mono"> ({i.offer_ref})</span>}
                      </>
                    ) : "No supplier offer in stock"}
                  </div>
                </div>
                <Pill tone={tone[i.status] ?? "muted"}>{label(i.status)}</Pill>
                <span className="font-mono text-xs text-ink-500" title="Keys delivered">{i.keys}/{i.quantity} keys</span>
              </div>
              <div className="mt-2 grid grid-cols-4 gap-3 text-xs">
                <div><div className="text-ink-500">Sold</div><div className="font-mono text-sm text-ink-900">{money(i.revenue, cur)}</div></div>
                <div>
                  <div className="text-ink-500">Cost{i.cost_basis === "planned" ? " (estimate)" : ""}</div>
                  <div className="font-mono text-sm text-ink-900">{money(i.cost, cur)}</div>
                  {i.supplier_cost && i.supplier_currency && i.supplier_currency !== cur && <div className="font-mono text-ink-500">{money(i.supplier_cost, i.supplier_currency)} each</div>}
                </div>
                <div><div className="text-ink-500">Fee share</div><div className="font-mono text-sm text-ink-900">{money(i.payment_fee, cur)}</div></div>
                <div>
                  <div className="text-ink-500">Profit</div>
                  <div className={cx("font-mono text-sm font-semibold", profitTone(i.profit) === "bad" ? "text-rose-600" : profitTone(i.profit) === "ok" ? "text-emerald-700" : "text-ink-900")}>
                    {money(i.profit, cur)}{i.margin != null && <span className="ml-1 font-normal text-ink-500">{i.margin}%</span>}
                  </div>
                </div>
              </div>
              {i.last_error && <div className="mt-2 text-xs text-rose-700">{i.last_error}</div>}
            </li>
          ))}
        </ul>
  );
}

export function OrderDetail({
  open, manage, tone, label, act, refresh, refreshing,
}: {
  open: Detail;
  manage: boolean;
  tone: Record<string, Tone>;
  label: (s: string) => string;
  act: (path: string, ok: string, confirmText?: string) => void;
  refresh: () => void;
  refreshing: boolean;
}) {
  const d = open.details ?? {};
  const m = open.money;
  const cur = open.currency;
  const agent = readAgent(d.client?.user_agent);
  const country = d.billing?.country || d.client?.geo_country;
  const place = [d.billing?.city, d.billing?.state, d.billing?.postcode].filter(Boolean).join(", ");
  const planned = m.cost_basis !== "paid";
  const fee = d.payment?.fee ? money(d.payment.fee, d.payment.fee_currency || cur) : null;
  const t = d.totals ?? {};
  const a = d.attribution ?? {};
  const sellers = [...new Set(open.items.map((i) => i.supplier && `${i.supplier}${i.seller ? ` (${i.seller})` : ""}`).filter(Boolean))];

  return (
    <div className="space-y-6">
      <Card
        title={`Order #${open.order_number ?? open.external_order_id}`}
        aside={
          <div className="flex items-center gap-2">
            {d.admin_url && <a href={d.admin_url} target="_blank" rel="noreferrer" className="text-xs font-medium text-brand-700 hover:underline">Open in WooCommerce</a>}
            <Pill tone={tone[open.status] ?? "muted"}>{label(open.status)}</Pill>
          </div>
        }
      >
        <div className="mb-4 flex flex-wrap gap-x-6 gap-y-1 text-sm text-ink-500">
          <span>Placed {fmtDate(d.created_at || open.created_at)}</span>
          {open.fulfilled_at && <span>Delivered {fmtDate(open.fulfilled_at)}</span>}
          {open.store_status && <span>Store status: {label(open.store_status)}</span>}
          {open.attempts > 0 && <span>{open.attempts} {open.attempts === 1 ? "attempt" : "attempts"}</span>}
        </div>
        {open.last_error && open.status !== "fulfilled" && <div className="mb-4"><Notice tone="bad">{open.last_error}</Notice></div>}

        {open.paid_by_preorder?.map((p) => (
          <div key={p.id} className="mb-4">
            <Notice tone="info">
              Pays the balance of a pre-order: the {money(p.paid, p.currency)} deposit paid earlier is included in Customer paid.{" "}
              <Link className="font-medium underline" href={`/orders/${p.order_id}`}>Open the pre-order</Link>
            </Notice>
          </div>
        ))}
        {open.status === "preorder" ? (
          <PreorderPanel open={open} manage={manage} act={act} />
        ) : (
        <div className="grid grid-cols-2 gap-x-6 gap-y-4 rounded-lg bg-ink-50 p-4 sm:grid-cols-3 xl:grid-cols-6">
          <div className="min-w-0">
            <div className="text-xs font-medium text-ink-500">Supplier</div>
            <div className="mt-1 text-base font-semibold text-ink-900">{sellers.length ? sellers.join(", ") : "None in stock"}</div>
            <div className="mt-0.5 text-xs text-ink-500">{planned ? "planned" : "bought"}</div>
          </div>
          <Figure label="Customer paid" value={money(m.sold, cur)} hint={m.omg_items !== m.sold ? `${money(m.omg_items, cur)} for keys` : undefined} />
          <Figure label={planned ? "Supplier cost (estimate)" : "Supplier cost"} value={money(m.supplier_cost, cur)} hint={planned ? "not bought yet" : "paid"} />
          <Figure label="Payment fee" value={m.payment_fee ? money(m.payment_fee, cur) : "—"} hint={m.payment_fee ? undefined : "not reported"} />
          <Figure label={m.profit != null && Number(m.profit) < 0 ? "Loss" : "Profit"} value={money(m.profit, cur)} tone={profitTone(m.profit)} />
          <Figure label="Margin" value={m.margin != null ? `${m.margin}%` : "—"} tone={profitTone(m.margin)} />
        </div>
        )}

        {manage && open.status !== "preorder" && <div className="mt-4"><OrderActions open={open} act={act} /></div>}
      </Card>

      <Card title="Items">
        <OrderItems open={open} tone={tone} label={label} />
      </Card>

      {d.unavailable && !d.customer && (
        <Notice tone="info">Customer and purchase details could not be loaded from the store. Update the connector on omggamer.com, then refresh.</Notice>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Customer" aside={<Button variant="ghost" className="h-7 px-2 text-xs" onClick={refresh} disabled={refreshing}>{refreshing ? "Refreshing" : "Refresh from store"}</Button>}>
          <Rows
            rows={[
              ["Name", d.customer?.name],
              ["Email", d.customer?.email && <a className="text-brand-700 hover:underline" href={`mailto:${d.customer.email}`}>{d.customer.email}</a>],
              ["Phone", d.customer?.phone],
              ["Company", d.customer?.company],
              ["Account", d.customer ? (d.customer.id ? `Registered${d.customer.registered ? ` ${fmtDate(d.customer.registered)}` : ""}` : "Guest checkout") : null],
              ["Orders", d.customer?.orders != null ? `${d.customer.orders} ${d.customer.orders === 1 ? "order (first)" : "orders"}` : null],
              ["Address", [d.billing?.address_1, d.billing?.address_2].filter(Boolean).join(", ")],
              ["Location", (place || country) && <span>{flag(country)} {[place, country].filter(Boolean).join(" ")}</span>],
              ["Note", d.customer_note],
            ]}
          />
        </Card>

        <Card title="Purchase">
          <Rows
            rows={[
              ["IP address", d.client?.ip && <span className="font-mono">{d.client.ip}</span>],
              ["IP country", d.client?.geo_country && d.client.geo_country !== d.billing?.country ? (
                <span>{flag(d.client.geo_country)} {d.client.geo_country} <Pill tone="warn">differs from billing</Pill></span>
              ) : d.client?.geo_country],
              ["Device", d.client?.device],
              ["Browser", agent && `${agent.browser} on ${agent.os}`],
              ["Placed via", d.client?.created_via],
              ["Payment", d.payment?.method_title || d.payment?.method],
              ["Transaction", d.payment?.transaction_id && <span className="font-mono text-xs">{d.payment.transaction_id}</span>],
              ["Paid", d.payment?.paid_at && fmtDate(d.payment.paid_at)],
              ["Processor fee", fee],
              ["Came from", [a.source_type, a.utm_source].filter(Boolean).join(": ") || null],
              ["Campaign", [a.utm_medium, a.utm_campaign].filter(Boolean).join(" / ") || null],
              ["Referrer", a.referrer],
              ["Landing page", a.entry_page],
              ["Session", a.pages_viewed ? `${a.pages_viewed} pages viewed${a.visits ? `, visit ${a.visits}` : ""}` : null],
              ["User agent", d.client?.user_agent && <span className="text-xs text-ink-500">{d.client.user_agent}</span>],
            ]}
          />
        </Card>
      </div>

      {(t.coupons?.length || t.fees?.length || t.other_items?.length || (t.discount && Number(t.discount) > 0) || (t.tax && Number(t.tax) > 0)) ? (
        <Card title="Order totals">
          <Rows
            rows={[
              ["Subtotal", t.subtotal && money(t.subtotal, cur)],
              ["Discount", t.discount && Number(t.discount) > 0 ? `-${money(t.discount, cur)}` : null],
              ["Coupons", t.coupons?.length ? t.coupons.map((c) => `${c.code}${c.discount ? ` (-${money(c.discount, cur)})` : ""}`).join(", ") : null],
              ...(t.fees ?? []).map((f, n): [string, ReactNode] => [n === 0 ? "Fees" : "", `${f.name}: ${money(f.total, cur)}`]),
              ...(t.other_items ?? []).map((x, n): [string, ReactNode] => [n === 0 ? "Other items" : "", `${x.name}${x.quantity && x.quantity > 1 ? ` x ${x.quantity}` : ""}: ${money(x.total, cur)}`]),
              ["Tax", t.tax && Number(t.tax) > 0 ? money(t.tax, cur) : null],
              ["Total", money(open.total, cur)],
            ]}
          />
        </Card>
      ) : null}

      <Card title="Supplier purchases">
        {open.supplier_orders.length === 0 ? <p className="text-sm text-ink-500">Nothing bought yet.</p> : (
          <ul className="divide-y divide-ink-100 text-sm">
            {open.supplier_orders.map((s) => (
              <li key={s.id} className="py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{s.supplier ?? "Supplier"}</span>
                  <Pill tone={tone[s.status] ?? "muted"}>{label(s.status)}</Pill>
                  {s.external_order_id && <span className="font-mono text-xs text-ink-500">{s.external_order_id}</span>}
                  <span className="ml-auto font-mono text-xs">{s.payment_price ? `${s.payment_price} paid` : s.total_price ? `${s.total_price} quoted` : ""}</span>
                </div>
                <div className="mt-0.5 text-xs text-ink-500">Ref <span className="font-mono">{s.reference}</span>, {fmtDate(s.created_at)}</div>
                {s.last_error && <div className="text-xs text-rose-700">{s.last_error}</div>}
                {s.keys_returned_at && <div className="text-xs text-ink-500">Keys returned {fmtDate(s.keys_returned_at)}</div>}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title={`Order log (${open.events.length})`}>
        <ul className="max-h-80 divide-y divide-ink-100 overflow-y-auto text-sm">
          {open.events.map((e, i) => (
            <li key={i} className="flex gap-3 py-1.5"><span className="w-32 shrink-0 text-xs text-ink-500">{fmtDate(e.created_at)}</span><span>{e.message}</span></li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
