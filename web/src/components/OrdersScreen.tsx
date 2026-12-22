import { useEffect, useState } from "react";
import { api } from "../api";
import type { OrderSummary } from "../types";
import { OrderTrackingCard } from "./OrderTrackingCard";

export function OrdersScreen() {
  const [orders, setOrders] = useState<OrderSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    api
      .listOrders()
      .then((r) => setOrders(r.orders))
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load orders"))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <p className="p-6 text-sm text-slate-500">Loading orders...</p>;
  if (error) return <p className="p-6 text-sm text-red-700">{error}</p>;
  if (orders.length === 0) {
    return <p className="p-6 text-sm text-slate-500">No orders yet. Start a chat to place your first order!</p>;
  }

  return (
    <div className="max-w-3xl mx-auto p-4 space-y-4">
      <h2 className="text-lg font-semibold">Your orders</h2>
      {selectedId && (
        <OrderTrackingCard
          orderId={selectedId}
          onStatusChange={(st) =>
            setOrders((prev) => prev.map((o) => (o.order_id === selectedId ? { ...o, status: st } : o)))
          }
        />
      )}
      <div className="space-y-2">
        {orders.map((o) => (
          <button
            key={o.order_id}
            type="button"
            onClick={() => setSelectedId(o.order_id)}
            className="w-full text-left bg-white rounded-xl border border-slate-200 hover:border-orange-300 p-3.5 flex items-center justify-between transition"
          >
            <div>
              <p className="text-sm font-semibold">{o.restaurant_name}</p>
              <p className="text-xs text-slate-500">
                #{o.order_id.slice(0, 8)} · ₹{o.total}
              </p>
            </div>
            <span className="text-xs font-medium px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-700">
              {o.status}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}
