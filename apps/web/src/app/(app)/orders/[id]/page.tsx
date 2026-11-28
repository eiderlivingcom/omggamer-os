"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useSession } from "@/lib/session";
import { OrderDetail, TONE, label, type Detail } from "../OrderDetail";

export default function OrderPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const [order, setOrder] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try {
      setOrder(await api<Detail>(`/orders/${id}`));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not open the order.");
    }
  }, [id]);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    if (order) document.title = `Order #${order.order_number ?? order.external_order_id}`;
  }, [order]);

  async function act(path: string, ok: string, confirmText?: string) {
    if (confirmText && !window.confirm(confirmText)) return;
    setError(null);
    setNotice(null);
    try {
      await api(path, { method: "POST", json: {} });
      setNotice(ok);
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "That did not work.");
    }
  }

  async function refresh() {
    setRefreshing(true);
    setError(null);
    try {
      setOrder(await api<Detail>(`/orders/${id}/refresh-details`, { method: "POST", json: {} }));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not reach the store.");
    } finally {
      setRefreshing(false);
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <Link href="/orders" className="mb-4 inline-block text-sm text-ink-500 hover:text-ink-900">Back to orders</Link>
      {error && <div className="mb-4"><Notice tone="bad">{error}</Notice></div>}
      {notice && <div className="mb-4"><Notice tone="ok">{notice}</Notice></div>}
      {order ? (
        <OrderDetail open={order} manage={can("orders:manage")} tone={TONE} label={label} act={act} refresh={refresh} refreshing={refreshing} />
      ) : !error && <div className="h-64 animate-pulse rounded-xl bg-ink-50" />}
    </div>
  );
}
