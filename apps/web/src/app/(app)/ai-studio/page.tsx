"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { MediaPanel } from "@/components/media-panel";
import { PublishingPanel } from "@/components/publishing-panel";
import { Button, Card, Empty, Notice, PageHeader, Pill, Stat, cx, fmtDate } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useSession } from "@/lib/session";

type Provider = "openai" | "omniroute" | "gemini";
type Settings = {
  provider: Provider;
  base_url: string;
  json_mode: "auto" | "schema" | "json_object";
  model: string;
  temperature: number;
  send_temperature: boolean;
  max_output_tokens: number;
  batch_size: number;
  concurrency: number;
  max_retries: number;
  language: string;
  locale: string;
  brand_voice: string;
  seo_requirements: string;
  pricing: Record<string, { input_per_million: number; output_per_million: number }>;
  cooldown_until?: string | null;
  cooldown_reason?: string | null;
};
type Overview = {
  paused: boolean;
  key: { provider: Provider; label: string; configured: boolean; status: string; last_error: string | null };
  settings: Settings;
  prompt_version: number;
  jobs: Record<string, number>;
  eligible_products: number;
  awaiting_review: number;
};
type Job = {
  id: string;
  product_id: string | null;
  product_title: string | null;
  task: string;
  status: string;
  outcome: string | null;
  attempts: number;
  model: string | null;
  token_usage: { input?: number; output?: number };
  estimated_cost: string;
  error_message: string | null;
  created_at: string;
  completed_at: string | null;
};
type Costs = {
  days: number;
  rows: { model: string | null; jobs: number; products: number; input_tokens: number; output_tokens: number; cost: string }[];
  total_cost: string;
  products: number;
  cost_per_product: string;
  failed_requests: number;
};
type Prompt = { id: string; version: number; system_prompt: string; user_template: string; is_active: boolean; notes: string | null; created_at: string };

const TAB_KEYS = ["queue", "media", "publishing", "costs", "settings", "prompts"] as const;
type Tab = (typeof TAB_KEYS)[number];
const TAB_LABELS: Record<Tab, string> = { queue: "AI log", media: "Media", publishing: "Publishing", costs: "Costs", settings: "Settings", prompts: "Prompts" };

const usd = (v: string | number) => `$${Number(v).toFixed(Number(v) < 1 ? 4 : 2)}`;
const STATUS_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  queued: "info", running: "info", paused: "warn", completed: "ok", failed: "bad", cancelled: "muted",
};

export default function AiStudioPage() {
  const { can } = useSession();
  const [ov, setOv] = useState<Overview | null>(null);
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [costs, setCosts] = useState<Costs | null>(null);
  const [filter, setFilter] = useState("");
  const [tab, setTab] = useState<Tab>(() => {
    const t = typeof window === "undefined" ? "" : new URLSearchParams(window.location.search).get("tab");
    return TAB_KEYS.find((k) => k === t) ?? "queue";
  });
  const [count, setCount] = useState(50);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);

  const load = useCallback(async () => {
    try {
      const [o, j] = await Promise.all([
        api<Overview>("/ai/overview"),
        api<Job[]>(`/ai/jobs?limit=100${filter ? `&status=${filter}` : ""}`),
      ]);
      setOv(o);
      setJobs(j);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load AI Studio.");
    }
  }, [filter]);

  useEffect(() => {
    void load();
    const active = (ov?.jobs.queued ?? 0) + (ov?.jobs.running ?? 0) > 0;
    const t = setInterval(load, active ? 4000 : 20000);
    return () => clearInterval(t);
  }, [load, ov?.jobs.queued, ov?.jobs.running]);

  useEffect(() => {
    if (tab === "costs") api<Costs>("/ai/costs?days=30").then(setCosts).catch(() => undefined);
  }, [tab]);

  useEffect(() => {
    if (ov) setCount(ov.settings.batch_size);
  }, [ov?.settings.batch_size]); // eslint-disable-line react-hooks/exhaustive-deps

  async function removeJob(j: Job) {
    if (!window.confirm(`Remove ${j.product_title ?? "this product"} from the AI queue?`)) return;
    await act(async () => {
      await api(`/ai/jobs/${j.id}/cancel`, { method: "POST" });
      return `${j.product_title ?? "The product"} was removed from the queue.`;
    });
  }

  async function holdJob(j: Job, hold: boolean) {
    await act(async () => {
      await api(`/ai/jobs/${j.id}/${hold ? "pause" : "resume"}`, { method: "POST" });
      return `${j.product_title ?? "The product"} was ${hold ? "paused" : "resumed"}.`;
    });
  }

  async function bulk(action: "remove" | "run" | "queue") {
    const words = { remove: "Remove", run: "Run now", queue: "Queue again" }[action];
    if (action === "remove" && !window.confirm(`Remove ${picked.length} products from the AI queue?`)) return;
    await act(async () => {
      const r = await api<{ done: number; skipped: number }>("/ai/jobs/bulk", { method: "POST", json: { job_ids: picked, action } });
      setPicked([]);
      return `${words}: ${r.done} done${r.skipped ? `, ${r.skipped} skipped (not possible in their current state)` : ""}.`;
    });
  }

  async function act(fn: () => Promise<string>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await fn());
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That did not work.");
    } finally {
      setBusy(false);
    }
  }

  function go(t: Tab) {
    setTab(t);
    setError(null);
    setNotice(null);
    window.history.replaceState(null, "", t === "queue" ? window.location.pathname : `?tab=${t}`);
  }

  const aiTab = tab !== "media" && tab !== "publishing";
  const write = can("content:write");
  const ready = ov?.key.configured;

  return (
    <>
      <PageHeader
        title="AI Studio"
        description="Generates OMGGamer product copy from supplier facts with the AI provider chosen in Settings (OpenAI, Google AI Studio, or free models through OmniRoute). Original supplier data is never changed, and every result waits for approval."
        actions={ov && <Pill tone={ov.paused ? "warn" : ov.key.status === "connected" ? "ok" : "muted"}>{ov.paused ? "Paused" : ov.key.configured ? `${ov.key.label} · ${ov.settings.model}` : `No ${ov.key.label} key`}</Pill>}
      />
      <div className="mb-5 flex gap-1 overflow-x-auto border-b border-ink-100" role="tablist">
        {TAB_KEYS.filter((t) => can("ai:manage") || (t !== "settings" && t !== "prompts")).map((t) => (
          <button
            key={t}
            type="button"
            role="tab"
            aria-selected={tab === t}
            onClick={() => go(t)}
            className={cx("whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium", tab === t ? "border-brand-600 text-brand-700" : "border-transparent text-ink-500 hover:text-ink-900")}
          >
            {TAB_LABELS[t]}
          </button>
        ))}
      </div>
      {tab === "media" && <MediaPanel />}
      {tab === "publishing" && <PublishingPanel />}

      {aiTab && (
        <>
      {error && <div className="mb-4"><Notice tone="bad">{error}</Notice></div>}
      {ov?.settings.cooldown_until && new Date(ov.settings.cooldown_until) > new Date() && (
        <div className="mb-4">
          <Notice tone="info">
            Waiting for the AI provider until {new Date(ov.settings.cooldown_until).toLocaleString()}: its free quota is used up or it stopped answering.
            Queued products stay in line and continue automatically. To go faster, add another free provider to the combo in OmniRoute.
            {ov.settings.cooldown_reason ? <span className="mt-1 block text-xs opacity-80">{ov.settings.cooldown_reason}</span> : null}
          </Notice>
        </div>
      )}
      {notice && <div className="mb-4"><Notice tone="ok">{notice}</Notice></div>}
      {ov && !ready && (
        <div className="mb-4">
          <Notice>Add the {ov.key.label} API key under <Link className="font-semibold underline" href="/settings/credentials">Settings → API credentials</Link>.</Notice>
        </div>
      )}

      <div className="mb-6 grid grid-cols-2 gap-x-6 gap-y-5 rounded-xl border border-ink-100 bg-white p-5 shadow-sm sm:grid-cols-3 lg:grid-cols-6">
        <Stat label="Without AI content" value={ov ? ov.eligible_products.toLocaleString() : "—"} hint="eligible products" />
        <Stat label="Queued" value={ov ? (ov.jobs.queued ?? 0) + (ov.jobs.running ?? 0) : "—"} hint={ov?.jobs.running ? `${ov.jobs.running} running` : undefined} />
        <Stat label="Paused" value={ov?.jobs.paused ?? 0} tone={ov?.jobs.paused ? "warn" : undefined} />
        <Stat label="Completed" value={ov ? (ov.jobs.completed ?? 0).toLocaleString() : "—"} />
        <Stat label="Failed" value={ov?.jobs.failed ?? 0} tone={ov?.jobs.failed ? "bad" : undefined} />
        <Stat label="Awaiting review" value={ov ? ov.awaiting_review.toLocaleString() : "—"} hint={<Link className="underline" href="/catalogue?ai_status=pending_review">Review</Link>} />
      </div>

      {write && ov && (
        <Card title="Generation" className="mb-6">
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-xs font-semibold text-ink-700">
              Products
              <input
                type="number"
                min={1}
                max={5000}
                value={count}
                onChange={(e) => setCount(Number(e.target.value))}
                className="mt-1 block h-9 w-28 rounded-md border border-ink-200 px-2 text-sm"
              />
            </label>
            <Button
              disabled={busy || !ready || ov.eligible_products === 0}
              onClick={() =>
                act(async () => {
                  const r = await api<{ queued: number }>("/ai/generate", { method: "POST", json: { scope: "eligible", limit: count } });
                  return `${r.queued} products queued for AI content.`;
                })
              }
            >
              Start generation
            </Button>
            {ov.paused ? (
              <Button variant="ghost" disabled={busy} onClick={() => act(async () => { const r = await api<{ requeued: number }>("/ai/resume", { method: "POST" }); return `Resumed; ${r.requeued} jobs back in the queue.`; })}>
                Resume
              </Button>
            ) : (
              <Button variant="ghost" disabled={busy} onClick={() => act(async () => { await api("/ai/pause", { method: "POST" }); return "Paused. Running requests finish; queued jobs wait."; })}>
                Pause
              </Button>
            )}
            {(ov.jobs.failed ?? 0) > 0 && (
              <Button variant="ghost" disabled={busy} onClick={() => act(async () => { const r = await api<{ queued: number }>("/ai/jobs/retry-failed", { method: "POST" }); return `${r.queued} failed jobs queued again.`; })}>
                Retry failed ({ov.jobs.failed})
              </Button>
            )}
          </div>
          <p className="mt-3 text-xs text-ink-500">
            Picks products without AI content, newest first. To regenerate specific products, select them in the Catalogue and use “Regenerate”. Products whose supplier facts have not changed are skipped automatically.
          </p>
          {ov && (
            <p className="mt-2 text-xs font-medium text-ink-700">
              Jobs use {PROVIDERS[ov.settings.provider]?.label ?? ov.settings.provider} · {ov.settings.model}. Change it under Settings.
            </p>
          )}
        </Card>
      )}

        </>
      )}

      {tab === "queue" && (
        <Card
          title="AI jobs"
          aside={
            <select className="h-8 rounded-md border border-ink-200 bg-white px-2 text-sm" value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter by status">
              <option value="">All</option>
              {["queued", "running", "paused", "completed", "failed", "cancelled"].map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          }
        >
          {write && picked.length > 0 && (
            <div className="mb-4 flex flex-wrap items-center gap-2 rounded-lg bg-brand-50 px-3 py-2 text-sm">
              <span className="font-medium text-brand-800">{picked.length} selected</span>
              <Button variant="ghost" disabled={busy} onClick={() => bulk("run")}>Run now</Button>
              <Button variant="ghost" disabled={busy} onClick={() => bulk("queue")}>Queue again</Button>
              <Button variant="danger" disabled={busy} onClick={() => bulk("remove")}>Remove from queue</Button>
              <button type="button" className="ml-auto text-xs font-medium text-ink-500 hover:text-ink-900" onClick={() => setPicked([])}>Clear</button>
            </div>
          )}
          {!jobs ? <div className="h-32 animate-pulse rounded-lg bg-ink-50" /> : jobs.length === 0 ? <Empty title="No AI jobs yet" /> : (
            <div className="-mx-5 overflow-x-auto">
              <table className="w-full min-w-[820px] text-sm">
                <thead>
                  <tr className="border-b border-ink-100 text-left text-xs font-semibold uppercase tracking-wide text-ink-500">
                    {write && <th className="w-10 pl-5 py-2"><input type="checkbox" aria-label="Select all jobs" checked={picked.length > 0 && picked.length === jobs.length} onChange={(e) => setPicked(e.target.checked ? jobs.map((j) => j.id) : [])} /></th>}
                    <th className="px-5 py-2">Product</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Result</th>
                    <th className="px-3 py-2 text-right">Tokens</th><th className="px-3 py-2 text-right">Cost</th><th className="px-3 py-2">When</th><th className="px-5 py-2"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink-100">
                  {jobs.map((j) => (
                    <tr key={j.id} className={cx(picked.includes(j.id) && "bg-brand-50/40")}>
                      {write && <td className="pl-5 py-2"><input type="checkbox" aria-label={`Select ${j.product_title ?? "job"}`} checked={picked.includes(j.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, j.id] : picked.filter((x) => x !== j.id))} /></td>}
                      <td className="px-5 py-2">
                        {j.product_id ? <Link className="font-medium text-ink-900 hover:text-brand-700" href={`/catalogue/${j.product_id}`}>{j.product_title ?? j.product_id}</Link> : "—"}
                        <div className="text-xs text-ink-500">{j.task === "regenerate" ? "Regenerate" : "Generate"} · attempt {j.attempts}</div>
                        {j.error_message && <div className="max-w-md truncate text-xs text-rose-700" title={j.error_message}>{j.error_message}</div>}
                      </td>
                      <td className="px-3 py-2"><Pill tone={STATUS_TONE[j.status] ?? "muted"}>{j.status}</Pill></td>
                      <td className="px-3 py-2 text-ink-700">{j.outcome?.replace(/_/g, " ") ?? "—"}</td>
                      <td className="px-3 py-2 text-right font-mono text-xs">{j.token_usage.input ? `${j.token_usage.input} / ${j.token_usage.output}` : "—"}</td>
                      <td className="px-3 py-2 text-right font-mono text-xs">{Number(j.estimated_cost) ? usd(j.estimated_cost) : "—"}</td>
                      <td className="px-3 py-2 text-xs text-ink-500">{fmtDate(j.completed_at ?? j.created_at)}</td>
                      <td className="px-5 py-2 text-right">
                        {can("content:write") && ["queued", "paused"].includes(j.status) && (
                          <button
                            type="button"
                            onClick={() => holdJob(j, j.status === "queued")}
                            className="mr-3 text-xs font-medium text-brand-700 hover:underline"
                            aria-label={`${j.status === "queued" ? "Pause" : "Resume"} ${j.product_title ?? "this product"}`}
                          >
                            {j.status === "queued" ? "Pause" : "Resume"}
                          </button>
                        )}
                        {can("content:write") && ["queued", "paused", "failed"].includes(j.status) && (
                          <button
                            type="button"
                            onClick={() => removeJob(j)}
                            className="text-xs font-medium text-rose-700 hover:underline"
                            aria-label={`Remove ${j.product_title ?? "this product"} from the queue`}
                          >
                            Remove
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {tab === "costs" && (
        <Card title="Last 30 days">
          {!costs ? <div className="h-24 animate-pulse rounded-lg bg-ink-50" /> : (
            <>
              <div className="mb-5 grid grid-cols-2 gap-5 sm:grid-cols-4">
                <Stat label="Total cost" value={usd(costs.total_cost)} />
                <Stat label="Products" value={costs.products.toLocaleString()} />
                <Stat label="Per product" value={usd(costs.cost_per_product)} />
                <Stat label="Failed requests" value={costs.failed_requests} tone={costs.failed_requests ? "warn" : undefined} />
              </div>
              {costs.rows.length === 0 ? <Empty title="No AI usage yet" /> : (
                <table className="w-full text-sm">
                  <thead><tr className="border-b border-ink-100 text-left text-xs font-semibold uppercase text-ink-500"><th className="py-2">Model</th><th className="py-2 text-right">Jobs</th><th className="py-2 text-right">Input tokens</th><th className="py-2 text-right">Output tokens</th><th className="py-2 text-right">Cost</th></tr></thead>
                  <tbody className="divide-y divide-ink-100">
                    {costs.rows.map((r) => (
                      <tr key={r.model}><td className="py-2">{r.model}</td><td className="py-2 text-right font-mono">{r.jobs}</td><td className="py-2 text-right font-mono">{r.input_tokens.toLocaleString()}</td><td className="py-2 text-right font-mono">{r.output_tokens.toLocaleString()}</td><td className="py-2 text-right font-mono">{usd(r.cost)}</td></tr>
                    ))}
                  </tbody>
                </table>
              )}
              <p className="mt-3 text-xs text-ink-500">Costs use the per-model prices in Settings. Check them against your provider&apos;s price list (free models through OmniRoute cost 0).</p>
            </>
          )}
        </Card>
      )}

      {tab === "settings" && ov && <SettingsForm initial={ov.settings} onSaved={load} />}
      {tab === "prompts" && <Prompts />}
    </>
  );
}

const PROVIDERS: Record<Provider, { label: string; base_url: string; model: string; modelHint: string }> = {
  openai: { label: "OpenAI", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini", modelHint: "An OpenAI model name, e.g. gpt-4o-mini." },
  omniroute: {
    label: "OmniRoute (free models)",
    base_url: "https://omniroute.1wp.site/v1",
    model: "free-stack",
    modelHint: "A combo name from OmniRoute → Combos (free-stack falls back between its Gemini models), or one model such as gemini/gemini-3.8-flash.",
  },
  gemini: {
    label: "Google AI Studio (Gemini)",
    base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
    model: "gemini-3.8-flash",
    modelHint: "Tested: gemini-3.8-flash (recommended), gemini-3.5-flash, gemini-3.1-pro-preview for the best writing, gemini-3.5-flash-lite for the fastest and cheapest. Gemini 2.5 models are closed to new keys. Gemini thinks before answering, which counts toward Max output tokens: keep it at 8000 or more.",
  },
};

function SettingsForm({ initial, onSaved }: { initial: Settings; onSaved: () => Promise<void> }) {
  const [s, setS] = useState(initial);
  const price = s.pricing[s.model] ?? { input_per_million: 0, output_per_million: 0 };
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  // Models the saved key for the chosen provider can use; null while loading.
  const [models, setModels] = useState<{ list: string[]; recommended?: string; message: string | null } | null>(null);
  const [customModel, setCustomModel] = useState(false);
  useEffect(() => {
    let live = true;
    setModels(null);
    api<{ models: string[]; recommended?: string; message: string | null }>(`/ai/models?provider=${s.provider}`)
      .then((r) => live && setModels({ list: r.models, recommended: r.recommended, message: r.message }))
      .catch(() => live && setModels({ list: [], message: "Could not load the model list." }));
    return () => {
      live = false;
    };
  }, [s.provider]);

  async function save(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    try {
      await api("/ai/settings", { method: "PUT", json: s });
      setMsg({ tone: "ok", text: "Settings saved. They apply to the next job." });
      await onSaved();
    } catch (err) {
      setMsg({ tone: "bad", text: err instanceof ApiError ? err.message : "Could not save." });
    }
  }

  const num = (k: keyof Settings, label: string, step = 1, min = 0, max?: number) => (
    <label className="block text-xs font-semibold text-ink-700">
      {label}
      <input type="number" step={step} min={min} max={max} value={s[k] as number} onChange={(e) => setS({ ...s, [k]: Number(e.target.value) })} className="mt-1 h-9 w-full rounded-md border border-ink-200 px-2 text-sm font-normal" />
    </label>
  );

  return (
    <Card title="AI settings">
      <form onSubmit={save} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <label className="block text-xs font-semibold text-ink-700">
          Provider
          <select
            value={s.provider}
            onChange={(e) => {
              const provider = e.target.value as Provider;
              setS({
                ...s,
                provider,
                base_url: "",
                model: PROVIDERS[provider].model,
                max_output_tokens: provider === "gemini" ? Math.max(s.max_output_tokens, 8000) : s.max_output_tokens,
              });
            }}
            className="mt-1 h-9 w-full rounded-md border border-ink-200 bg-white px-2 text-sm font-normal"
          >
            {(Object.keys(PROVIDERS) as Provider[]).map((k) => <option key={k} value={k}>{PROVIDERS[k].label}</option>)}
          </select>
        </label>
        <label className="block text-xs font-semibold text-ink-700">
          Model
          {models && models.list.length > 0 && !customModel ? (
            <select
              value={s.model}
              onChange={(e) => {
                if (e.target.value === "__other") {
                  setCustomModel(true);
                  return;
                }
                setS({ ...s, model: e.target.value });
              }}
              className="mt-1 h-9 w-full rounded-md border border-ink-200 bg-white px-2 text-sm font-normal"
            >
              {!models.list.includes(s.model) && s.model && <option value={s.model}>{s.model} (not in the list)</option>}
              {models.list.map((m) => (
                <option key={m} value={m}>{m === models.recommended ? `${m} (recommended)` : m}</option>
              ))}
              <option value="__other">Other: type a model id…</option>
            </select>
          ) : (
            <input value={s.model} onChange={(e) => setS({ ...s, model: e.target.value })} className="mt-1 h-9 w-full rounded-md border border-ink-200 px-2 text-sm font-normal" />
          )}
          <span className="mt-1 block font-normal text-ink-500">
            {models === null
              ? "Loading the models your key can use…"
              : models.list.length > 0
                ? `${models.list.length} models available with your key. `
                : models.message
                  ? `${models.message} `
                  : ""}
            {customModel && models && models.list.length > 0 && (
              <button type="button" className="mr-1 text-brand-700 hover:underline" onClick={() => setCustomModel(false)}>Back to the list.</button>
            )}
            {PROVIDERS[s.provider].modelHint}
          </span>
        </label>
        <label className="block text-xs font-semibold text-ink-700">
          API address
          <input value={s.base_url} placeholder={PROVIDERS[s.provider].base_url} onChange={(e) => setS({ ...s, base_url: e.target.value.trim() })} className="mt-1 h-9 w-full rounded-md border border-ink-200 px-2 text-sm font-normal" />
          <span className="mt-1 block font-normal text-ink-500">Leave empty for the standard address.</span>
        </label>
        <label className="block text-xs font-semibold text-ink-700">
          Output format
          <select value={s.json_mode} onChange={(e) => setS({ ...s, json_mode: e.target.value as Settings["json_mode"] })} className="mt-1 h-9 w-full rounded-md border border-ink-200 bg-white px-2 text-sm font-normal">
            <option value="auto">Automatic (recommended)</option>
            <option value="schema">Strict JSON schema</option>
            <option value="json_object">Plain JSON (for models without schema support)</option>
          </select>
        </label>
        {num("temperature", "Temperature", 0.1, 0, 2)}
        <label className="flex items-end gap-2 pb-2 text-sm text-ink-700">
          <input type="checkbox" checked={s.send_temperature} onChange={(e) => setS({ ...s, send_temperature: e.target.checked })} /> Send temperature
        </label>
        {num("max_output_tokens", "Max output tokens", 100, 200, 16000)}
        {num("batch_size", "Batch size", 1, 1, 5000)}
        {num("concurrency", "Parallel requests", 1, 1, 20)}
        {num("max_retries", "Retry limit", 1, 1, 10)}
        <label className="block text-xs font-semibold text-ink-700">
          Language
          <input value={s.language} onChange={(e) => setS({ ...s, language: e.target.value })} className="mt-1 h-9 w-full rounded-md border border-ink-200 px-2 text-sm font-normal" />
        </label>
        <label className="block text-xs font-semibold text-ink-700">
          Locale code
          <input value={s.locale} onChange={(e) => setS({ ...s, locale: e.target.value })} className="mt-1 h-9 w-full rounded-md border border-ink-200 px-2 text-sm font-normal" />
        </label>
        <label className="block text-xs font-semibold text-ink-700">
          Input $ / 1M tokens
          <input type="number" step="0.01" min={0} value={price.input_per_million} onChange={(e) => setS({ ...s, pricing: { ...s.pricing, [s.model]: { ...price, input_per_million: Number(e.target.value) } } })} className="mt-1 h-9 w-full rounded-md border border-ink-200 px-2 text-sm font-normal" />
        </label>
        <label className="block text-xs font-semibold text-ink-700">
          Output $ / 1M tokens
          <input type="number" step="0.01" min={0} value={price.output_per_million} onChange={(e) => setS({ ...s, pricing: { ...s.pricing, [s.model]: { ...price, output_per_million: Number(e.target.value) } } })} className="mt-1 h-9 w-full rounded-md border border-ink-200 px-2 text-sm font-normal" />
        </label>
        <label className="block text-xs font-semibold text-ink-700 sm:col-span-2">
          Brand voice
          <textarea rows={4} value={s.brand_voice} onChange={(e) => setS({ ...s, brand_voice: e.target.value })} className="mt-1 w-full rounded-md border border-ink-200 p-2 text-sm font-normal" />
        </label>
        <label className="block text-xs font-semibold text-ink-700 sm:col-span-2">
          SEO requirements
          <textarea rows={4} value={s.seo_requirements} onChange={(e) => setS({ ...s, seo_requirements: e.target.value })} className="mt-1 w-full rounded-md border border-ink-200 p-2 text-sm font-normal" />
        </label>
        <div className="sm:col-span-2 lg:col-span-4"><Button type="submit">Save settings</Button></div>
      </form>
      {msg && <div className="mt-4"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
    </Card>
  );
}

function Prompts() {
  const [list, setList] = useState<Prompt[] | null>(null);
  const [draft, setDraft] = useState<{ system_prompt: string; user_template: string; notes: string } | null>(null);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const load = useCallback(async () => {
    const l = await api<Prompt[]>("/ai/prompts");
    setList(l);
    const a = l.find((p) => p.is_active);
    if (a) setDraft((d) => d ?? { system_prompt: a.system_prompt, user_template: a.user_template, notes: "" });
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  async function save(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    try {
      const p = await api<Prompt>("/ai/prompts", { method: "POST", json: draft });
      setMsg({ tone: "ok", text: `Saved as version ${p.version}. New jobs use it; existing content is not regenerated.` });
      await load();
    } catch (err) {
      setMsg({ tone: "bad", text: err instanceof ApiError ? err.message : "Could not save." });
    }
  }

  return (
    <div className="space-y-6">
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_280px]">
      <Card title="Prompt template">
        {!draft ? <div className="h-40 animate-pulse rounded-lg bg-ink-50" /> : (
          <form onSubmit={save} className="space-y-4">
            <label className="block text-xs font-semibold text-ink-700">
              System prompt — placeholders: {"{language} {brand_voice} {seo_requirements}"}
              <textarea rows={14} value={draft.system_prompt} onChange={(e) => setDraft({ ...draft, system_prompt: e.target.value })} className="mt-1 w-full rounded-md border border-ink-200 p-2 font-mono text-[12.5px] font-normal" />
            </label>
            <label className="block text-xs font-semibold text-ink-700">
              User template — placeholders: {"{facts} {categories} {description} {product_name} {field_instructions}"}
              <textarea rows={8} value={draft.user_template} onChange={(e) => setDraft({ ...draft, user_template: e.target.value })} className="mt-1 w-full rounded-md border border-ink-200 p-2 font-mono text-[12.5px] font-normal" />
            </label>
            <label className="block text-xs font-semibold text-ink-700">
              Note
              <input value={draft.notes} onChange={(e) => setDraft({ ...draft, notes: e.target.value })} className="mt-1 h-9 w-full rounded-md border border-ink-200 px-2 text-sm font-normal" placeholder="What changed" />
            </label>
            <Button type="submit">Save as new version</Button>
            {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
          </form>
        )}
      </Card>
      <Card title="Versions">
        <ul className="divide-y divide-ink-100 text-sm">
          {list?.map((p) => (
            <li key={p.id} className="py-2">
              <div className="flex items-center gap-2"><span className="font-mono">v{p.version}</span>{p.is_active && <Pill tone="ok">active</Pill>}</div>
              <div className="text-xs text-ink-500">{p.notes ?? ""} · {fmtDate(p.created_at)}</div>
            </li>
          ))}
        </ul>
      </Card>
    </div>
    <FieldPrompts />
    <PromptPreview />
    </div>
  );
}

type FieldPrompt = { key: string; label: string; where: string; prompt: string; default: string; customised: boolean };

const FIELD_PROMPT_MAX = 50000;

/** One prompt per field of the AI answer: the copy, the store page sections and Rank Math SEO. */
function FieldPrompts() {
  const [rows, setRows] = useState<FieldPrompt[] | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const load = useCallback(async () => {
    const r = await api<FieldPrompt[]>("/ai/field-prompts");
    setRows(r);
    setDraft(Object.fromEntries(r.map((f) => [f.key, f.prompt])));
  }, []);
  useEffect(() => {
    void load().catch(() => setRows([]));
  }, [load]);

  async function save(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    setSaving(true);
    try {
      const r = await api<FieldPrompt[]>("/ai/field-prompts", { method: "PUT", json: { prompts: draft } });
      setRows(r);
      setDraft(Object.fromEntries(r.map((f) => [f.key, f.prompt])));
      setMsg({ tone: "ok", text: "Saved. The next generation of each product uses these prompts." });
    } catch (err) {
      setMsg({ tone: "bad", text: err instanceof ApiError ? err.message : "Could not save." });
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="Field prompts">
      <p className="mb-4 text-sm text-ink-500">
        Each field of the AI content has its own prompt. It runs for every product with that product&rsquo;s facts, and the result is published to the matching place on omggamer.com.
      </p>
      {!rows ? <div className="h-40 animate-pulse rounded-lg bg-ink-50" /> : (
        <form onSubmit={save} className="space-y-4">
          {rows.map((f) => (
            <label key={f.key} className="block text-xs font-semibold text-ink-700">
              <span className="flex flex-wrap items-baseline gap-x-2">
                {f.label}
                <span className="font-normal text-ink-500">{f.where}</span>
                {draft[f.key] !== f.default && (
                  <button type="button" className="ml-auto font-normal text-brand-700 hover:underline" onClick={() => setDraft({ ...draft, [f.key]: f.default })}>
                    Reset to default
                  </button>
                )}
              </span>
              <textarea
                rows={Math.min(24, Math.max(3, (draft[f.key] ?? "").split("\n").length + Math.ceil((draft[f.key] ?? "").length / 140)))}
                maxLength={FIELD_PROMPT_MAX}
                value={draft[f.key] ?? ""}
                onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
                className="mt-1 w-full resize-y rounded-md border border-ink-200 p-2 text-[13px] font-normal"
              />
              <span className={`mt-1 block text-right text-[11px] font-normal ${(draft[f.key] ?? "").length > FIELD_PROMPT_MAX * 0.9 ? "text-amber-700" : "text-ink-500"}`}>
                {(draft[f.key] ?? "").length.toLocaleString()} / {FIELD_PROMPT_MAX.toLocaleString()} characters
              </span>
            </label>
          ))}
          <Button type="submit" disabled={saving}>{saving ? "Saving…" : "Save field prompts"}</Button>
          {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
        </form>
      )}
    </Card>
  );
}

type Preview = { product: string; prompt_version: number; system: string; user: string; field_descriptions: Record<string, string | null> };

/** Exactly what the AI receives for one product: proof that the field prompts are used. */
function PromptPreview() {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<{ id: string; canonical_title: string }[]>([]);
  const [data, setData] = useState<Preview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (q.trim().length < 2) {
      setHits([]);
      return;
    }
    const t = setTimeout(() => {
      api<{ items: { id: string; canonical_title: string }[] }>(`/catalogue/products?q=${encodeURIComponent(q.trim())}&page_size=8`)
        .then((r) => setHits(r.items ?? []))
        .catch(() => setHits([]));
    }, 250);
    return () => clearTimeout(t);
  }, [q]);
  async function open(id: string) {
    setErr(null);
    setHits([]);
    setQ("");
    try {
      setData(await api<Preview>(`/ai/prompt-preview?product_id=${id}`));
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "Could not build the preview.");
    }
  }
  return (
    <Card title="See what the AI receives">
      <p className="mb-3 text-sm text-ink-500">Pick a product to see the exact messages sent for it. Your field prompts close the system message and override its general rules for that field; each field&apos;s prompt is also attached to that field of the answer.</p>
      <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search a product" aria-label="Search a product" className="h-10 w-full rounded-lg border border-ink-200 px-3 text-sm" />
      {hits.length > 0 && (
        <ul className="mt-2 divide-y divide-ink-100 rounded-lg border border-ink-100">
          {hits.map((h) => <li key={h.id}><button type="button" className="w-full px-3 py-2 text-left text-sm hover:bg-ink-50" onClick={() => open(h.id)}>{h.canonical_title}</button></li>)}
        </ul>
      )}
      {err && <div className="mt-3"><Notice tone="bad">{err}</Notice></div>}
      {data && (
        <div className="mt-4 space-y-4">
          <div className="text-sm font-medium text-ink-900">{data.product} · prompt version {data.prompt_version}</div>
          <div><div className="mb-1 text-xs font-semibold text-ink-700">System message</div><pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-lg bg-ink-50 p-3 text-xs">{data.system}</pre></div>
          <div><div className="mb-1 text-xs font-semibold text-ink-700">User message</div><pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-lg bg-ink-50 p-3 text-xs">{data.user}</pre></div>
          <div>
            <div className="mb-1 text-xs font-semibold text-ink-700">Instruction attached to each field of the answer</div>
            <dl className="divide-y divide-ink-100 rounded-lg border border-ink-100 text-xs">
              {Object.entries(data.field_descriptions).filter(([, v]) => v).map(([k, v]) => (
                <div key={k} className="grid grid-cols-[10rem_minmax(0,1fr)] gap-3 px-3 py-2"><dt className="font-mono text-ink-500">{k}</dt><dd className="text-ink-900">{v}</dd></div>
              ))}
            </dl>
          </div>
        </div>
      )}
    </Card>
  );
}
