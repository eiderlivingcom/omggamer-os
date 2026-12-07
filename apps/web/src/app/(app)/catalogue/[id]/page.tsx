"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { AiStatus, ProductStatus, money } from "@/components/status";
import { Button, Card, Empty, Field, Notice, Pill, cx, fmtDate } from "@/components/ui";
import {
  api,
  ApiError,
  type Activity,
  type BulkResult,
  type CategoryNode,
  type Content,
  type ContentSections,
  type ProductDetail,
  type PublishingHistory,
  type SupplierProductDetail,
} from "@/lib/api";
import { ContentEditor } from "@/components/content-editor";
import { ListingsPanel, useListings } from "@/components/listing-content";
import { Markdown } from "@/components/markdown";
import { useSession } from "@/lib/session";

const TABS = [
  ["overview", "Overview"],
  ["original", "Original supplier data"],
  ["variants", "Variants"],
  ["offers", "Supplier offers"],
  ["ai", "AI content"],
  ["categories", "Categories & attributes"],
  ["media", "Images & media"],
  ["seo", "SEO"],
  ["publishing", "Publishing history"],
  ["activity", "Activity log"],
] as const;
type Tab = (typeof TABS)[number][0];

function Row({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="grid grid-cols-[160px_minmax(0,1fr)] gap-3 py-2 text-sm">
      <dt className="text-ink-500">{k}</dt>
      <dd className="min-w-0 break-words text-ink-900">{v ?? <span className="text-ink-300">—</span>}</dd>
    </div>
  );
}

/** Supplier descriptions arrive as HTML. Show them as plain text so supplier markup never runs here. */
/** The store page sections of the current AI version, as they will appear on omggamer.com. */
function SectionsCard({ s }: { s: ContentSections }) {
  const list = (items: string[] | undefined, ordered = false) => {
    const rows = (items ?? []).filter((i) => i.trim());
    if (!rows.length) return <span className="text-ink-400">—</span>;
    const groups: { head: string | null; items: string[] }[] = [];
    for (const i of rows) {
      if (i.startsWith("## ")) groups.push({ head: i.slice(3), items: [] });
      else {
        let last = groups[groups.length - 1];
        if (!last) {
          last = { head: null, items: [] };
          groups.push(last);
        }
        last.items.push(i);
      }
    }
    const L = ordered ? "ol" : "ul";
    return (
      <div className="space-y-2">
        {groups.map((g, n) => (
          <div key={n}>
            {g.head && <div className="font-semibold text-ink-900">{g.head}</div>}
            <L className={cx("space-y-0.5 pl-5", ordered ? "list-decimal" : "list-disc")}>{g.items.map((i, k) => <li key={k}>{i}</li>)}</L>
          </div>
        ))}
      </div>
    );
  };
  const text = (v: string | undefined) => (v && v.trim() ? v : <span className="text-ink-400">—</span>);
  return (
    <Card title="Store page sections">
      <dl className="divide-y divide-ink-100 text-sm">
        <Row k="Edition includes" v={list(s.edition_includes)} />
        <Row k="Activation steps" v={list(s.activation_steps, true)} />
        <Row k="System requirements" v={list(s.system_requirements)} />
        <Row k="Region warning" v={text(s.region_warning)} />
        <Row k="Delivery note" v={text(s.delivery_note)} />
        <Row k="Product pills" v={s.product_pills?.length ? <div className="flex flex-wrap gap-1">{s.product_pills.map((p) => <Pill key={p}>{p}</Pill>)}</div> : text("")} />
        <Row k="Metacritic score" v={text(s.metacritic_score)} />
        <Row
          k="FAQ"
          v={
            s.faq?.length ? (
              <div className="space-y-2">
                {s.faq.map((f, n) => (
                  <div key={n}>
                    <div className="font-semibold text-ink-900">{f.q}</div>
                    <div className="text-ink-700">{f.a}</div>
                  </div>
                ))}
              </div>
            ) : (
              text("")
            )
          }
        />
      </dl>
    </Card>
  );
}

/** The store permalink new listings get: the focus keyword as a slug (see store_slug in the API). */
function seoSlug(keyword: string | null | undefined, fallback: string) {
  const s = (keyword ?? "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  return s || fallback;
}

function plain(html: string | null | undefined) {
  if (!html) return "";
  const doc = new DOMParser().parseFromString(html, "text/html");
  return (doc.body.textContent ?? "").replace(/\n{3,}/g, "\n\n").trim();
}

type Alias = { id: string; alias: string; source: string; created_at: string };

/** Other names suppliers use for this product. Imports link records with these names here. */
function AliasCard({ productId, canEdit }: { productId: string; canEdit: boolean }) {
  const [rows, setRows] = useState<Alias[] | null>(null);
  const [name, setName] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const load = useCallback(() => api<Alias[]>(`/catalogue/products/${productId}/aliases`).then(setRows).catch(() => setRows([])), [productId]);
  useEffect(() => {
    void load();
  }, [load]);
  async function add(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    try {
      await api(`/catalogue/products/${productId}/aliases`, { method: "POST", json: { alias: name } });
      setName("");
      await load();
    } catch (err) {
      setMsg(err instanceof ApiError ? err.message : "Could not save the alias.");
    }
  }
  async function remove(id: string) {
    await api(`/catalogue/products/${productId}/aliases/${id}`, { method: "DELETE" }).catch(() => undefined);
    await load();
  }
  return (
    <Card title="Other names (aliases)">
      <p className="mb-3 text-xs text-ink-500">Supplier records with these names are added to this product on import, e.g. “GTA 6 New” and “GTA 6 2026”.</p>
      {rows && rows.length > 0 ? (
        <ul className="mb-3 space-y-1">
          {rows.map((a) => (
            <li key={a.id} className="flex items-center gap-2 text-sm">
              <span className="min-w-0 flex-1 truncate">{a.alias}</span>
              {a.source === "review" && <span className="text-xs text-ink-500">from Match review</span>}
              {canEdit && <button onClick={() => remove(a.id)} className="text-xs text-rose-700 hover:underline">Remove</button>}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mb-3 text-sm text-ink-300">{rows ? "No aliases yet." : "Loading…"}</p>
      )}
      {canEdit && (
        <form onSubmit={add} className="flex gap-2">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Add a name" className="h-9 min-w-0 flex-1 rounded-lg border border-ink-200 px-3 text-sm" minLength={2} maxLength={300} />
          <Button type="submit" className="h-9" disabled={name.trim().length < 2}>Add</Button>
        </form>
      )}
      {msg && <p className="mt-2 text-xs text-rose-700">{msg}</p>}
    </Card>
  );
}

type ListingInfo = {
  mode: "off" | "selected" | "all";
  selected: boolean;
  listings: { listing: string; platform: string | null; label: string }[];
  store: { listing: string; status: string; wc_id: string | null; variations: number }[];
};

function PlatformListings({ productId, canManage }: { productId: string; canManage: boolean }) {
  const [info, setInfo] = useState<ListingInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const load = useCallback(() => api<ListingInfo>(`/publishing/products/${productId}/listings`).then(setInfo).catch(() => undefined), [productId]);
  useEffect(() => {
    void load();
  }, [load]);
  async function toggle(enabled: boolean) {
    setBusy(true);
    setMsg(null);
    try {
      const r = await api<{ queued: boolean }>(`/publishing/products/${productId}/split`, { method: "PUT", json: { enabled } });
      setMsg(r.queued ? "Saved. The game is being re-published to the store now." : "Saved. It applies the next time the game is published.");
      await load();
    } catch (err) {
      setMsg(err instanceof ApiError ? err.message : "Could not save.");
    } finally {
      setBusy(false);
    }
  }
  if (!info) return null;
  const on = info.mode === "all" || (info.mode === "selected" && info.selected);
  return (
    <Card title="Separate listings">
      <p className="mb-3 text-xs text-ink-500">
        Each platform + edition + region + type gets its own store product, all linked: the region dropdown and edition cards open the matching product, and other platforms show below the offers. Each platform keeps its current URL for its main option. Content stays as it is on the store.
      </p>
      <dl className="mb-3 divide-y divide-ink-100">
        <Row k="Status" v={info.mode === "all" ? "On for every game" : info.mode === "off" ? "Off for every game" : on ? "On for this game" : "Off for this game"} />
        <Row k="Listings" v={info.listings.map((l) => (l.listing === "main" ? `${l.label} (main)` : l.label)).join(" · ")} />
        {info.store.length > 0 && (
          <Row k="On the store" v={info.store.map((m) => `${m.listing}: ${m.status} · #${m.wc_id ?? "—"} · ${m.variations} options`).join("  |  ")} />
        )}
      </dl>
      {canManage && info.mode === "selected" && (
        <Button disabled={busy} variant={on ? "ghost" : undefined} onClick={() => toggle(!on)}>
          {on ? "Turn off for this game" : "Turn on for this game"}
        </Button>
      )}
      {msg && <p className="mt-2 text-xs text-ink-500">{msg}</p>}
    </Card>
  );
}

function flatten(nodes: CategoryNode[], depth = 0): { id: string; name: string }[] {
  return nodes.flatMap((n) => [{ id: n.id, name: `${"— ".repeat(depth)}${n.name}` }, ...flatten(n.children, depth + 1)]);
}

export default function ProductPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const [p, setP] = useState<ProductDetail | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const { listings, load: reloadListings } = useListings(id, tab === "ai");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [original, setOriginal] = useState<SupplierProductDetail | null>(null);
  const [originalId, setOriginalId] = useState<string | null>(null);
  const [versions, setVersions] = useState<Content[] | null>(null);
  const [editingText, setEditingText] = useState(false);
  const [history, setHistory] = useState<PublishingHistory | null>(null);
  const [activity, setActivity] = useState<Activity[] | null>(null);
  const [cats, setCats] = useState<{ id: string; name: string }[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const d = await api<ProductDetail>(`/catalogue/products/${id}`);
      setP(d);
      setOriginalId((cur) => cur ?? d.supplier_products[0]?.id ?? null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load the product.");
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!originalId || !["original", "ai"].includes(tab)) return;
    api<SupplierProductDetail>(`/catalogue/supplier-products/${originalId}`).then(setOriginal).catch(() => setOriginal(null));
  }, [originalId, tab]);

  useEffect(() => {
    if (tab === "ai" || tab === "seo") api<Content[]>(`/catalogue/products/${id}/content`).then(setVersions).catch(() => setVersions([]));
    if (tab === "publishing") api<PublishingHistory>(`/catalogue/products/${id}/publishing`).then(setHistory).catch(() => undefined);
    if (tab === "activity") api<Activity[]>(`/catalogue/products/${id}/activity`).then(setActivity).catch(() => setActivity([]));
    if (tab === "categories") api<CategoryNode[]>("/catalogue/categories").then((t) => setCats(flatten(t))).catch(() => undefined);
  }, [tab, id]);

  async function act(action: string, confirmText?: string) {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const r = await api<BulkResult>("/catalogue/products/bulk", { method: "POST", json: { action, product_ids: [id] } });
      const why = Object.keys(r.details).join(", ").replace(/_/g, " ");
      setNotice(r.changed ? (action === "publish" ? "Queued for publishing. It shows as Published once WooCommerce confirms it (Publishing tab)." : "Done.") : `Nothing changed${why ? ` (${why})` : ""}.`);
      await load();
      if (tab === "ai") setVersions(await api<Content[]>(`/catalogue/products/${id}/content`));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That did not work.");
    } finally {
      setBusy(false);
    }
  }

  async function splitByAmount() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const plan = await api<{ splittable: boolean; keeps: string | null; groups: { amount: string; title: string; supplier_records: number }[] }>(`/catalogue/products/${id}/split-by-amount`);
      if (!plan.splittable) {
        setNotice("This card has one face value or none, so there is nothing to split.");
        return;
      }
      const lines = plan.groups.map((g) => `${g.title} (${g.supplier_records} supplier records)${g.amount === plan.keeps ? " stays on this product" : " becomes a new draft product"}`).join("\n");
      if (!window.confirm(`Split this gift card by face value?\n\n${lines}\n\nThe AI text written for its listings is removed and has to be written again.`)) return;
      const r = await api<{ created: { id: string; title: string }[] }>(`/catalogue/products/${id}/split-by-amount`, { method: "POST" });
      setNotice(`Split into ${r.created.length + 1} products: ${r.created.map((x) => x.title).join(", ")} are new.`);
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That did not work.");
    } finally {
      setBusy(false);
    }
  }

  if (error && !p) return <Notice tone="bad">{error}</Notice>;
  if (!p) return <div className="h-64 animate-pulse rounded-xl bg-ink-50" />;

  const cover = p.media.find((m) => m.media_type === "cover") ?? p.media[0];
  const c = p.content;

  return (
    <>
      <div className="mb-1 text-sm"><Link href="/catalogue" className="text-ink-500 hover:text-ink-900">← Catalogue</Link></div>
      <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-start">
        {cover && (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={cover.source_url} alt="" className="h-28 w-20 shrink-0 rounded-lg object-cover ring-1 ring-ink-100" />
        )}
        <div className="min-w-0 flex-1">
          <h1 className="text-xl font-bold text-ink-900">{p.canonical_title}</h1>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <ProductStatus value={p.product_status} />
            <AiStatus value={c?.content_status ?? null} />
            <Pill>{p.product_type.replace("_", " ")}</Pill>
            {p.sku && <span className="rounded bg-ink-900 px-2 py-0.5 font-mono text-xs font-semibold text-white" title="OMGGamer SKU">{p.sku}</span>}
            <span className="font-mono text-xs text-ink-500">
              {p.supplier_products.map((s) => `${s.supplier_code} ${s.external_product_id}`).join(" · ")}
            </span>
          </div>
          {p.master_product_id && (
            <p className="mt-2 text-sm text-amber-700">
              Merged into <Link className="underline" href={`/catalogue/${p.master_product_id}`}>another product</Link>.
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          {can("content:write") && (
            <Button variant="ghost" disabled={busy} onClick={() => act(c ? "regenerate_ai" : "generate_ai", c ? "Generate a new AI version? The current one is kept in the version history." : undefined)}>
              {c ? "Regenerate AI" : "Generate AI content"}
            </Button>
          )}
          {can("catalogue:write") && (p.product_type === "gift_card" || p.product_type === "game_currency") && (
            <Button variant="ghost" disabled={busy} onClick={splitByAmount}>Split by amount</Button>
          )}
          {can("publishing:approve") && <Button disabled={busy} onClick={() => act("approve")}>Approve</Button>}
          {can("publishing:approve") && <Button variant="ghost" disabled={busy} onClick={() => act("reject")}>Reject</Button>}
          {can("publishing:manage") && (
            <Button
              variant="ghost"
              disabled={busy || !(["approved", "published", "unpublished"].includes(p.product_status) || (["draft", "review"].includes(p.product_status) && can("publishing:approve")))}
              onClick={() => act("publish", ["draft", "review"].includes(p.product_status) ? "Approve this product and queue it for publishing to WooCommerce?" : "Queue this product for publishing to WooCommerce?")}
            >
              Publish
            </Button>
          )}
        </div>
      </div>

      {error && <div className="mb-4"><Notice tone="bad">{error}</Notice></div>}
      {notice && <div className="mb-4"><Notice tone="ok">{notice}</Notice></div>}

      <div className="mb-5 flex gap-1 overflow-x-auto border-b border-ink-100" role="tablist">
        {TABS.map(([key, label]) => (
          <button
            key={key}
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={cx(
              "whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium transition",
              tab === key ? "border-brand-600 text-brand-700" : "border-transparent text-ink-500 hover:text-ink-900",
            )}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "overview" && <Overview p={p} onSaved={load} canEdit={can("catalogue:write")} />}

      {tab === "original" && (
        <div className="grid gap-6 xl:grid-cols-[280px_minmax(0,1fr)]">
          <div className="space-y-6">
          <Card title="Supplier records">
            <ul className="space-y-1">
              {p.supplier_products.map((s) => (
                <li key={s.id}>
                  <button
                    onClick={() => setOriginalId(s.id)}
                    className={cx("w-full rounded-lg px-3 py-2 text-left text-sm", originalId === s.id ? "bg-brand-50 text-brand-800" : "hover:bg-ink-50")}
                  >
                    <div className="font-mono text-xs uppercase text-ink-500">{s.supplier_code} {s.external_product_id}</div>
                    <div className="truncate font-medium">{s.original_title}</div>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
          <AliasCard productId={p.id} canEdit={can("catalogue:write")} />
          </div>
          <Card title="Original data (never edited by OMGGamer OS)">
            {!original ? (
              <div className="h-40 animate-pulse rounded-lg bg-ink-50" />
            ) : (
              <>
                <dl className="divide-y divide-ink-100">
                  <Row k="Title" v={original.original_title} />
                  <Row k="Last fetched" v={fmtDate(original.last_fetched_at)} />
                  <Row k="Import status" v={original.import_status} />
                </dl>
                <h3 className="mt-4 text-xs font-semibold uppercase tracking-wide text-ink-500">Description</h3>
                <p className="mt-1 whitespace-pre-line text-sm text-ink-800">{plain(original.original_description) || "—"}</p>
                <details className="mt-4">
                  <summary className="cursor-pointer text-sm font-semibold text-ink-700">Raw supplier payload</summary>
                  <pre className="mt-2 max-h-[480px] overflow-auto rounded-lg bg-navy-950 p-3 text-[12px] text-ink-100">
                    {JSON.stringify(original.raw_payload, null, 2)}
                  </pre>
                </details>
              </>
            )}
          </Card>
        </div>
      )}

      {tab === "variants" && (
        <Card title={`${p.variants.length} variants`}>
          {p.variants.length === 0 ? <Empty title="No variants" /> : (
            <div className="-mx-5 overflow-x-auto">
              <table className="w-full min-w-[720px] text-sm">
                <thead>
                  <tr className="border-b border-ink-100 text-left text-xs font-semibold uppercase tracking-wide text-ink-500">
                    <th className="px-5 py-2">SKU</th><th className="px-3 py-2">Platform</th><th className="px-3 py-2">Edition</th>
                    <th className="px-3 py-2">Region</th><th className="px-3 py-2">Activation</th><th className="px-3 py-2 text-right">Offers</th>
                    <th className="px-5 py-2 text-right">Lowest</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink-100">
                  {p.variants.map((v) => (
                    <tr key={v.id}>
                      <td className="px-5 py-2 font-mono text-xs">{v.sku}</td><td className="px-3 py-2">{v.platform ?? "—"}</td>
                      <td className="px-3 py-2">{v.edition ?? "Standard"}</td><td className="px-3 py-2">{v.region ?? "—"}</td>
                      <td className="px-3 py-2 capitalize">{v.activation_type?.replace("_", " ") ?? "—"}</td>
                      <td className="px-3 py-2 text-right font-mono">{v.offer_count}</td>
                      <td className="px-5 py-2 text-right font-mono">{money(v.lowest_price, v.lowest_price_currency)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {tab === "offers" && (
        <Card title={`${p.offers.length} supplier offers`} aside={<span className="text-xs text-ink-500">Supplier purchase prices, never edited</span>}>
          {p.offers.length === 0 ? <Empty title="No offers" /> : (
            <div className="-mx-5 overflow-x-auto">
              <table className="w-full min-w-[720px] text-sm">
                <thead>
                  <tr className="border-b border-ink-100 text-left text-xs font-semibold uppercase tracking-wide text-ink-500">
                    <th className="px-5 py-2">Seller</th><th className="px-3 py-2">Variant</th><th className="px-3 py-2">Availability</th>
                    <th className="px-3 py-2 text-right">Qty</th><th className="px-3 py-2 text-right">Price</th><th className="px-5 py-2">Synced</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink-100">
                  {[...p.offers].sort((a, b) => Number(a.supplier_price) - Number(b.supplier_price)).map((o) => {
                    const v = p.variants.find((x) => x.id === o.variant_id);
                    return (
                      <tr key={o.id}>
                        <td className="px-5 py-2">{o.seller_id ?? "—"} <span className="font-mono text-[11px] text-ink-400">{o.external_offer_id}</span></td>
                        <td className="px-3 py-2">{v ? [v.platform, v.edition, v.region].filter(Boolean).join(" · ") : "—"}</td>
                        <td className="px-3 py-2"><Pill tone={o.availability_status === "in_stock" ? "ok" : o.availability_status === "preorder" ? "info" : "muted"}>{o.availability_status.replace("_", " ")}</Pill></td>
                        <td className="px-3 py-2 text-right font-mono">{o.available_quantity}</td>
                        <td className="px-3 py-2 text-right font-mono">{money(o.supplier_price, o.currency)}</td>
                        <td className="px-5 py-2 text-xs text-ink-500">{fmtDate(o.last_synced_at)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {tab === "offers" && can("pricing:read") && <SellingPrices productId={p.id} canRecalc={can("pricing:manage")} />}

      {tab === "ai" && (
        <div className="space-y-6">
          <Card title="Original (supplier)">
            {original || p.supplier_products[0] ? (
              <>
                <h3 className="font-semibold text-ink-900">{original?.original_title ?? p.supplier_products[0]?.original_title}</h3>
                <p className="mt-2 max-h-72 overflow-auto whitespace-pre-line text-sm text-ink-700">{plain(original?.original_description) || ""}</p>
              </>
            ) : (
              <p className="text-sm text-ink-400">No supplier data.</p>
            )}
          </Card>
          {listings && listings.length > 0 && (
            <ListingsPanel p={p} listings={listings} reload={reloadListings} canWrite={can("content:write")} canApprove={can("publishing:approve")} canPublish={can("publishing:manage")} />
          )}
          {!c ? (
            <Card><Empty title="No AI content yet">Use “Generate AI content”. The supplier’s original text stays untouched either way.</Empty></Card>
          ) : (
            <details className="rounded-xl" open={!listings || listings.length === 0}>
              <summary className="cursor-pointer rounded-xl border border-ink-100 bg-white px-5 py-3 text-sm font-semibold text-ink-900">
                {listings && listings.length > 0 ? "Product-wide AI text (used by a listing until its own text is approved)" : `AI version ${c.version}`}
              </summary>
              <div className="mt-3 space-y-6">
                <Card title={`AI version ${c.version}`} aside={<div className="flex items-center gap-2"><AiStatus value={c.content_status} />{can("content:write") && <Button variant="ghost" onClick={() => setEditingText(!editingText)}>{editingText ? "Close editor" : "Edit text"}</Button>}</div>}>
                  {editingText ? (
                    <ContentEditor
                      productId={p.id}
                      initial={c}
                      canPublish={can("publishing:manage")}
                      onDone={async () => {
                        setVersions(await api<Content[]>(`/catalogue/products/${id}/content`));
                        await load();
                      }}
                      onCancel={() => setEditingText(false)}
                    />
                  ) : (<>
                  <h3 className="font-semibold text-ink-900">{c.title ?? "—"}</h3>
                  {c.short_description && <p className="mt-2 text-sm font-medium text-ink-800">{c.short_description}</p>}
                  <div className="mt-2">
                    {!c.long_description ? (
                      <p className="text-sm text-ink-700">—</p>
                    ) : /<\/?(p|h\d|ul|ol|li|br|div)\b/i.test(c.long_description) ? (
                      <p className="whitespace-pre-line text-sm text-ink-700">{plain(c.long_description)}</p>
                    ) : (
                      <Markdown text={c.long_description} />
                    )}
                  </div>
                  {c.tags.length > 0 && (
                    <div className="mt-3 flex flex-wrap gap-1">{c.tags.map((t) => <Pill key={t}>{t}</Pill>)}</div>
                  )}
                  <p className="mt-4 text-xs text-ink-500">
                    {c.model ?? "manual"}{c.prompt_version ? ` · prompt ${c.prompt_version}` : ""} · {fmtDate(c.generated_at)}
                  </p>
                  {Array.isArray(c.review_flags) && (c.review_flags as string[]).length > 0 && (
                    <div className="mt-3">
                      <Notice tone="bad">Needs a check: {(c.review_flags as string[]).join("; ")}</Notice>
                    </div>
                  )}
                  </>)}
                </Card>
                {!editingText && <SectionsCard s={c.sections ?? {}} />}
              </div>
            </details>
          )}
          <Card title="Version history">
            {!versions ? <div className="h-16 animate-pulse rounded-lg bg-ink-50" /> : versions.length === 0 ? <Empty title="No versions" /> : (
              <ul className="divide-y divide-ink-100 text-sm">
                {versions.map((v) => (
                  <li key={v.id} className="flex flex-wrap items-center gap-3 py-2">
                    <span className="font-mono text-xs">v{v.version}</span>
                    <AiStatus value={v.content_status} />
                    {v.is_current && <Pill tone="info">current</Pill>}
                    <span className="truncate text-ink-700">{v.title}</span>
                    <span className="ml-auto text-xs text-ink-500">{v.model ?? v.origin} · {fmtDate(v.created_at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}

      {tab === "categories" && <Categories p={p} options={cats} canEdit={can("catalogue:write")} onSaved={load} />}

      {tab === "media" && (
        <Card title={`${p.media.length} images and videos`}>
          {p.media.length === 0 ? <Empty title="No media" /> : (
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
              {p.media.map((m) => (
                <a key={m.id} href={m.source_url} target="_blank" rel="noreferrer" className="group block">
                  {m.media_type === "video" ? (
                    <div className="grid aspect-video place-items-center rounded-lg bg-navy-900 text-xs text-white">Video</div>
                  ) : (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={m.storage_url ?? m.source_url} alt={c?.image_alt_text?.[m.source_url] ?? ""} loading="lazy" className="aspect-video w-full rounded-lg object-cover ring-1 ring-ink-100" />
                  )}
                  <div className="mt-1 flex justify-between text-xs text-ink-500"><span className="capitalize">{m.media_type}</span><span>{m.processing_status}</span></div>
                </a>
              ))}
            </div>
          )}
        </Card>
      )}

      {tab === "seo" && (
        <Card title="Search engine preview" aside={c && <AiStatus value={c.content_status} />}>
          {!c ? <Empty title="No SEO content yet">Generated with the AI content.</Empty> : (
            <>
              <div className="rounded-lg border border-ink-100 p-4">
                <div className="text-xs text-emerald-700">omggamer.com › products › {seoSlug(c.focus_keyword, p.slug)}</div>
                <div className="mt-1 text-lg text-blue-800">{c.meta_title ?? c.title}</div>
                <div className="mt-1 text-sm text-ink-700">{c.meta_description}</div>
              </div>
              <dl className="mt-4 divide-y divide-ink-100">
                <Row k="Meta title" v={c.meta_title && <>{c.meta_title} <span className={cx("text-xs", c.meta_title.length > 60 ? "text-rose-600" : "text-ink-400")}>({c.meta_title.length}/60)</span></>} />
                <Row k="Focus keyword" v={c.focus_keyword ?? "—"} />
                <Row k="Meta description" v={c.meta_description && <>{c.meta_description} <span className={cx("text-xs", c.meta_description.length > 160 ? "text-rose-600" : "text-ink-400")}>({c.meta_description.length}/160)</span></>} />
                <Row
                  k="Slug"
                  v={
                    <>
                      <span className="font-mono">{seoSlug(c.focus_keyword, p.slug)}</span>
                      <span className="mt-0.5 block text-xs text-ink-500">
                        From the focus keyword, used when a listing is first created. Listings already on the store keep their URL.
                      </span>
                    </>
                  }
                />
                <Row k="Tags" v={c.tags.join(", ")} />
              </dl>
            </>
          )}
        </Card>
      )}

      {tab === "publishing" && (
        <div className="space-y-6">
          <PlatformListings productId={p.id} canManage={can("publishing:manage")} />
          <Card title="Storefront listings">
            {!history ? <div className="h-16 animate-pulse rounded-lg bg-ink-50" /> : history.mappings.length === 0 ? <Empty title="Not published to any storefront" /> : (
              <dl className="divide-y divide-ink-100">
                {history.mappings.map((m, i) => (
                  <Row key={`${m.storefront}-${i}`} k={m.storefront} v={<>{m.sync_status} · WooCommerce #{m.external_product_id ?? "—"} · {fmtDate(m.last_synced_at)}{m.last_error && <span className="block text-xs text-rose-700">{m.last_error}</span>}</>} />
                ))}
              </dl>
            )}
          </Card>
          <Card title="History">
            {!history ? null : history.events.length === 0 ? <Empty title="No publishing activity" /> : (
              <ul className="divide-y divide-ink-100 text-sm">
                {history.events.map((e, i) => (
                  <li key={i} className="flex flex-wrap gap-3 py-2">
                    <span className="w-36 shrink-0 text-xs text-ink-500">{fmtDate(e.created_at)}</span>
                    <Pill tone={e.status === "failed" ? "bad" : e.status === "success" || e.status === "completed" ? "ok" : "info"}>{e.status}</Pill>
                    <span>{e.kind === "queue" ? "Queued" : "Sync"} {e.action} → {e.storefront}</span>
                    {e.detail && <span className="w-full text-xs text-rose-700">{e.detail}</span>}
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}

      {tab === "activity" && (
        <Card title="Activity log">
          {!activity ? <div className="h-16 animate-pulse rounded-lg bg-ink-50" /> : activity.length === 0 ? <Empty title="No recorded activity" /> : (
            <ul className="divide-y divide-ink-100 text-sm">
              {activity.map((a) => (
                <li key={a.id} className="flex flex-wrap gap-3 py-2">
                  <span className="w-36 shrink-0 text-xs text-ink-500">{fmtDate(a.created_at)}</span>
                  <span className="font-medium text-ink-900">{a.summary || a.action}</span>
                  <span className="ml-auto text-xs text-ink-500">{a.actor_email ?? "system"}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </>
  );
}

const PRODUCT_TYPES = ["game", "dlc", "software", "gift_card", "game_currency", "game_account", "subscription", "hardware", "accessory"];

function Overview({ p, onSaved, canEdit }: { p: ProductDetail; onSaved: () => Promise<void>; canEdit: boolean }) {
  const [form, setForm] = useState({
    canonical_title: p.canonical_title,
    developer: p.developer ?? "",
    publisher: p.publisher ?? "",
    brand: p.brand ?? "",
    release_date: p.release_date ?? "",
    preorder_enabled: p.preorder_enabled ?? true,
    product_type: p.product_type,
  });
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  async function save(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    try {
      await api(`/catalogue/products/${p.id}`, {
        method: "PATCH",
        json: {
          canonical_title: form.canonical_title,
          developer: form.developer || null,
          publisher: form.publisher || null,
          brand: form.brand || null,
          release_date: form.release_date || null,
          preorder_enabled: form.preorder_enabled,
          product_type: form.product_type,
        },
      });
      setMsg({ tone: "ok", text: "Saved. Supplier data is unchanged; these edits are kept on future imports." });
      await onSaved();
    } catch (err) {
      setMsg({ tone: "bad", text: err instanceof ApiError ? err.message : "Could not save." });
    }
  }

  const prices = p.offers.filter((o) => ["in_stock", "preorder"].includes(o.availability_status) && o.available_quantity > 0);
  const cheapest = [...prices].sort((a, b) => Number(a.supplier_price) - Number(b.supplier_price))[0];

  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_340px]">
      <Card title="Product facts">
        <form onSubmit={save} className="grid gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2"><Field label="Title" value={form.canonical_title} onChange={(e) => setForm({ ...form, canonical_title: e.target.value })} disabled={!canEdit} required /></div>
          <label className="block text-xs font-semibold text-ink-700 sm:col-span-2">
            Product type
            <select value={form.product_type} onChange={(e) => setForm({ ...form, product_type: e.target.value })} disabled={!canEdit} className="mt-1 h-10 w-full rounded-lg border border-ink-200 bg-white px-3 text-sm font-normal">
              {PRODUCT_TYPES.map((t) => <option key={t} value={t}>{t.replace("_", " ")}</option>)}
            </select>
            <span className="mt-1 block font-normal text-ink-500">Decides the wording on the store: a currency gets “Top-up”, a game “Digital Key”.</span>
          </label>
          <Field label="Developer" value={form.developer} onChange={(e) => setForm({ ...form, developer: e.target.value })} disabled={!canEdit} />
          <Field label="Publisher" value={form.publisher} onChange={(e) => setForm({ ...form, publisher: e.target.value })} disabled={!canEdit} />
          <Field label="Brand" value={form.brand} onChange={(e) => setForm({ ...form, brand: e.target.value })} disabled={!canEdit} />
          <Field label="Release date" type="date" value={form.release_date} onChange={(e) => setForm({ ...form, release_date: e.target.value })} disabled={!canEdit} />
          <label className="flex items-start gap-2 text-sm text-ink-700 sm:col-span-2">
            <input type="checkbox" className="mt-0.5" checked={form.preorder_enabled} onChange={(e) => setForm({ ...form, preorder_enabled: e.target.checked })} disabled={!canEdit} />
            <span>
              Sell as a pre-order when no supplier has stock
              <span className="block text-xs text-ink-500">The customer pays 10% of the last store price now and the rest when it is back in stock.</span>
            </span>
          </label>
          {canEdit && <div className="sm:col-span-2"><Button type="submit">Save</Button></div>}
        </form>
        {msg && <div className="mt-4"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      </Card>
      <Card title="Summary">
        <dl className="divide-y divide-ink-100">
          <Row k="Variants" v={p.variants.length} />
          <Row k="Offers" v={`${p.offers.length} (${prices.length} available)`} />
          <Row k="Lowest price" v={cheapest ? money(cheapest.supplier_price, cheapest.currency) : "—"} />
          <Row k="Categories" v={p.categories.map((c) => c.name).join(", ")} />
          <Row k="Slug" v={<span className="font-mono text-xs">{p.slug}</span>} />
          <Row k="Created" v={fmtDate(p.created_at)} />
          <Row k="Updated" v={fmtDate(p.updated_at)} />
          {p.merged_from.length > 0 && <Row k="Merged from" v={`${p.merged_from.length} product(s)`} />}
        </dl>
      </Card>
    </div>
  );
}

function Categories({ p, options, canEdit, onSaved }: { p: ProductDetail; options: { id: string; name: string }[]; canEdit: boolean; onSaved: () => Promise<void> }) {
  const [chosen, setChosen] = useState<string[]>(p.categories.map((c) => c.id));
  const [msg, setMsg] = useState<string | null>(null);
  const attrs: [string, string[]][] = [
    ["Platform", [...new Set(p.variants.map((v) => v.platform).filter(Boolean) as string[])]],
    ["Edition", [...new Set(p.variants.map((v) => v.edition ?? "Standard"))]],
    ["Region", [...new Set(p.variants.map((v) => v.region).filter(Boolean) as string[])]],
    ["Activation", [...new Set(p.variants.map((v) => v.activation_type).filter(Boolean) as string[])]],
    ["Language", [...new Set(p.variants.map((v) => v.language).filter(Boolean) as string[])]],
    ["Developer", p.developer ? [p.developer] : []],
    ["Publisher", p.publisher ? [p.publisher] : []],
  ];

  async function save() {
    setMsg(null);
    try {
      await api(`/catalogue/products/${p.id}/categories`, { method: "PUT", json: { category_ids: chosen } });
      setMsg("Categories saved.");
      await onSaved();
    } catch (err) {
      setMsg(err instanceof ApiError ? err.message : "Could not save.");
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card title="Categories">
        <ul className="mb-4 space-y-1 text-sm">
          {p.categories.length === 0 && <li className="text-ink-500">No categories yet.</li>}
          {p.categories.map((c) => (
            <li key={c.id} className="flex items-center gap-2">{c.name} <Pill>{c.source}</Pill></li>
          ))}
        </ul>
        {canEdit && (
          <>
            <select
              multiple
              aria-label="Categories"
              className="h-48 w-full rounded-lg border border-ink-200 p-2 text-sm"
              value={chosen}
              onChange={(e) => setChosen([...e.target.selectedOptions].map((o) => o.value))}
            >
              {options.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
            <p className="mt-1 text-xs text-ink-500">Hold Ctrl/⌘ to choose several. Manage the tree under Categories.</p>
            <Button className="mt-3" onClick={save}>Save categories</Button>
            {msg && <p className="mt-2 text-sm text-ink-700">{msg}</p>}
          </>
        )}
      </Card>
      <Card title="Attributes" aside={<span className="text-xs text-ink-500">from supplier data</span>}>
        <dl className="divide-y divide-ink-100">
          {attrs.map(([k, v]) => <Row key={k} k={k} v={v.length ? v.join(", ") : null} />)}
        </dl>
      </Card>
    </div>
  );
}

type PriceRow = { variant_id: string; label: string; storefront: string; currency: string; cost: string | null; cost_currency: string | null; preview_price: string | null; stored_price: string | null; rule: string | null; note: string | null };

function SellingPrices({ productId, canRecalc }: { productId: string; canRecalc: boolean }) {
  const [rows, setRows] = useState<PriceRow[] | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const load = useCallback(() => api<PriceRow[]>(`/pricing/products/${productId}`).then(setRows).catch(() => setRows([])), [productId]);
  useEffect(() => {
    void load();
  }, [load]);
  async function recalc() {
    const r = await api<{ changed?: number }>("/pricing/recalculate", { method: "POST", json: { product_ids: [productId] } });
    setMsg(`Prices saved (${r.changed ?? 0} changed).`);
    await load();
  }
  return (
    <div className="mt-6">
      <Card title="Selling prices" aside={canRecalc && <Button variant="ghost" className="h-8" onClick={recalc}>Recalculate</Button>}>
        {msg && <p className="mb-2 text-sm text-emerald-700">{msg}</p>}
        {!rows ? <div className="h-16 animate-pulse rounded-lg bg-ink-50" /> : rows.length === 0 ? <Empty title="No variants" /> : (
          <div className="-mx-5 overflow-x-auto">
            <table className="w-full min-w-[640px] text-sm">
              <thead><tr className="border-b border-ink-100 text-left text-xs font-semibold uppercase text-ink-500"><th className="px-5 py-2">Variant</th><th className="px-3 py-2">Storefront</th><th className="px-3 py-2 text-right">Cost</th><th className="px-3 py-2 text-right">Calculated</th><th className="px-3 py-2 text-right">Saved</th><th className="px-5 py-2">Rule</th></tr></thead>
              <tbody className="divide-y divide-ink-100">
                {rows.map((r) => (
                  <tr key={`${r.variant_id}${r.storefront}`}>
                    <td className="px-5 py-2">{r.label}</td>
                    <td className="px-3 py-2">{r.storefront}</td>
                    <td className="px-3 py-2 text-right font-mono">{money(r.cost, r.cost_currency)}</td>
                    <td className="px-3 py-2 text-right font-mono">{r.preview_price ? money(r.preview_price, r.currency) : <span className="text-xs text-ink-500">{r.note}</span>}</td>
                    <td className="px-3 py-2 text-right font-mono">{money(r.stored_price, r.currency)}</td>
                    <td className="px-5 py-2 text-ink-600">{r.rule ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
