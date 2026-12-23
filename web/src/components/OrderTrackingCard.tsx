import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { OrderDetail } from "../types";

const STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"] as const;
const BACKOFF_MS = [1000, 2000, 5000, 10000] as const;

export function OrderTrackingCard({
  orderId,
  onStatusChange,
}: {
  orderId: string;
  onStatusChange?: (status: string) => void;
}) {
  const [order, setOrder] = useState<OrderDetail | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);

  const esRef = useRef<EventSource | null>(null);
  const retryTimerRef = useRef<number | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const failCountRef = useRef<number>(0);
  const doneRef = useRef<boolean>(false);

  useEffect(() => {
    doneRef.current = false;
    failCountRef.current = 0;

    const clearTimers = () => {
      if (retryTimerRef.current !== null) {
        window.clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    };

    const applyOrder = (next: OrderDetail) => {
      setOrder(next);
      setNotice(null);
      setError(null);
      onStatusChange?.(next.status);
      if (next.status === "DELIVERED" || next.status === "CANCELLED") {
        doneRef.current = true;
        clearTimers();
        esRef.current?.close();
        esRef.current = null;
      }
    };

    const fetchLatest = async () => {
      try {
        const latest = await api.getOrder(orderId);
        applyOrder(latest);
      } catch {
        // Keep trying via reconnect/polling
      }
    };

    const startPollingFallback = () => {
      if (pollTimerRef.current !== null || doneRef.current) return;
      setNotice("Reconnecting (polling every 10 s)...");
      pollTimerRef.current = window.setInterval(() => {
        if (!doneRef.current) void fetchLatest();
      }, 10000);
    };

    const connect = () => {
      if (doneRef.current) return;
      esRef.current?.close();
      const es = new EventSource(`/api/orders/${encodeURIComponent(orderId)}/events`, {
        withCredentials: true,
      });
      esRef.current = es;

      es.addEventListener("status", (ev) => {
        failCountRef.current = 0;
        clearTimers();
        try {
          applyOrder(JSON.parse((ev as MessageEvent).data) as OrderDetail);
        } catch {
          // ignore malformed event
        }
      });

      es.addEventListener("heartbeat", (ev) => {
        failCountRef.current = 0;
        setNotice(null);
        try {
          const hb = JSON.parse((ev as MessageEvent).data) as {
            status: string;
            eta_minutes: number | null;
            remaining_minutes?: number | null;
          };
          setOrder((prev) =>
            prev
              ? {
                  ...prev,
                  status: hb.status,
                  eta_minutes: hb.eta_minutes,
                  remaining_minutes: hb.remaining_minutes ?? hb.eta_minutes,
                }
              : prev,
          );
          onStatusChange?.(hb.status);
          if (hb.status === "DELIVERED" || hb.status === "CANCELLED") {
            doneRef.current = true;
            clearTimers();
            es.close();
          }
        } catch {
          // ignore malformed heartbeat
        }
      });

      es.addEventListener("reconnect", () => {
        es.close();
        if (!doneRef.current) {
          void fetchLatest();
          retryTimerRef.current = window.setTimeout(connect, 500);
        }
      });

      es.onerror = () => {
        es.close();
        if (doneRef.current) return;
        const attempt = failCountRef.current;
        failCountRef.current += 1;
        setNotice("Reconnecting...");
        if (attempt >= BACKOFF_MS.length) {
          startPollingFallback();
          return;
        }
        const delay = BACKOFF_MS[attempt];
        retryTimerRef.current = window.setTimeout(() => {
          void fetchLatest();
          connect();
        }, delay);
      };
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible" && !doneRef.current) {
        void fetchLatest();
        if (!esRef.current || esRef.current.readyState === EventSource.CLOSED) {
          failCountRef.current = 0;
          connect();
        }
      }
    };

    document.addEventListener("visibilitychange", onVisibility);
    connect();

    return () => {
      doneRef.current = true;
      document.removeEventListener("visibilitychange", onVisibility);
      clearTimers();
      esRef.current?.close();
      esRef.current = null;
    };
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
        {notice ?? "Loading live tracking..."}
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
          {order?.eta_minutes != null ? ` · ETA ${order.eta_minutes} min` : ""}
          {order?.remaining_minutes != null &&
          order.status !== "DELIVERED" &&
          order.status !== "CANCELLED"
            ? ` · ~${order.remaining_minutes} min remaining`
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
      {notice && <p className="text-xs text-amber-700">{notice}</p>}
      {error && <p className="text-xs text-red-600">{error}</p>}
    </div>
  );
}
