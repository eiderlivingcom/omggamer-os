"use client";

import { useCallback, useEffect, useState } from "react";
import { Markdown } from "@/components/markdown";
import { ContentEditor } from "@/components/content-editor";
import { Button, Card, Notice, Pill, fmtDate } from "@/components/ui";
import { api, ApiError, type ContentSections, type ProductDetail } from "@/lib/api";

type ListingContent = {
  title: string;
  short_description: string | null;
  long_description: string | null;
  meta_title: string | null;
  meta_description: string | null;
  focus_keyword: string | null;
  sections: ContentSections;
  tags: string[];
  image_alt_text: Record<string, string>;
  review_flags: string[];
  content_status: string;
  model: string | null;
  generated_at: string | null;
};
export type Listing = {
  listing: string;
  title: string;
  label: string;
  variants: number;
  job_status: string | null;
  job_error: string | null;
  url: string | null;
  live: boolean;
  content: ListingContent | null;
};

/** The store listings of a game and their own AI content. Loads when the product is shown. */
export function useListings(productId: string, active: boolean) {
  const [listings, setListings] = useState<Listing[] | null>(null);
  const load = useCallback(
    () => api<Listing[]>(`/ai/products/${productId}/listings`).then(setListings).catch(() => setListings([])),
    [productId],
  );
  useEffect(() => {
    if (active) void load();
  }, [active, load]);
  const working = listings?.some((l) => l.job_status === "queued" || l.job_status === "running") ?? false;
  useEffect(() => {
    if (!active || !working) return;
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [active, working, load]);
  return { listings, load };
}

function Field({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="text-xs font-semibold uppercase tracking-wide text-ink-500">{k}</div>
      <div className="mt-1 text-sm text-ink-900">{children}</div>
    </div>
  );
}

function lines(items: string[] | undefined) {
  const real = (items ?? []).filter(Boolean);
  if (!real.length) return <span className="text-ink-400">—</span>;
  return <ul className="list-disc space-y-0.5 pl-5">{real.map((i, n) => <li key={n}>{i.replace(/^## /, "")}</li>)}</ul>;
}

function Body({ c, media }: { c: ListingContent; media: ProductDetail["media"] }) {
  const s = c.sections ?? {};
  const alts = Object.entries(c.image_alt_text ?? {});
  return (
    <div className="space-y-5">
      {c.review_flags.length > 0 && <Notice tone="bad">Needs a check: {c.review_flags.join("; ")}</Notice>}
      <Field k="Title"><span className="font-semibold">{c.title}</span></Field>
      <Field k="Short description">{c.short_description || <span className="text-ink-400">—</span>}</Field>
      <Field k="Description">{c.long_description ? <Markdown text={c.long_description} /> : <span className="text-ink-400">—</span>}</Field>
      <Field k="Edition includes">{lines(s.edition_includes)}</Field>
      <Field k="Activation steps">{lines(s.activation_steps)}</Field>
      <Field k="FAQ">
        {s.faq?.length ? (
          <div className="space-y-2">
            {s.faq.map((f, n) => (
              <div key={n}>
                <div className="font-semibold">{f.q}</div>
                <div className="text-ink-700">{f.a}</div>
              </div>
            ))}
          </div>
        ) : (
          <span className="text-ink-400">—</span>
        )}
      </Field>
      <Field k="Search engine">
        <div className="rounded-lg border border-ink-100 p-3">
          <div className="text-blue-800">{c.meta_title || c.title}</div>
          <div className="mt-1 text-ink-700">{c.meta_description || "—"}</div>
          <div className="mt-1 text-xs text-ink-500">Focus keyword: {c.focus_keyword || "—"}</div>
        </div>
      </Field>
      <Field k="Image alt text">
        {alts.length ? (
          <ul className="space-y-2">
            {alts.map(([url, alt]) => (
              <li key={url} className="flex items-center gap-3">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={media.find((m) => m.source_url === url)?.storage_url ?? url} alt={alt} loading="lazy" className="h-12 w-20 shrink-0 rounded object-cover ring-1 ring-ink-100" />
                <span>{alt}</span>
              </li>
            ))}
          </ul>
        ) : (
          <span className="text-ink-400">—</span>
        )}
      </Field>
      <p className="text-xs text-ink-500">{c.model ?? "—"} · {fmtDate(c.generated_at)}</p>
    </div>
  );
}

type Merchant = { title?: string; description?: string; brand?: string; product_type?: string; gpc?: string; exclude?: string };

/** Data only Google Merchant Center gets for this listing. Empty fields use the website's text. */
function MerchantBox({ productId, listing, canWrite }: { productId: string; listing: string; canWrite: boolean }) {
  const [m, setM] = useState<Merchant | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  useEffect(() => {
    api<{ merchant: Merchant; draft: { description: string } | null }>(`/merchant/${productId}?listing=${encodeURIComponent(listing)}`)
      .then((r) => {
        setM(r.merchant);
        setDraft(r.draft?.description ?? null);
      })
      .catch((e) => setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : "Could not load." }));
  }, [productId, listing]);
  if (!m) return msg ? <Notice tone="bad">{msg.text}</Notice> : <p className="text-sm text-ink-500">Loading Merchant data…</p>;
  const set = (k: keyof Merchant, v: string) => setM({ ...m, [k]: v });
  async function save() {
    setBusy(true);
    setMsg(null);
    try {
      await api(`/merchant/${productId}`, {
        method: "PUT",
        json: { listing, title: m?.title ?? "", description: m?.description ?? "", brand: m?.brand ?? "", product_type: m?.product_type ?? "", gpc: m?.gpc ?? "", exclude: m?.exclude === "1" },
      });
      setMsg({ tone: "ok", text: "Saved. The Merchant feed updates within minutes." });
    } catch (e) {
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : "That did not work." });
    } finally {
      setBusy(false);
    }
  }
  const input = "mt-1 w-full rounded-lg border border-ink-200 px-3 py-2 text-sm";
  return (
    <div className="space-y-3 rounded-lg border border-ink-100 bg-ink-50/50 p-4">
      <div className="text-xs font-semibold uppercase tracking-wide text-ink-500">Google Merchant Center</div>
      <p className="text-sm text-ink-500">Only the Merchant feed uses these. The website keeps its own text. Leave a field empty to use the text of the website.</p>
      <label className="block text-sm"><span className="text-xs font-semibold text-ink-700">Title (up to 150 characters)</span>
        <input disabled={!canWrite} maxLength={150} value={m.title ?? ""} onChange={(e) => set("title", e.target.value)} className={input} /></label>
      <label className="block text-sm"><span className="text-xs font-semibold text-ink-700">Description</span>
        <textarea disabled={!canWrite} rows={5} maxLength={5000} value={m.description ?? ""} onChange={(e) => set("description", e.target.value)} className={input} /></label>
      {canWrite && draft && !m.description && <Button variant="ghost" onClick={() => set("description", draft)}>Use a plain draft</Button>}
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="block text-sm"><span className="text-xs font-semibold text-ink-700">Brand</span><input disabled={!canWrite} value={m.brand ?? ""} onChange={(e) => set("brand", e.target.value)} className={input} /></label>
        <label className="block text-sm"><span className="text-xs font-semibold text-ink-700">Product type</span><input disabled={!canWrite} value={m.product_type ?? ""} onChange={(e) => set("product_type", e.target.value)} className={input} placeholder="Games > Xbox 360" /></label>
        <label className="block text-sm"><span className="text-xs font-semibold text-ink-700">Google category ID</span><input disabled={!canWrite} value={m.gpc ?? ""} onChange={(e) => set("gpc", e.target.value)} className={input} /></label>
      </div>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" disabled={!canWrite} checked={m.exclude === "1"} onChange={(e) => set("exclude", e.target.checked ? "1" : "")} />Leave this product out of Google Merchant Center</label>
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      {canWrite && <Button disabled={busy} onClick={save}>Save Merchant data</Button>}
    </div>
  );
}

export function ListingsPanel({
  p,
  listings,
  reload,
  canWrite,
  canApprove,
  canPublish = false,
}: {
  p: ProductDetail;
  listings: Listing[];
  reload: () => Promise<void>;
  canWrite: boolean;
  canApprove: boolean;
  canPublish?: boolean;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const written = listings.filter((l) => l.content).length;
  const waiting = listings.filter((l) => l.content && l.content.content_status !== "approved").length;

  async function run(path: string, body: object, done: (r: Record<string, number>) => string, confirmText?: string) {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(true);
    setMsg(null);
    try {
      const r = await api<Record<string, number>>(`/ai/products/${p.id}/listings/${path}`, { method: "POST", json: body });
      setMsg({ tone: "ok", text: done(r) });
      await reload();
    } catch (e) {
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : "That did not work." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title={`Store listings (${listings.length})`} aside={<span className="text-xs text-ink-500">{written} written</span>}>
      <p className="mb-3 text-sm text-ink-500">Each listing gets its own text, FAQ, search texts and image alt text, about its edition, region and platform only. A listing without approved text uses the product-wide text.</p>
      <div className="mb-3 flex flex-wrap gap-2">
        {canWrite && written < listings.length && (
          <Button disabled={busy} onClick={() => run("generate", { missing_only: true }, (r) => `${r.queued} listings queued.`, `Write AI content for ${listings.length - written} listings? Each one is a separate AI request.`)}>
            Write missing ({listings.length - written})
          </Button>
        )}
        {canWrite && written > 0 && (
          <Button variant="ghost" disabled={busy} onClick={() => run("generate", {}, (r) => `${r.queued} listings queued.`, `Rewrite all ${listings.length} listings? Each one is a separate AI request.`)}>
            Rewrite all
          </Button>
        )}
        {canApprove && waiting > 0 && (
          <Button variant="ghost" disabled={busy} onClick={() => run("approve", {}, (r) => `${r.approved} listings approved.`, `Approve the text of ${waiting} listings? Check the flagged ones first.`)}>
            Approve all ({waiting})
          </Button>
        )}
      </div>
      {msg && <div className="mb-3"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      <ul className="divide-y divide-ink-100 rounded-lg border border-ink-100">
        {listings.map((l) => {
          const isOpen = open === l.listing;
          const id = `listing-${l.listing || "main"}`;
          return (
            <li key={l.listing || "main"}>
              <div className="flex items-center hover:bg-ink-50">
                <button type="button" aria-expanded={isOpen} aria-controls={id} onClick={() => setOpen(isOpen ? null : l.listing)} className="flex min-w-0 flex-1 items-center gap-3 px-3 py-3 text-left">
                  <span aria-hidden="true" className="w-4 text-ink-500">{isOpen ? "▾" : "▸"}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-medium text-ink-900">{l.title}</span>
                    <span className="block text-xs text-ink-500">{l.label}</span>
                  </span>
                  {l.job_status === "queued" || l.job_status === "running" ? (
                    <Pill tone="info">{l.job_status === "running" ? "writing" : "queued"}</Pill>
                  ) : !l.content ? (
                    <Pill>not written</Pill>
                  ) : l.content.content_status === "approved" ? (
                    <Pill tone="ok">approved</Pill>
                  ) : (
                    <Pill tone="warn">needs review</Pill>
                  )}
                </button>
                <span className="w-28 shrink-0 pr-3 text-right text-sm">
                  {l.live && l.url ? (
                    <a href={l.url} target="_blank" rel="noopener noreferrer" className="font-medium text-brand-700 hover:underline" aria-label={`Open ${l.title} on the store`}>
                      Live link ↗
                    </a>
                  ) : (
                    <span className="text-xs text-ink-400">{l.url ? "Not live" : "Not published"}</span>
                  )}
                </span>
              </div>
              {isOpen && (
                <div id={id} className="space-y-4 border-t border-ink-100 px-4 py-4">
                  <div className="flex flex-wrap gap-2">
                    {canWrite && l.content && (
                      <Button variant="ghost" disabled={busy} onClick={() => setEditing(editing === l.listing ? null : l.listing)}>
                        {editing === l.listing ? "Close editor" : "Edit text"}
                      </Button>
                    )}
                    {canWrite && (
                      <Button variant="ghost" disabled={busy} onClick={() => run("generate", { listings: [l.listing] }, (r) => (r.queued ? "Queued." : "Already queued."))}>
                        {l.content ? "Rewrite this listing" : "Write this listing"}
                      </Button>
                    )}
                    {canApprove && l.content && l.content.content_status !== "approved" && (
                      <Button disabled={busy} onClick={() => run("approve", { listings: [l.listing] }, () => "Approved. Publish to send it to the store.")}>Approve</Button>
                    )}
                  </div>
                  {l.live && l.url && (
                    <Field k="Live link">
                      <a href={l.url} target="_blank" rel="noopener noreferrer" className="break-all text-brand-700 hover:underline">{l.url}</a>
                    </Field>
                  )}
                  {l.live && <MerchantBox productId={p.id} listing={l.listing} canWrite={canWrite} />}
                  {l.job_error && <Notice tone="bad">{l.job_error}</Notice>}
                  {l.content && editing === l.listing ? (
                    <ContentEditor productId={p.id} listing={l.listing} initial={l.content} canPublish={canPublish} onDone={reload} onCancel={() => setEditing(null)} />
                  ) : l.content ? <Body c={l.content} media={p.media} /> : <p className="text-sm text-ink-500">Nothing written for this listing yet.</p>}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
