import { useEffect, useState } from "react";
import { api } from "../api";
import type { OrderSummary } from "../types";
import { getCuisineTile, OrdersIcon } from "./Icons";
import { OrderTrackingCard } from "./OrderTrackingCard";

export function OrdersScreen({
  compact = false,
  onReorder,
  reorderingId = null,
}: {
  compact?: boolean;
  onReorder?: (orderId: string) => void;
  reorderingId?: string | null;
}) {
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

  const badgeClass = (status: string) => {
    if (status === "CANCELLED") return "bg-blocked-bg text-blocked";
    if (status === "DELIVERED") return "bg-safe-bg text-safe";
    return "bg-surface-soft text-ink border border-line";
  };

  if (loading) {
    return (
      <div className={compact ? "space-y-2.5" : "max-w-3xl mx-auto space-y-3"}>
        {!compact && <div className="h-6 w-32 rounded-full bg-line animate-pulse" />}
        {[0, 1, 2].map((i) => (
          <div key={i} className="h-16 rounded-tile bg-surface-soft animate-pulse" />
        ))}
      </div>
    );
  }

  if (error) {
    return (
      <p role="alert" className="text-xs text-blocked bg-blocked-bg rounded-tile p-3 font-medium">
        {error}
      </p>
    );
  }

  if (orders.length === 0) {
    return (
      <div className={`text-center ${compact ? "py-8 px-2" : "card-panel max-w-3xl mx-auto py-14 px-6"}`}>
        <div className="w-11 h-11 rounded-2xl bg-surface-soft text-muted flex items-center justify-center mx-auto mb-3">
          <OrdersIcon className="w-5 h-5" />
        </div>
        <p className="text-sm font-semibold text-ink">No orders yet</p>
        <p className="text-xs text-muted mt-1">
          Start a chat with Genie to place your first safe order.
        </p>
      </div>
    );
  }

  return (
    <div className={compact ? "space-y-3" : "max-w-3xl mx-auto space-y-4"}>
      {!compact && (
        <div className="flex items-center justify-between">
          <h2 className="text-2xl font-bold tracking-tight text-ink">Your orders</h2>
          <span className="stat-chip">{orders.length} total</span>
        </div>
      )}
      {selectedId && (
        <OrderTrackingCard
          orderId={selectedId}
          onStatusChange={(st) =>
            setOrders((prev) =>
              prev.map((o) => (o.order_id === selectedId ? { ...o, status: st } : o)),
            )
          }
        />
      )}
      <div className={compact ? "space-y-2" : "card-panel p-3 space-y-2"}>
        {orders.map((o) => {
          const tile = getCuisineTile(o.restaurant_name, o.restaurant_name);
          const active = selectedId === o.order_id;
          const placedDate = new Date(o.placed_at);
          const placedLabel = Number.isNaN(placedDate.getTime())
            ? ""
            : placedDate.toLocaleString("en-IN", {
                day: "numeric",
                month: "short",
                hour: "2-digit",
                minute: "2-digit",
              });
          return (
            <div
              key={o.order_id}
              className={`w-full text-left rounded-tile border p-3 space-y-2 transition ${
                active
                  ? "bg-surface-soft border-ink/30"
                  : "bg-surface border-line hover:bg-surface-soft"
              }`}
            >
              <button
                type="button"
                onClick={() => setSelectedId(active ? null : o.order_id)}
                className="w-full text-left flex items-start gap-3"
              >
                <div className={`w-10 h-10 rounded-xl shrink-0 flex items-center justify-center mt-0.5 ${tile.bg} ${tile.fg}`}>
                  {tile.icon}
                </div>
                <div className="min-w-0 flex-1 space-y-1">
                  <p className="text-xs font-semibold text-ink leading-snug line-clamp-2">
                    {o.restaurant_name}
                  </p>
                  <p className="text-[11px] text-muted">
                    Order #{o.order_id.slice(0, 8)} · ₹{o.total}
                    {placedLabel ? ` · ${placedLabel}` : ""}
                  </p>
                  <div>
                    <span
                      className={`inline-block text-[10px] font-semibold px-2 py-0.5 rounded-full ${badgeClass(o.status)}`}
                    >
                      {o.status.replaceAll("_", " ")}
                    </span>
                  </div>
                </div>
              </button>
              {onReorder && (
                <div className="flex justify-end border-t border-line pt-2">
                  <button
                    type="button"
                    disabled={reorderingId !== null}
                    onClick={() => onReorder(o.order_id)}
                    className="rounded-full border border-line bg-surface hover:bg-charcoal hover:text-white hover:border-charcoal px-3 py-1 text-[11px] font-semibold text-ink transition disabled:opacity-40"
                  >
                    {reorderingId === o.order_id ? "Loading..." : "Reorder"}
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
