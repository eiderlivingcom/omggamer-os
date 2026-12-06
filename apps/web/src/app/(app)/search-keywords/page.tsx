"use client";

import { useCallback, useEffect, useState } from "react";
import { Button, Card, Empty, Notice, PageHeader, Pill, fmtDate } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useSession } from "@/lib/session";

type Row = { term: string; hits: number; results: number; first_seen: string; last_seen: string };
type Result = { total: number; all: number; items: Row[] };

function csv(rows: Row[]) {
  // A keyword that starts with = + - or @ would run as a formula in Excel: show it as text.
  const q = (v: string | number) => {
    const t = String(v);
    return `"${(/^[=+\-@]/.test(t) ? `'${t}` : t).replace(/"/g, '""')}"`;
  };
  return ["keyword,searches,products_found,first_searched,last_searched", ...rows.map((r) => [q(r.term), r.hits, r.results, q(r.first_seen), q(r.last_seen)].join(","))].join("\n");
}

export default function SearchKeywordsPage() {
  const { can } = useSession();
  const write = can("catalogue:write");
  const [order, setOrder] = useState("hits");
  const [q, setQ] = useState("");
  const [noResults, setNoResults] = useState(false);
  const [data, setData] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  const load = useCallback(async () => {
    try {
      const qs = new URLSearchParams({ order, q, limit: "500", no_results: noResults ? "true" : "false" });
      setData(await api<Result>(`/store/searches?${qs}`));
    } catch (e) {
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : "Could not load the keywords." });
    }
  }, [order, q, noResults]);
  useEffect(() => {
    const t = setTimeout(load, 250);
    return () => clearTimeout(t);
  }, [load]);

  async function download() {
    if (!window.confirm("Download all keywords as a CSV file? They are deleted from the store's database once the file has been created.")) return;
    setBusy(true);
    setMsg(null);
    try {
      const all = await api<Result>("/store/searches?limit=5000&order=hits");
      if (!all.items.length) {
        setMsg({ tone: "ok", text: "There are no keywords to download." });
        return;
      }
      const url = URL.createObjectURL(new Blob([csv(all.items)], { type: "text/csv;charset=utf-8" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `search-keywords-${new Date().toISOString().slice(0, 10)}.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      // Only what is in the file is deleted, and only the searches counted so far: newer ones stay.
      await api("/store/searches/delete", { method: "POST", json: { items: all.items.map((r) => ({ term: r.term, hits: r.hits })) } });
      setMsg({ tone: "ok", text: `Downloaded ${all.items.length} keywords and deleted them from the store.` });
      await load();
    } catch (e) {
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : "That did not work. Nothing was deleted." });
    } finally {
      setBusy(false);
    }
  }

  async function remove(items: { term: string; hits?: number }[] | "all", ask: string) {
    if (!window.confirm(ask)) return;
    setBusy(true);
    setMsg(null);
    try {
      await api("/store/searches/delete", { method: "POST", json: items === "all" ? { all: true } : { items } });
      setMsg({ tone: "ok", text: "Deleted." });
      await load();
    } catch (e) {
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : "That did not work." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Search keywords"
        description="Everything visitors search for on omggamer.com, counted per keyword. Download the list as CSV (it is then deleted from the store) or delete keywords yourself."
        actions={write ? (
          <div className="flex gap-2">
            <Button disabled={busy || !data?.all} onClick={download}>Download CSV and delete</Button>
            <Button variant="danger" disabled={busy || !data?.all} onClick={() => remove("all", "Delete ALL keywords without downloading them? This cannot be undone.")}>Delete all</Button>
          </div>
        ) : undefined}
      />
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      <Card title={`Keywords (${data?.total ?? 0}${data && data.total !== data.all ? ` of ${data.all}` : ""})`}>
        <div className="mb-4 flex flex-wrap items-end gap-3">
          <label className="block text-sm">
            <span className="mb-1 block text-xs font-semibold text-ink-700">Search the list</span>
            <input value={q} onChange={(e) => setQ(e.target.value)} className="h-10 rounded-lg border border-ink-200 px-3 text-sm" placeholder="keyword" />
          </label>
          <label className="block text-sm">
            <span className="mb-1 block text-xs font-semibold text-ink-700">Order</span>
            <select value={order} onChange={(e) => setOrder(e.target.value)} className="h-10 rounded-lg border border-ink-200 bg-white px-3 text-sm">
              <option value="hits">Most searched</option>
              <option value="recent">Most recent</option>
              <option value="term">A to Z</option>
              <option value="empty">Fewest results first</option>
            </select>
          </label>
          <label className="flex items-center gap-2 pb-2 text-sm"><input type="checkbox" checked={noResults} onChange={(e) => setNoResults(e.target.checked)} />Only searches with no results</label>
        </div>
        {!data ? <p className="text-sm text-ink-500">Loading…</p> : data.items.length === 0 ? (
          <Empty title="No keywords">Searches on the store appear here. Staff searches and bots are not counted.</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase text-ink-500">
                <tr><th className="py-2 pr-3">Keyword</th><th className="py-2 pr-3 text-right">Searches</th><th className="py-2 pr-3 text-right">Products found</th><th className="py-2 pr-3">Last searched</th>{write && <th className="py-2"><span className="sr-only">Delete</span></th>}</tr>
              </thead>
              <tbody className="divide-y divide-ink-100">
                {data.items.map((r) => (
                  <tr key={r.term}>
                    <td className="py-2 pr-3 font-medium text-ink-900">{r.term}</td>
                    <td className="py-2 pr-3 text-right tabular-nums">{r.hits}</td>
                    <td className="py-2 pr-3 text-right tabular-nums">{r.results === 0 ? <Pill tone="warn">none</Pill> : r.results}</td>
                    <td className="py-2 pr-3 text-ink-500">{fmtDate(r.last_seen)}</td>
                    {write && <td className="py-2 text-right"><Button variant="ghost" disabled={busy} onClick={() => remove([{ term: r.term }], `Delete "${r.term}"?`)}>Delete</Button></td>}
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
