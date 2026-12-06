"use client";

import { useCallback, useEffect, useState } from "react";
import { Button, Card, Empty, Notice, PageHeader, Pill, fmtDate } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useSession } from "@/lib/session";

type Finding = {
  id: string; external_id: string; title: string; url: string | null; check: string; label: string;
  severity: "bad" | "warn"; detail: string; status: string; first_seen: string; last_seen: string;
};
type Overview = {
  items: Finding[]; total: number; by_check: Record<string, number>;
  checks: Record<string, { label: string; severity: string }>;
  state: { last_run: string | null; last_error: string | null; last_cycle: string | null; checked: number | null; total: number | null; last_cycle_total: number | null };
};
type Rules = { enabled: Record<string, boolean>; min_description: number; min_gallery: number; batch: number };

export default function StoreHealthPage() {
  const { can } = useSession();
  const write = can("catalogue:write");
  const [tab, setTab] = useState<"open" | "dismissed" | "rules">("open");
  const [check, setCheck] = useState("");
  const [data, setData] = useState<Overview | null>(null);
  const [rules, setRules] = useState<Rules | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  const load = useCallback(async () => {
    try {
      const status = tab === "dismissed" ? "dismissed" : "open";
      const qs = new URLSearchParams({ status, limit: "300" });
      if (check) qs.set("check", check);
      setData(await api<Overview>(`/store-audit?${qs}`));
      setRules(await api<Rules>("/store-audit/settings"));
    } catch (e) {
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : "Could not load." });
    }
  }, [tab, check]);
  useEffect(() => {
    void load();
    const t = setInterval(load, 60000);
    return () => clearInterval(t);
  }, [load]);

  async function act(fn: () => Promise<unknown>, ok: string) {
    setBusy(true);
    setMsg(null);
    try {
      await fn();
      setMsg({ tone: "ok", text: ok });
      await load();
    } catch (e) {
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : "That did not work." });
    } finally {
      setBusy(false);
    }
  }

  const s = data?.state;
  const stale = s?.last_run ? Date.now() - new Date(s.last_run).getTime() > 30 * 60 * 1000 : true;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Store health"
        description="Checks every live listing on omggamer.com around the clock against your rules and tells you in Notifications when something is missing."
        actions={write ? <Button disabled={busy} onClick={() => act(() => api("/store-audit/run", { method: "POST" }), "Checked the next batch.")}>Check now</Button> : undefined}
      />
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      {s?.last_error && <Notice tone="bad">The last check could not reach the store: {s.last_error}</Notice>}
      {stale && !s?.last_error && <Notice tone="bad">The audit has not run in the last 30 minutes. Check that the worker is running (Dashboard, System health).</Notice>}

      <Card title="Status">
        <dl className="grid gap-4 text-sm sm:grid-cols-4">
          <div><dt className="text-xs font-semibold uppercase text-ink-500">Last check</dt><dd className="mt-1">{fmtDate(s?.last_run)}</dd></div>
          <div><dt className="text-xs font-semibold uppercase text-ink-500">This round</dt><dd className="mt-1">{s?.checked ?? 0} of {s?.total ?? "?"} listings</dd></div>
          <div><dt className="text-xs font-semibold uppercase text-ink-500">Last full round</dt><dd className="mt-1">{fmtDate(s?.last_cycle)}{s?.last_cycle_total ? ` · ${s.last_cycle_total} listings` : ""}</dd></div>
          <div><dt className="text-xs font-semibold uppercase text-ink-500">Open problems</dt><dd className="mt-1 font-semibold">{Object.values(data?.by_check ?? {}).reduce((a, b) => a + b, 0)}</dd></div>
        </dl>
      </Card>

      <div role="tablist" aria-label="Store health" className="flex gap-1 border-b border-ink-100">
        {([["open", "Problems"], ["dismissed", "Dismissed"], ["rules", "Rules"]] as const).map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)} className={`px-4 py-2 text-sm font-medium ${tab === k ? "border-b-2 border-brand-600 text-brand-700" : "text-ink-500 hover:text-ink-900"}`}>{label}</button>
        ))}
      </div>

      {tab !== "rules" && (
        <Card title={tab === "open" ? `Problems (${data?.total ?? 0})` : `Dismissed (${data?.total ?? 0})`}>
          <div className="mb-3 flex flex-wrap gap-2">
            <button onClick={() => setCheck("")} className={`rounded-full px-3 py-1 text-xs font-semibold ring-1 ring-inset ${check === "" ? "bg-brand-600 text-white ring-brand-600" : "bg-white text-ink-700 ring-ink-200"}`}>All</button>
            {Object.entries(data?.by_check ?? {}).map(([k, n]) => (
              <button key={k} onClick={() => setCheck(k)} className={`rounded-full px-3 py-1 text-xs font-semibold ring-1 ring-inset ${check === k ? "bg-brand-600 text-white ring-brand-600" : "bg-white text-ink-700 ring-ink-200"}`}>{data?.checks[k]?.label ?? k} · {n}</button>
            ))}
          </div>
          {!data ? <p className="text-sm text-ink-500">Loading…</p> : data.items.length === 0 ? (
            <Empty title={tab === "open" ? "No problems found" : "Nothing dismissed"}>{tab === "open" ? "Every checked listing meets your rules." : "Problems you dismiss stay here and do not notify you again."}</Empty>
          ) : (
            <ul className="divide-y divide-ink-100">
              {data.items.map((f) => (
                <li key={f.id} className="flex flex-wrap items-start gap-3 py-3">
                  <Pill tone={f.severity === "bad" ? "bad" : "warn"}>{f.label}</Pill>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium text-ink-900">
                      {f.url ? <a href={f.url} target="_blank" rel="noopener noreferrer" className="hover:underline">{f.title} ↗</a> : f.title}
                    </div>
                    <div className="text-sm text-ink-500">{f.detail}</div>
                    <div className="text-xs text-ink-400">Found {fmtDate(f.first_seen)}</div>
                  </div>
                  {write && (
                    <Button variant="ghost" disabled={busy} onClick={() => act(() => api(`/store-audit/${f.id}`, { method: "PATCH", json: { status: tab === "open" ? "dismissed" : "open" } }), tab === "open" ? "Dismissed." : "Back in the list.")}>
                      {tab === "open" ? "Dismiss" : "Reopen"}
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}

      {tab === "rules" && rules && data && (
        <Card title="Rules">
          <p className="mb-4 text-sm text-ink-500">Switch a check off to stop looking for it. Problems already found stay until the listing is fixed or you dismiss them.</p>
          <ul className="space-y-2">
            {Object.entries(data.checks).map(([k, c]) => (
              <li key={k}>
                <label className="flex items-center gap-3 text-sm">
                  <input type="checkbox" disabled={!write} checked={rules.enabled[k] !== false} onChange={(e) => setRules({ ...rules, enabled: { ...rules.enabled, [k]: e.target.checked } })} />
                  <span>{c.label}</span>
                  <Pill tone={c.severity === "bad" ? "bad" : "warn"}>{c.severity === "bad" ? "serious" : "check"}</Pill>
                </label>
              </li>
            ))}
          </ul>
          <div className="mt-5 grid gap-4 sm:grid-cols-3">
            {([["min_description", "Shortest description (characters)"], ["min_gallery", "Fewest gallery images"], ["batch", "Listings per check (every 5 minutes)"]] as const).map(([k, label]) => (
              <label key={k} className="block text-sm">
                <span className="mb-1 block text-xs font-semibold text-ink-700">{label}</span>
                <input type="number" disabled={!write} value={rules[k]} onChange={(e) => setRules({ ...rules, [k]: Number(e.target.value) })} className="h-10 w-full rounded-lg border border-ink-200 px-3 text-sm" />
              </label>
            ))}
          </div>
          {write && <div className="mt-5"><Button disabled={busy} onClick={() => act(() => api("/store-audit/settings", { method: "PUT", json: rules }), "Rules saved.")}>Save rules</Button></div>}
        </Card>
      )}
    </div>
  );
}
