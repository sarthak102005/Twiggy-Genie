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
      <div className="rounded-card border border-line bg-surface p-4 flex items-center gap-3 text-xs text-muted shadow-soft">
        <span className="w-8 h-8 rounded-full border-2 border-line border-t-action animate-spin shrink-0" aria-hidden="true" />
        <span>{notice ?? "Loading live tracking..."}</span>
      </div>
    );
  }

  const curIdx = order ? STAGES.indexOf(order.status as (typeof STAGES)[number]) : 0;
  const pct =
    order?.status === "DELIVERED"
      ? 100
      : order?.status === "CANCELLED"
        ? 0
        : Math.max(15, ((curIdx + 1) / STAGES.length) * 100);
  const r = 24;
  const circ = 2 * Math.PI * r;
  const dashOffset = circ - (pct / 100) * circ;
  const ringColor =
    order?.status === "DELIVERED"
      ? "#166534"
      : order?.status === "CANCELLED"
        ? "#991B1B"
        : "#C84714";

  return (
    <div className="rounded-card border border-line bg-surface p-4 shadow-soft space-y-3.5">
      <div className="flex items-center gap-3.5">
        {/* SVG progress ring around ETA */}
        <div className="relative w-16 h-16 shrink-0 flex items-center justify-center">
          <svg viewBox="0 0 60 60" className="w-16 h-16 -rotate-90" aria-hidden="true">
            <circle cx="30" cy="30" r={r} fill="none" stroke="#E6E2DC" strokeWidth="5" />
            <circle
              cx="30"
              cy="30"
              r={r}
              fill="none"
              stroke={ringColor}
              strokeWidth="5"
              strokeLinecap="round"
              strokeDasharray={circ}
              strokeDashoffset={dashOffset}
              className="transition-all duration-500"
            />
          </svg>
          <span className="absolute text-center leading-tight">
            {order?.status === "DELIVERED" ? (
              <span className="text-[11px] font-bold text-safe">Done</span>
            ) : order?.status === "CANCELLED" ? (
              <span className="text-[10px] font-bold text-blocked">Void</span>
            ) : (
              <>
                <span className="block text-xs font-extrabold text-ink">
                  {order?.remaining_minutes ?? order?.eta_minutes ?? "—"}
                </span>
                <span className="block text-[8px] font-medium text-muted leading-none">
                  min left
                </span>
              </>
            )}
          </span>
        </div>

        <div className="min-w-0 flex-1">
          <p className="text-[11px] text-muted">Order #{orderId.slice(0, 8)}</p>
          <p className="text-sm font-bold text-ink truncate">{order?.restaurant_name ?? "Order"}</p>
          <p className="text-[11px] text-muted">
            Total <strong className="text-ink">₹{order?.total ?? 0}</strong>
            {order?.eta_minutes != null ? ` · ETA ${order.eta_minutes} min` : ""}
          </p>
        </div>

        <span
          className={`text-[10px] font-semibold px-2.5 py-1 rounded-full shrink-0 ${
            order?.status === "CANCELLED"
              ? "bg-blocked-bg text-blocked"
              : order?.status === "DELIVERED"
                ? "bg-safe-bg text-safe"
                : "bg-surface-soft text-ink border border-line"
          }`}
        >
          {(order?.status ?? "UNKNOWN").replaceAll("_", " ")}
        </span>
      </div>

      {order && order.status !== "CANCELLED" && (
        <ol className="grid grid-cols-5 gap-1.5" aria-label="Order progress">
          {STAGES.map((st, idx) => {
            const reached = curIdx >= idx;
            return (
              <li key={st} className="text-center">
                <div
                  className={`h-1.5 rounded-full transition-colors ${
                    reached ? (order.status === "DELIVERED" ? "bg-safe" : "bg-action") : "bg-line"
                  }`}
                />
                <span
                  className={`block text-[9px] mt-1 truncate ${
                    reached ? "text-ink font-semibold" : "text-muted"
                  }`}
                >
                  {st.replaceAll("_", " ")}
                </span>
              </li>
            );
          })}
        </ol>
      )}

      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="text-muted text-[11px]">
          {notice ??
            (order?.status === "DELIVERED"
              ? "Order delivered. Enjoy your meal!"
              : order?.status === "CANCELLED"
                ? "Order cancelled."
                : "Live updates connected")}
        </span>
        {canCancel && (
          <button
            type="button"
            disabled={cancelling}
            onClick={handleCancel}
            className="text-xs font-semibold text-blocked border border-blocked/30 hover:bg-blocked-bg px-3 py-1 rounded-full disabled:opacity-50 transition"
          >
            {cancelling ? "Cancelling..." : "Cancel order"}
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="text-xs text-blocked bg-blocked-bg rounded-xl px-3 py-1.5 font-medium">
          {error}
        </p>
      )}
    </div>
  );
}
