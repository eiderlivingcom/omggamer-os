"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Button, Card, Empty, Field, Notice, PageHeader, Pill, cx, fmtDate } from "@/components/ui";
import { money } from "@/components/status";
import { api, ApiError } from "@/lib/api";
import { useSession } from "@/lib/session";

type Opt = {
  variant_id: string; product_id: string; title: string; label: string; currency: string;
  price: string | null; regular: string | null; floor: string | null; cost: string | null; in_stock: boolean;
  suggested_deal_price?: string | null;
};
type Deal = {
  id: string; title: string; currency: string; deal_price: string; compare_price: string; discount: string | null;
  floor_price: string | null; cost: string | null; profit: string | null; quantity: number | null; sold: number;
  left: number | null; starts_at: string; ends_at: string; status: string; source: string; show_counts: boolean;
};
type Settings = {
  auto: boolean; duration_hours: number; quantity: number; min_discount: number; max_discount: number;
  min_profit: number; show_counts: boolean; repeat_days: number;
};
type Check = {
  ok: boolean; problems: string[]; items: Opt[]; currency: string | null; total: string; price: string; floor: string;
  cost: string; profit: string; max_discount: string;
};
type BundleRow = {
  id: string; name: string; items: { variant_id: string; product_id: string }[]; discount_pct: string; partial_pct: string;
  status: string; source: string; sold: number; check: Check; categories?: Cat[];
};
type Cat = { slug: string; name: string; path?: string };
type Idea = { variant_ids: string[]; names: string[]; why: string; total: string; max_discount: string };

const optName = (o: Opt) => `${o.title}${o.label ? ` (${o.label})` : ""}`;

function useCountdown(iso: string | undefined) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  if (!iso) return "";
  const s = Math.max(0, Math.floor((new Date(iso).getTime() - now) / 1000));
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(Math.floor(s / 3600))}:${p(Math.floor((s % 3600) / 60))}:${p(s % 60)}`;
}

function OptionSearch({ onPick, exclude = [] }: { onPick: (o: Opt) => void; exclude?: string[] }) {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<Opt[] | null>(null);
  useEffect(() => {
    if (q.trim().length < 2) {
      setRows(null);
      return;
    }
    const t = setTimeout(() => {
      api<Opt[]>(`/promotions/options?q=${encodeURIComponent(q.trim())}`).then(setRows).catch(() => setRows([]));
    }, 250);
    return () => clearTimeout(t);
  }, [q]);
  return (
    <div>
      <Field label="Find a product on the store" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Farming Simulator 25" />
      {rows && (
        <ul className="mt-2 max-h-64 divide-y divide-ink-100 overflow-y-auto rounded-lg border border-ink-100">
          {rows.filter((o) => !exclude.includes(o.variant_id)).length === 0 ? (
            <li className="px-3 py-3 text-sm text-ink-500">No in-stock options match.</li>
          ) : rows.filter((o) => !exclude.includes(o.variant_id)).map((o) => (
            <li key={o.variant_id}>
              <button type="button" onClick={() => { onPick(o); setQ(""); setRows(null); }} className="flex w-full items-center gap-3 px-3 py-2 text-left text-sm hover:bg-ink-50">
                <span className="min-w-0 flex-1 truncate">{optName(o)}</span>
                <span className="font-mono text-xs text-ink-500">floor {money(o.floor, o.currency)}</span>
                <span className="font-mono">{money(o.price, o.currency)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function DealsTab({ manage, onError, onNotice }: { manage: boolean; onError: (s: string) => void; onNotice: (s: string) => void }) {
  const [deals, setDeals] = useState<{ live: Deal[]; scheduled: Deal[]; past: Deal[] } | null>(null);
  const [s, setS] = useState<Settings | null>(null);
  const [pick, setPick] = useState<Opt | null>(null);
  const [price, setPrice] = useState("");
  const [hours, setHours] = useState("24");
  const [qty, setQty] = useState("20");
  const [counts, setCounts] = useState(true);
  const [start, setStart] = useState("");

  const load = useCallback(async () => {
    try {
      const [d, st] = await Promise.all([api<typeof deals>("/promotions/deals"), api<Settings>("/promotions/settings")]);
      setDeals(d);
      setS(st);
    } catch (e) {
      onError(e instanceof ApiError ? e.message : "Could not load deals.");
    }
  }, [onError]);
  useEffect(() => {
    void load();
  }, [load]);

  const live = deals?.live[0];
  const left = useCountdown(live?.ends_at);

  async function call(path: string, body: unknown, ok: string, method = "POST") {
    try {
      await api(path, { method, json: body });
      onNotice(ok);
      await load();
    } catch (e) {
      onError(e instanceof ApiError ? e.message : "That did not work.");
    }
  }

  const n = Number(price);
  const preview = pick && n > 0 ? {
    off: pick.price ? Math.round((1 - n / Number(pick.price)) * 100) : null,
    profit: pick.cost ? n - Number(pick.cost) : null,
    under: pick.floor ? n < Number(pick.floor) : false,
  } : null;

  return (
    <div className="space-y-6">
      <Card title="Running now" aside={live ? <Pill tone="ok">{live.source === "auto" ? "picked by OS" : "set by you"}</Pill> : undefined}>
        {!deals ? <div className="h-24 animate-pulse rounded-lg bg-ink-50" /> : live ? (
          <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
            <div className="min-w-0">
              <div className="text-base font-semibold text-ink-900">{live.title}</div>
              <div className="mt-1 flex flex-wrap items-baseline gap-2">
                <span className="font-mono text-2xl font-semibold">{money(live.deal_price, live.currency)}</span>
                <s className="font-mono text-sm text-ink-500">{money(live.compare_price, live.currency)}</s>
                {live.discount && <Pill tone="ok">-{Math.round(Number(live.discount))}%</Pill>}
                {live.profit && <span className={cx("text-sm", Number(live.profit) < 0 ? "text-rose-600" : "text-emerald-700")}>profit {money(live.profit, live.currency)} each</span>}
              </div>
              {live.quantity != null && (
                <div className="mt-3 max-w-sm">
                  <div className="h-2 rounded-full bg-ink-100"><div className="h-2 rounded-full bg-amber-400" style={{ width: `${Math.min(100, (live.sold / live.quantity) * 100)}%` }} /></div>
                  <div className="mt-1 flex justify-between text-xs text-ink-500"><span>{live.sold} sold</span><span>{live.left} left</span></div>
                </div>
              )}
            </div>
            <div className="text-right">
              <div className="font-mono text-2xl tabular-nums">{left}</div>
              <div className="text-xs text-ink-500">ends {fmtDate(live.ends_at)}</div>
              {manage && <Button variant="ghost" className="mt-2" onClick={() => window.confirm("End this deal now?") && call(`/promotions/deals/${live.id}/end`, {}, "Deal ended.")}>End now</Button>}
            </div>
          </div>
        ) : (
          <Empty title="No deal running">{s?.auto ? "OS picks one within 5 minutes." : "Automatic deals are off. Set one below or let OS pick one."}</Empty>
        )}
        {manage && (
          <div className="mt-4 border-t border-ink-100 pt-4">
            <Button variant="ghost" onClick={() => call("/promotions/deals/pick", {}, "OS picked a new deal.")}>Let OS pick a deal now</Button>
          </div>
        )}
      </Card>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card title="Set a deal yourself">
          {!manage ? <p className="text-sm text-ink-500">You can view deals; setting them needs pricing rights.</p> : !pick ? (
            <OptionSearch onPick={(o) => { setPick(o); setPrice(o.suggested_deal_price ?? ""); }} />
          ) : (
            <form
              className="space-y-4"
              onSubmit={(e) => {
                e.preventDefault();
                void call("/promotions/deals", {
                  variant_id: pick.variant_id, deal_price: price, hours: Number(hours), quantity: qty ? Number(qty) : null,
                  show_counts: counts, starts_at: start ? new Date(start).toISOString() : null,
                }, "Deal saved and sent to the store.").then(() => setPick(null));
              }}
            >
              <div className="flex items-start justify-between gap-3 rounded-lg bg-ink-50 p-3 text-sm">
                <div className="min-w-0">
                  <div className="font-medium text-ink-900">{optName(pick)}</div>
                  <div className="mt-0.5 text-xs text-ink-500">Store price {money(pick.price, pick.currency)} · floor {money(pick.floor, pick.currency)} · supplier cost {money(pick.cost, pick.currency)}</div>
                </div>
                <button type="button" className="text-xs font-medium text-brand-700 hover:underline" onClick={() => setPick(null)}>Change</button>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label={`Deal price (${pick.currency})`} type="number" step="0.01" min="0" value={price} onChange={(e) => setPrice(e.target.value)} required
                  error={preview?.under ? `Under the floor price (${pick.floor})` : undefined}
                  hint={pick.suggested_deal_price ? `Deepest allowed: ${pick.suggested_deal_price}` : undefined} />
                <Field label="Starts (empty = now)" type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} />
                <Field label="Runs for (hours)" type="number" min="1" max="336" value={hours} onChange={(e) => setHours(e.target.value)} required />
                <Field label="Units at this price (empty = no limit)" type="number" min="1" value={qty} onChange={(e) => setQty(e.target.value)} />
              </div>
              <label className="flex items-center gap-2 text-sm text-ink-700"><input type="checkbox" checked={counts} onChange={(e) => setCounts(e.target.checked)} /> Show &quot;sold / left&quot; under the deal</label>
              {preview && !preview.under && (
                <p className="text-sm text-ink-700">{preview.off != null && `${preview.off}% off. `}{preview.profit != null && <>Profit <span className={preview.profit < 0 ? "text-rose-600" : "text-emerald-700"}>{money(preview.profit.toFixed(2), pick.currency)}</span> per unit before fees.</>}</p>
              )}
              <Button type="submit" disabled={!!preview?.under}>Save deal</Button>
            </form>
          )}
        </Card>

        <Card title="Automatic deals">
          {!s ? <div className="h-24 animate-pulse rounded-lg bg-ink-50" /> : (
            <form
              className="space-y-4"
              onSubmit={(e) => {
                e.preventDefault();
                void call("/promotions/settings", s, "Settings saved.", "PUT");
              }}
            >
              <label className="flex items-start gap-2 text-sm text-ink-700">
                <input type="checkbox" className="mt-0.5" checked={s.auto} onChange={(e) => setS({ ...s, auto: e.target.checked })} disabled={!manage} />
                <span>OS picks a new deal when none is running<span className="block text-xs text-ink-500">The in-stock option with the biggest discount its floor allows, not used in the last {s.repeat_days} days. A deal you set always wins.</span></span>
              </label>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Each deal runs (hours)" type="number" min="1" value={s.duration_hours} onChange={(e) => setS({ ...s, duration_hours: Number(e.target.value) })} disabled={!manage} />
                <Field label="Units per deal (0 = no limit)" type="number" min="0" value={s.quantity} onChange={(e) => setS({ ...s, quantity: Number(e.target.value) })} disabled={!manage} />
                <Field label="Smallest discount (%)" type="number" min="0" max="90" value={s.min_discount} onChange={(e) => setS({ ...s, min_discount: Number(e.target.value) })} disabled={!manage} />
                <Field label="Biggest discount (%)" type="number" min="1" max="95" value={s.max_discount} onChange={(e) => setS({ ...s, max_discount: Number(e.target.value) })} disabled={!manage} />
                <Field label="Profit when no floor is set (%)" type="number" min="0" value={s.min_profit} onChange={(e) => setS({ ...s, min_profit: Number(e.target.value) })} disabled={!manage} />
                <Field label="Don't repeat an option for (days)" type="number" min="0" value={s.repeat_days} onChange={(e) => setS({ ...s, repeat_days: Number(e.target.value) })} disabled={!manage} />
              </div>
              <label className="flex items-center gap-2 text-sm text-ink-700"><input type="checkbox" checked={s.show_counts} onChange={(e) => setS({ ...s, show_counts: e.target.checked })} disabled={!manage} /> Show &quot;sold / left&quot; on automatic deals</label>
              <p className="text-xs text-ink-500">The countdown and the sold/left bar always show real numbers: when the deal ends and how many of its units are left.</p>
              {manage && <Button type="submit">Save settings</Button>}
            </form>
          )}
        </Card>
      </div>

      <Card title="Upcoming and past deals">
        {!deals || (deals.scheduled.length === 0 && deals.past.length === 0) ? <p className="text-sm text-ink-500">Nothing yet.</p> : (
          <div className="-mx-5 -my-5 overflow-x-auto">
            <table className="w-full min-w-[720px] text-sm">
              <thead><tr className="border-b border-ink-100 bg-ink-50/60 text-left text-xs font-medium text-ink-500"><th className="py-2.5 pl-5 pr-4">Product</th><th className="py-2.5 pr-4">When</th><th className="py-2.5 pr-4 text-right">Price</th><th className="py-2.5 pr-4 text-right">Sold</th><th className="py-2.5 pr-4">Status</th><th className="py-2.5 pr-5" /></tr></thead>
              <tbody className="divide-y divide-ink-100">
                {[...deals.scheduled, ...deals.past].map((d) => (
                  <tr key={d.id}>
                    <td className="py-2.5 pl-5 pr-4"><div className="max-w-[22rem] truncate">{d.title}</div><div className="text-xs text-ink-500">{d.source === "auto" ? "picked by OS" : "set by you"}</div></td>
                    <td className="py-2.5 pr-4 text-xs text-ink-500">{fmtDate(d.starts_at)} to {fmtDate(d.ends_at)}</td>
                    <td className="py-2.5 pr-4 text-right font-mono">{money(d.deal_price, d.currency)} <s className="text-xs text-ink-400">{money(d.compare_price, d.currency)}</s></td>
                    <td className="py-2.5 pr-4 text-right font-mono">{d.sold}{d.quantity != null ? ` / ${d.quantity}` : ""}</td>
                    <td className="py-2.5 pr-4"><Pill tone={d.status === "scheduled" ? "info" : "muted"}>{d.status}</Pill></td>
                    <td className="py-2.5 pr-5 text-right">{manage && d.status === "scheduled" && <button type="button" className="text-xs font-medium text-rose-700 hover:underline" onClick={() => call(`/promotions/deals/${d.id}/end`, {}, "Deal cancelled.")}>Cancel</button>}</td>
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

function BundlesTab({ manage, onError, onNotice }: { manage: boolean; onError: (s: string) => void; onNotice: (s: string) => void }) {
  const [rows, setRows] = useState<BundleRow[] | null>(null);
  const [ideas, setIdeas] = useState<Idea[] | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [items, setItems] = useState<Opt[]>([]);
  const [ids, setIds] = useState<string[]>([]);
  const [disc, setDisc] = useState("15");
  const [part, setPart] = useState("5");
  const [check, setCheck] = useState<Check | null>(null);
  const [source, setSource] = useState<"manual" | "suggested">("manual");
  const [cats, setCats] = useState<Cat[]>([]);
  const [allCats, setAllCats] = useState<Cat[]>([]);
  const [catQ, setCatQ] = useState("");

  const load = useCallback(async () => {
    try {
      const [b, i, c] = await Promise.all([api<BundleRow[]>("/promotions/bundles"), api<Idea[]>("/promotions/bundles/suggestions"), api<Cat[]>("/promotions/categories")]);
      setRows(b);
      setIdeas(i);
      setAllCats(c);
    } catch (e) {
      onError(e instanceof ApiError ? e.message : "Could not load bundles.");
    }
  }, [onError]);
  useEffect(() => {
    void load();
  }, [load]);

  const variantIds = useMemo(() => (items.length ? items.map((i) => i.variant_id) : ids), [items, ids]);
  useEffect(() => {
    if (variantIds.length === 0) {
      setCheck(null);
      return;
    }
    const t = setTimeout(() => {
      api<Check>("/promotions/bundles/check", { method: "POST", json: { variant_ids: variantIds, discount_pct: Number(disc) || 0, partial_pct: Number(part) || 0 } })
        .then((c) => {
          setCheck(c);
          if (!items.length && c.items.length) setItems(c.items);
        })
        .catch(() => setCheck(null));
    }, 250);
    return () => clearTimeout(t);
  }, [variantIds, disc, part, items.length]);

  function reset() {
    setEditing(null);
    setName("");
    setItems([]);
    setIds([]);
    setDisc("15");
    setPart("5");
    setSource("manual");
    setCats([]);
  }

  async function save(status: string) {
    const body = { name: name || items.map((i) => i.title).join(" + ").slice(0, 160), variant_ids: variantIds, discount_pct: Number(disc), partial_pct: Number(part), status, source, categories: cats.map(({ slug, name }) => ({ slug, name })) };
    try {
      await api(editing ? `/promotions/bundles/${editing}` : "/promotions/bundles", { method: editing ? "PUT" : "POST", json: body });
      onNotice(status === "active" ? "Bundle saved and shown on the product pages." : "Bundle saved as a draft.");
      reset();
      await load();
    } catch (e) {
      onError(e instanceof ApiError ? e.message : "Could not save the bundle.");
    }
  }

  async function setStatus(b: BundleRow, status: string) {
    try {
      await api(`/promotions/bundles/${b.id}`, { method: "PUT", json: { name: b.name, variant_ids: b.items.map((i) => i.variant_id), discount_pct: Number(b.discount_pct), partial_pct: Number(b.partial_pct), status, source: b.source, categories: b.categories ?? [] } });
      await load();
    } catch (e) {
      onError(e instanceof ApiError ? e.message : "Could not change the bundle.");
    }
  }

  const cur = check?.currency ?? "EUR";
  return (
    <div className="space-y-6">
      {manage && (
        <Card title={editing ? "Edit bundle" : "Make a bundle"} aside={editing || items.length ? <button type="button" className="text-xs font-medium text-ink-500 hover:text-ink-900" onClick={reset}>Clear</button> : undefined}>
          <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
            <div className="space-y-4">
              <Field label="Name shown on the product page" value={name} onChange={(e) => setName(e.target.value)} placeholder="Exclusive bundle" maxLength={160} />
              <div>
                <span className="mb-1 block text-xs font-semibold text-ink-700">Items ({items.length} of 4)</span>
                {items.length > 0 && (
                  <ul className="mb-3 space-y-2">
                    {items.map((o) => (
                      <li key={o.variant_id} className="flex items-center gap-3 rounded-lg border border-ink-100 px-3 py-2 text-sm">
                        <span className="min-w-0 flex-1 truncate">{optName(o)}</span>
                        <span className="font-mono text-xs text-ink-500">{money(o.price, o.currency)}</span>
                        <button type="button" aria-label={`Remove ${o.title}`} className="text-xs text-rose-700 hover:underline" onClick={() => setItems(items.filter((x) => x.variant_id !== o.variant_id))}>Remove</button>
                      </li>
                    ))}
                  </ul>
                )}
                {items.length < 4 && <OptionSearch exclude={items.map((i) => i.variant_id)} onPick={(o) => { setIds([]); setItems([...items, o]); }} />}
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Discount with every item (%)" type="number" min="1" max="90" step="0.5" value={disc} onChange={(e) => setDisc(e.target.value)} hint={check ? `Most allowed: ${check.max_discount}%` : undefined} />
                <Field label="Discount with 2 or more (%)" type="number" min="0" max="90" step="0.5" value={part} onChange={(e) => setPart(e.target.value)} hint="0 = only the full set gets a discount" />
              </div>
              <div>
                <span className="mb-1 block text-xs font-semibold text-ink-700">Also show on these categories</span>
                <p className="mb-2 text-xs text-ink-500">The bundle always shows on its own items&apos; pages. Pick categories to show it on every product in them too (subcategories included).</p>
                {cats.length > 0 && (
                  <div className="mb-2 flex flex-wrap gap-2">
                    {cats.map((c) => (
                      <span key={c.slug} className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-3 py-1 text-xs font-medium text-brand-800">
                        {c.path || c.name}
                        <button type="button" aria-label={`Remove ${c.name}`} className="ml-1 text-brand-700 hover:text-rose-700" onClick={() => setCats(cats.filter((x) => x.slug !== c.slug))}>&times;</button>
                      </span>
                    ))}
                  </div>
                )}
                <Field label="Find a category" value={catQ} onChange={(e) => setCatQ(e.target.value)} placeholder="Game Keys" />
                {catQ.trim().length > 0 && (
                  <ul className="mt-2 max-h-48 divide-y divide-ink-100 overflow-y-auto rounded-lg border border-ink-100">
                    {allCats.filter((c) => !cats.some((x) => x.slug === c.slug) && (c.path || c.name).toLowerCase().includes(catQ.trim().toLowerCase())).slice(0, 20).map((c) => (
                      <li key={c.slug}><button type="button" className="w-full px-3 py-2 text-left text-sm hover:bg-ink-50" onClick={() => { setCats([...cats, c]); setCatQ(""); }}>{c.path || c.name}</button></li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
            <div className="rounded-lg bg-ink-50 p-4 text-sm">
              {!check ? <p className="text-ink-500">Add 2 to 4 in-stock items to see the bundle price and profit.</p> : (
                <dl className="space-y-2">
                  <div className="flex justify-between"><dt className="text-ink-500">Bought separately</dt><dd className="font-mono">{money(check.total, cur)}</dd></div>
                  <div className="flex justify-between"><dt className="text-ink-500">Bundle price</dt><dd className="font-mono text-lg font-semibold">{money(check.price, cur)}</dd></div>
                  <div className="flex justify-between"><dt className="text-ink-500">Lowest allowed (floors)</dt><dd className="font-mono">{money(check.floor, cur)}</dd></div>
                  <div className="flex justify-between"><dt className="text-ink-500">Supplier cost</dt><dd className="font-mono">{money(check.cost, cur)}</dd></div>
                  <div className="flex justify-between border-t border-ink-200 pt-2"><dt className="text-ink-500">Profit before fees</dt><dd className={cx("font-mono font-semibold", Number(check.profit) < 0 ? "text-rose-600" : "text-emerald-700")}>{money(check.profit, cur)}</dd></div>
                  {check.problems.length > 0 && <div className="pt-2"><Notice tone="bad">{check.problems.join(" ")}</Notice></div>}
                </dl>
              )}
              <div className="mt-4 flex flex-wrap gap-2">
                <Button onClick={() => save("active")} disabled={!check?.ok}>Save and show</Button>
                <Button variant="ghost" onClick={() => save("draft")} disabled={variantIds.length < 2}>Save as draft</Button>
              </div>
            </div>
          </div>
        </Card>
      )}

      <Card title="Suggested by OS">
        {!ideas ? <div className="h-20 animate-pulse rounded-lg bg-ink-50" /> : ideas.length === 0 ? (
          <p className="text-sm text-ink-500">No suggestions right now. They come from products bought in the same order and games with their DLC.</p>
        ) : (
          <ul className="divide-y divide-ink-100">
            {ideas.map((i) => (
              <li key={i.variant_ids.join()} className="flex flex-wrap items-center gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium text-ink-900">{i.names.join(" + ")}</div>
                  <div className="text-xs text-ink-500">{i.why} · together {i.total} · up to {i.max_discount}% off</div>
                </div>
                {manage && <Button variant="ghost" onClick={() => { reset(); setSource("suggested"); setIds(i.variant_ids); window.scrollTo({ top: 0, behavior: "smooth" }); }}>Use</Button>}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title="Bundles">
        {!rows ? <div className="h-24 animate-pulse rounded-lg bg-ink-50" /> : rows.length === 0 ? (
          <Empty title="No bundles yet">Make one above or use a suggestion.</Empty>
        ) : (
          <ul className="divide-y divide-ink-100">
            {rows.map((b) => (
              <li key={b.id} className="flex flex-wrap items-center gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2"><span className="font-medium text-ink-900">{b.name}</span><Pill tone={b.status === "active" ? "ok" : "muted"}>{b.status}</Pill>{!b.check.ok && b.status === "active" && <Pill tone="warn">needs a look</Pill>}</div>
                  <div className="mt-0.5 truncate text-xs text-ink-500">{b.check.items.map(optName).join(" + ")}</div>
                  {b.categories && b.categories.length > 0 && <div className="mt-0.5 text-xs text-ink-500">Also on: {b.categories.map((c) => c.name).join(", ")}</div>}
                  <div className="mt-0.5 text-xs text-ink-500">{Number(b.discount_pct)}% off ({Number(b.partial_pct)}% for 2+) · {money(b.check.price, b.check.currency)} instead of {money(b.check.total, b.check.currency)} · profit {money(b.check.profit, b.check.currency)} · sold {b.sold}</div>
                  {!b.check.ok && <div className="mt-0.5 text-xs text-amber-700">{b.check.problems.join(" ")}</div>}
                </div>
                {manage && (
                  <div className="flex gap-2">
                    <Button variant="ghost" onClick={() => setStatus(b, b.status === "active" ? "paused" : "active")}>{b.status === "active" ? "Pause" : "Show"}</Button>
                    <Button variant="ghost" onClick={() => { setEditing(b.id); setName(b.name); setItems(b.check.items); setDisc(String(Number(b.discount_pct))); setPart(String(Number(b.partial_pct))); setSource(b.source as "manual" | "suggested"); setCats(b.categories ?? []); window.scrollTo({ top: 0, behavior: "smooth" }); }}>Edit</Button>
                    <Button variant="ghost" onClick={async () => { if (!window.confirm(`Delete "${b.name}"?`)) return; await api(`/promotions/bundles/${b.id}`, { method: "DELETE" }).catch(() => undefined); await load(); }}>Delete</Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

export default function PromotionsPage() {
  const { can } = useSession();
  const manage = can("pricing:manage");
  const [tab, setTab] = useState<"deals" | "bundles">(() =>
    typeof window !== "undefined" && new URLSearchParams(window.location.search).get("tab") === "bundles" ? "bundles" : "deals",
  );
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const onError = useCallback((s: string) => { setNotice(null); setError(s); }, []);
  const onNotice = useCallback((s: string) => { setError(null); setNotice(s); }, []);

  function go(t: "deals" | "bundles") {
    setTab(t);
    setError(null);
    setNotice(null);
    window.history.replaceState(null, "", t === "bundles" ? "?tab=bundles" : "?");
  }

  return (
    <>
      <PageHeader
        title="Promotions"
        description="The daily deal shown in the store's cart, and bundles shown on product pages. Nothing is ever sold below an option's floor price (supplier cost plus minimum profit)."
      />
      <div className="mb-6 flex gap-1 border-b border-ink-100" role="tablist">
        {(["deals", "bundles"] as const).map((t) => (
          <button key={t} type="button" role="tab" aria-selected={tab === t} onClick={() => go(t)}
            className={cx("-mb-px border-b-2 px-4 py-2 text-sm font-medium", tab === t ? "border-brand-600 text-brand-700" : "border-transparent text-ink-500 hover:text-ink-900")}>
            {t === "deals" ? "Daily deal" : "Bundles"}
          </button>
        ))}
      </div>
      {error && <div className="mb-4"><Notice tone="bad">{error}</Notice></div>}
      {notice && <div className="mb-4"><Notice tone="ok">{notice}</Notice></div>}
      {tab === "deals" ? <DealsTab manage={manage} onError={onError} onNotice={onNotice} /> : <BundlesTab manage={manage} onError={onError} onNotice={onNotice} />}
    </>
  );
}
