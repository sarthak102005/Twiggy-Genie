import { useEffect, useState } from "react";
import { api } from "../api";
import type { OrderDetail } from "../types";

const STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"] as const;

export function OrderTrackingCard({
  orderId,
  onStatusChange,
}: {
  orderId: string;
  onStatusChange?: (status: string) => void;
}) {
  const [order, setOrder] = useState<OrderDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);

  useEffect(() => {
    const es = new EventSource(`/api/orders/${encodeURIComponent(orderId)}/events`, {
      withCredentials: true,
    });
    es.addEventListener("status", (ev) => {
      try {
        const parsed = JSON.parse((ev as MessageEvent).data) as OrderDetail;
        setOrder(parsed);
        onStatusChange?.(parsed.status);
        if (parsed.status === "DELIVERED" || parsed.status === "CANCELLED") {
          es.close();
        }
      } catch {
        // ignore parse error
      }
    });
    es.onerror = () => {
      setError("Live stream paused.");
      es.close();
    };
    return () => es.close();
  }, [orderId, onStatusChange]);

  const canCancel = order && (order.status === "PLACED" || order.status === "ACCEPTED");

  const handleCancel = async () => {
    if (!order) return;
    setCancelling(true);
    setError(null);
    try {
      const res = await api.cancelOrder(order.order_id);
      setOrder((prev) => (prev ? { ...prev, status: res.status } : prev));
      onStatusChange?.(res.status);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not cancel order");
    } finally {
      setCancelling(false);
    }
  };

  if (!order && !error) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-3 text-xs text-slate-500">
        Loading live tracking...
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-xs text-slate-500">Order #{orderId.slice(0, 8)}</p>
          <p className="text-sm font-semibold">{order?.restaurant_name ?? "Order"}</p>
        </div>
        <span
          className={`text-xs font-semibold px-2.5 py-0.5 rounded-full ${
            order?.status === "CANCELLED"
              ? "bg-red-100 text-red-700"
              : order?.status === "DELIVERED"
                ? "bg-emerald-100 text-emerald-700"
                : "bg-orange-100 text-orange-800"
          }`}
        >
          {order?.status ?? "UNKNOWN"}
        </span>
      </div>

      {order && order.status !== "CANCELLED" && (
        <ol className="grid grid-cols-5 gap-1" aria-label="Order progress">
          {STAGES.map((st) => {
            const idx = STAGES.indexOf(st);
            const curIdx = STAGES.indexOf(order.status as (typeof STAGES)[number]);
            const reached = curIdx >= idx;
            return (
              <li key={st} className="text-center">
                <div
                  className={`h-1.5 rounded-full ${reached ? "bg-orange-500" : "bg-slate-200"}`}
                />
                <span className="block text-[9px] mt-1 text-slate-600 truncate">
                  {st.replaceAll("_", " ")}
                </span>
              </li>
            );
          })}
        </ol>
      )}

      <div className="flex items-center justify-between text-xs text-slate-600">
        <span>
          Total: <strong>₹{order?.total ?? 0}</strong>
          {order?.eta_minutes != null && order.status !== "DELIVERED" && order.status !== "CANCELLED"
            ? ` · ETA ~${order.eta_minutes} min`
            : ""}
        </span>
        {canCancel && (
          <button
            type="button"
            disabled={cancelling}
            onClick={handleCancel}
            className="text-xs font-medium text-red-700 border border-red-200 hover:bg-red-50 px-2.5 py-1 rounded-md disabled:opacity-50"
          >
            {cancelling ? "Cancelling..." : "Cancel order"}
          </button>
        )}
      </div>
      {error && <p className="text-xs text-red-600">{error}</p>}
    </div>
  );
}
