"use client";

import { useState } from "react";
import { Button, Notice } from "@/components/ui";
import { api, ApiError, type ContentSections } from "@/lib/api";

export type EditableContent = {
  title: string | null;
  short_description: string | null;
  long_description: string | null;
  meta_title: string | null;
  meta_description: string | null;
  focus_keyword?: string | null;
  sections?: ContentSections;
};

const lines = (v: string[] | undefined) => (v ?? []).join("\n");
const toList = (t: string) => t.split("\n").map((x) => x.trim()).filter(Boolean);

const box = "mt-1 w-full rounded-lg border border-ink-200 px-3 py-2 text-sm text-ink-900 outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-500/20";

function Label({ k, hint, children }: { k: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-xs font-semibold uppercase tracking-wide text-ink-500">{k}</span>
      {hint && <span className="ml-2 text-xs font-normal normal-case text-ink-400">{hint}</span>}
      {children}
    </label>
  );
}

/** Edit AI-written store text by hand. Saved text is sent to the store by the next publish (or "Save and publish"). */
export function ContentEditor({
  productId,
  listing,
  initial,
  canPublish,
  onDone,
  onCancel,
}: {
  productId: string;
  /** Set for one store listing's text (its title follows the title formula and is not editable). */
  listing?: string;
  initial: EditableContent;
  canPublish: boolean;
  onDone: () => Promise<void> | void;
  onCancel: () => void;
}) {
  const s = initial.sections ?? {};
  const [f, setF] = useState({
    title: initial.title ?? "",
    short_description: initial.short_description ?? "",
    long_description: initial.long_description ?? "",
    meta_title: initial.meta_title ?? "",
    meta_description: initial.meta_description ?? "",
    focus_keyword: initial.focus_keyword ?? "",
    edition_includes: lines(s.edition_includes),
    activation_steps: lines(s.activation_steps),
    system_requirements: lines(s.system_requirements),
    product_pills: lines(s.product_pills),
    region_warning: s.region_warning ?? "",
    delivery_note: s.delivery_note ?? "",
  });
  const [faq, setFaq] = useState<{ q: string; a: string }[]>(s.faq ?? []);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const set = (k: keyof typeof f, v: string) => setF({ ...f, [k]: v });
  const isListing = listing !== undefined;

  async function save(publish: boolean) {
    setBusy(true);
    setMsg(null);
    try {
      const body = {
        ...(isListing ? { listing } : { title: f.title }),
        short_description: f.short_description,
        long_description: f.long_description,
        meta_title: f.meta_title,
        meta_description: f.meta_description,
        focus_keyword: f.focus_keyword,
        sections: {
          edition_includes: toList(f.edition_includes),
          activation_steps: toList(f.activation_steps),
          system_requirements: toList(f.system_requirements),
          product_pills: toList(f.product_pills),
          region_warning: f.region_warning,
          delivery_note: f.delivery_note,
          faq: faq.filter((i) => i.q.trim() && i.a.trim()),
        },
      };
      const path = isListing ? `/ai/products/${productId}/listings/content` : `/ai/products/${productId}/content`;
      const r = await api<{ status: string; warnings: string[] }>(path, { method: "PUT", json: body });
      let text = r.status === "approved" ? "Saved." : "Saved. It waits for someone who can approve before it goes to the store.";
      if (publish && r.status === "approved") {
        await api("/catalogue/products/bulk", { method: "POST", json: { action: "publish", product_ids: [productId] } });
        text = "Saved and queued for publishing. The store updates in a moment.";
      }
      if (r.warnings.length) text += ` Check: ${r.warnings.join(" ")}`;
      await onDone();
      setMsg({ tone: "ok", text });
    } catch (e) {
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : "That did not work." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <Notice tone="info">
        Your edits are saved as approved text. The next publish sends them to omggamer.com{isListing ? " for this listing" : ""}.
        {isListing ? " The title of a listing follows the title formula, so it is not edited here." : ""}
      </Notice>
      {!isListing && <Label k="Title"><input value={f.title} maxLength={300} onChange={(e) => set("title", e.target.value)} className={box} /></Label>}
      <Label k="Short description"><textarea rows={3} value={f.short_description} onChange={(e) => set("short_description", e.target.value)} className={box} /></Label>
      <Label k="Description" hint="Markdown: ## headings, - lists, **bold**"><textarea rows={12} value={f.long_description} onChange={(e) => set("long_description", e.target.value)} className={`${box} font-mono`} /></Label>
      <div className="grid gap-4 sm:grid-cols-2">
        <Label k="SEO title" hint={`${f.meta_title.length}/60`}><input value={f.meta_title} onChange={(e) => set("meta_title", e.target.value)} className={box} /></Label>
        <Label k="Focus keyword"><input value={f.focus_keyword} maxLength={120} onChange={(e) => set("focus_keyword", e.target.value)} className={box} /></Label>
      </div>
      <Label k="Meta description" hint={`${f.meta_description.length}/160`}><textarea rows={2} value={f.meta_description} onChange={(e) => set("meta_description", e.target.value)} className={box} /></Label>
      <div className="grid gap-4 sm:grid-cols-2">
        <Label k="Edition includes" hint="one per line"><textarea rows={5} value={f.edition_includes} onChange={(e) => set("edition_includes", e.target.value)} className={box} /></Label>
        <Label k="Activation steps" hint="one per line"><textarea rows={5} value={f.activation_steps} onChange={(e) => set("activation_steps", e.target.value)} className={box} /></Label>
        <Label k="System requirements" hint="one per line"><textarea rows={5} value={f.system_requirements} onChange={(e) => set("system_requirements", e.target.value)} className={box} /></Label>
        <Label k="Pills" hint="up to 3, one per line"><textarea rows={5} value={f.product_pills} onChange={(e) => set("product_pills", e.target.value)} className={box} /></Label>
        <Label k="Region warning"><textarea rows={2} value={f.region_warning} onChange={(e) => set("region_warning", e.target.value)} className={box} /></Label>
        <Label k="Delivery note" hint="up to 80 characters"><input value={f.delivery_note} maxLength={80} onChange={(e) => set("delivery_note", e.target.value)} className={box} /></Label>
      </div>
      <fieldset className="space-y-3">
        <legend className="text-xs font-semibold uppercase tracking-wide text-ink-500">FAQ</legend>
        {faq.map((item, n) => (
          <div key={n} className="space-y-2 rounded-lg border border-ink-100 p-3">
            <input aria-label={`Question ${n + 1}`} placeholder="Question" value={item.q} maxLength={200} onChange={(e) => setFaq(faq.map((x, i) => (i === n ? { ...x, q: e.target.value } : x)))} className={box} />
            <textarea aria-label={`Answer ${n + 1}`} placeholder="Answer" rows={3} value={item.a} maxLength={900} onChange={(e) => setFaq(faq.map((x, i) => (i === n ? { ...x, a: e.target.value } : x)))} className={box} />
            <Button type="button" variant="ghost" onClick={() => setFaq(faq.filter((_, i) => i !== n))}>Remove question</Button>
          </div>
        ))}
        {faq.length < 10 && <Button type="button" variant="ghost" onClick={() => setFaq([...faq, { q: "", a: "" }])}>Add a question</Button>}
      </fieldset>
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      <div className="flex flex-wrap gap-2">
        <Button disabled={busy} onClick={() => save(false)}>Save</Button>
        {canPublish && <Button variant="ghost" disabled={busy} onClick={() => save(true)}>Save and publish to the store</Button>}
        <Button variant="ghost" disabled={busy} onClick={onCancel}>Close</Button>
      </div>
    </div>
  );
}
