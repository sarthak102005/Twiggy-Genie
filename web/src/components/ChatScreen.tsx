import { Fragment, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

/** Safe inline renderer: supports **bold** and line breaks only (no raw HTML). */
function renderSafeMarkdown(text: string): ReactNode {
  const lines = text.split("\n");
  return lines.map((line, li) => {
    const parts = line.split(/(\*\*[^*]+\*\*)/g);
    return (
      <Fragment key={li}>
        {parts.map((part, pi) =>
          part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
            <strong key={pi}>{part.slice(2, -2)}</strong>
          ) : (
            <Fragment key={pi}>{part}</Fragment>
          ),
        )}
        {li < lines.length - 1 && <br />}
      </Fragment>
    );
  });
}
import { api, streamChat } from "../api";
import type {
  CartData,
  ChatMsg,
  DishOption,
  PreviewData,
  Profile,
  ToolTraceEntry,
} from "../types";
import { NoLLMFilterPanel } from "./NoLLMFilterPanel";
import { OrderTrackingCard } from "./OrderTrackingCard";

export function ChatScreen({ profile }: { profile: Profile }) {
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [cart, setCart] = useState<CartData | null>(null);
  const [preview, setPreview] = useState<PreviewData | null>(null);
  const [noLlmMode, setNoLlmMode] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    api.getCart().then(setCart).catch(() => undefined);
    api
      .getChatHistory()
      .then((h) => {
        setMessages(
          h.messages.map((m) => ({
            id: m.id,
            role: m.role,
            content: m.content,
            toolTrace: Array.isArray(m.tool_trace) ? (m.tool_trace as ToolTraceEntry[]) : undefined,
          })),
        );
      })
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, preview, streaming]);

  const send = async (text: string, opts?: { confirm?: boolean; label?: string }) => {
    if (streaming) return;
    const display = opts?.label ?? text;
    if (!display && !opts?.confirm) return;

    setChatError(null);
    setStreaming(true);
    const userMsg: ChatMsg = { id: `u-${Date.now()}`, role: "user", content: display || "Confirm order" };
    const assistantId = `a-${Date.now()}`;
    const trace: ToolTraceEntry[] = [];
    let reply = "";
    let options: DishOption[] | undefined;
    let placedOrderId: string | undefined;

    setMessages((prev) => [
      ...prev,
      userMsg,
      { id: assistantId, role: "assistant", content: "", toolTrace: [] },
    ]);

    try {
      await streamChat({ message: text, confirm: opts?.confirm }, ({ event, data }) => {
        if (event === "token") {
          reply += String(data.text ?? "");
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, content: reply } : m)),
          );
        } else if (event === "tool_start") {
          trace.push({
            tool: String(data.tool ?? ""),
            arguments: (data.arguments ?? {}) as Record<string, unknown>,
          });
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, toolTrace: [...trace] } : m)),
          );
        } else if (event === "tool_result") {
          const tName = String(data.tool ?? "");
          const isErr = Boolean(data.is_error);
          const resultObj = data.result as Record<string, unknown> | undefined;
          for (let i = trace.length - 1; i >= 0; i--) {
            if (trace[i].tool === tName && trace[i].is_error === undefined) {
              trace[i] = { ...trace[i], is_error: isErr, result: resultObj };
              break;
            }
          }
          if (tName === "place_order" && !isErr && resultObj?.order_id) {
            placedOrderId = String(resultObj.order_id);
            setPreview(null);
          }
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantId
                ? { ...m, toolTrace: [...trace], orderId: placedOrderId ?? m.orderId }
                : m,
            ),
          );
        } else if (event === "cart") {
          setCart(data as unknown as CartData);
        } else if (event === "preview") {
          setPreview(data as unknown as PreviewData);
        } else if (event === "options") {
          options = (data.options ?? []) as DishOption[];
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, options } : m)),
          );
        } else if (event === "error") {
          setChatError(String(data.message ?? data.code ?? "Tool error"));
        } else if (event === "done") {
          if (data.no_llm_mode) {
            setNoLlmMode(true);
            setShowFilters(true);
          }
        }
      });
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Streaming failed");
    } finally {
      setStreaming(false);
    }
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const t = input.trim();
    if (!t) return;
    setInput("");
    void send(t);
  };

  return (
    <div className="max-w-6xl mx-auto p-3 sm:p-4 grid lg:grid-cols-[1fr_320px] gap-4">
      {/* Chat column */}
      <div className="flex flex-col bg-white rounded-2xl border border-slate-200 min-h-[72vh] overflow-hidden">
        <div className="px-4 py-2.5 border-b border-slate-100 flex items-center justify-between text-xs text-slate-600">
          <span>
            {profile.city} · <strong className="capitalize">{profile.diet}</strong>
            {profile.allergens.length > 0 && ` · No ${profile.allergens.join(", ")}`}
          </span>
          <button
            type="button"
            onClick={() => setShowFilters((s) => !s)}
            className="text-orange-700 font-medium hover:underline"
          >
            {showFilters ? "Hide filters" : "Filter mode"}
          </button>
        </div>

        {(noLlmMode || showFilters) && (
          <div className="p-3 border-b border-slate-100">
            <NoLLMFilterPanel onCartUpdate={setCart} />
          </div>
        )}

        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {messages.length === 0 && (
            <div className="text-center py-10 text-sm text-slate-500 space-y-2">
              <p className="font-medium text-slate-700">Ask Twiggy Genie what you’re craving</p>
              <p className="text-xs">Try: “spicy veg dish under 300” or “order from Spice House 7”</p>
            </div>
          )}

          {messages.map((m) => (
            <div key={m.id} className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}>
              <div
                className={`max-w-[88%] rounded-2xl px-3.5 py-2.5 text-sm whitespace-pre-wrap ${
                  m.role === "user"
                    ? "bg-orange-600 text-white"
                    : "bg-slate-100 text-slate-900"
                }`}
              >
                {m.content
                  ? renderSafeMarkdown(m.content)
                  : streaming && m.role === "assistant"
                    ? "Thinking..."
                    : ""}
              </div>

              {m.toolTrace && m.toolTrace.length > 0 && (
                <details className="mt-1.5 max-w-[88%] text-xs text-slate-600 bg-slate-50 border border-slate-200 rounded-lg px-2.5 py-1.5">
                  <summary className="cursor-pointer font-medium select-none">
                    Tool trace ({m.toolTrace.length})
                  </summary>
                  <ul className="mt-1.5 space-y-1">
                    {m.toolTrace.map((t, idx) => (
                      <li key={idx} className="font-mono text-[11px] break-all">
                        <span className={t.is_error ? "text-red-600 font-semibold" : "text-emerald-700 font-semibold"}>
                          {t.is_error ? "ERR" : "OK"}
                        </span>{" "}
                        {t.tool}({JSON.stringify(t.arguments ?? {})})
                      </li>
                    ))}
                  </ul>
                </details>
              )}

              {m.options && m.options.length > 0 && (
                <div className="mt-2 grid sm:grid-cols-2 gap-2 w-full max-w-[92%]">
                  {m.options.map((opt) => (
                    <button
                      key={opt.dish_id}
                      type="button"
                      disabled={streaming}
                      onClick={() =>
                        void send(`add ${opt.dish_id}`, {
                          label: `Pick ${opt.name} (${opt.dish_id})`,
                        })
                      }
                      className="text-left bg-white border border-slate-200 hover:border-orange-400 rounded-xl p-2.5 transition disabled:opacity-50"
                    >
                      <p className="text-xs font-semibold text-slate-900">{opt.name}</p>
                      <p className="text-[11px] text-slate-600">{opt.restaurant_name}</p>
                      <p className="text-[11px] text-slate-700 mt-1">
                        ₹{opt.price}
                        {opt.spice_level != null ? ` · spice ${opt.spice_level}/5` : ""}
                        {opt.eta_minutes != null ? ` · ${opt.eta_minutes}m` : ""}
                        {" · "}
                        <span className="font-mono text-slate-400">{opt.dish_id}</span>
                      </p>
                      {opt.allergens && opt.allergens.length > 0 && (
                        <p className="text-[10px] text-amber-700 mt-0.5">
                          Contains: {opt.allergens.map((a) => a.replace("_", " ")).join(", ")}
                        </p>
                      )}
                    </button>
                  ))}
                </div>
              )}

              {m.orderId && (
                <div className="mt-2 w-full max-w-[92%]">
                  <OrderTrackingCard orderId={m.orderId} />
                </div>
              )}
            </div>
          ))}

          {preview && (
            <div className="rounded-xl border-2 border-orange-400 bg-orange-50 p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold text-slate-900">Order preview</h3>
                <span className="text-xs font-semibold text-orange-800">
                  ETA ~{preview.eta_minutes} min
                </span>
              </div>
              <p className="text-xs text-slate-700">
                <strong>{preview.snapshot.restaurant_name}</strong> → {preview.snapshot.address_snapshot}
              </p>
              <ul className="text-xs space-y-1 border-y border-orange-200 py-2">
                {preview.snapshot.items.map((it) => (
                  <li key={it.dish_id} className="flex justify-between">
                    <span>
                      {it.quantity}× {it.name}
                    </span>
                    <span>₹{it.line_total}</span>
                  </li>
                ))}
              </ul>
              <div className="flex items-center justify-between">
                <span className="text-sm font-bold">Total: ₹{preview.total}</span>
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={streaming}
                    onClick={() => {
                      setPreview(null);
                      void send("cancel", { label: "Cancel" });
                    }}
                    className="px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 bg-white hover:bg-slate-50"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={streaming}
                    onClick={() => void send("", { confirm: true, label: "Confirm order" })}
                    className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-orange-600 hover:bg-orange-700 text-white"
                  >
                    Confirm & place
                  </button>
                </div>
              </div>
            </div>
          )}

          {chatError && (
            <p role="alert" className="text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-2">
              {chatError}
            </p>
          )}
          <div ref={endRef} />
        </div>

        <form onSubmit={onSubmit} className="p-3 border-t border-slate-200 flex gap-2 bg-slate-50">
          <label htmlFor="chat-input" className="sr-only">
            Message Twiggy Genie
          </label>
          <input
            id="chat-input"
            type="text"
            value={input}
            disabled={streaming}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Order spicy veg under ₹300..."
            className="flex-1 rounded-xl border border-slate-300 px-3.5 py-2 text-sm bg-white"
          />
          <button
            type="submit"
            disabled={streaming || !input.trim()}
            className="bg-orange-600 hover:bg-orange-700 disabled:opacity-40 text-white text-sm font-medium px-4 py-2 rounded-xl"
          >
            {streaming ? "..." : "Send"}
          </button>
        </form>
      </div>

      {/* Live Cart Panel */}
      <aside className="bg-white rounded-2xl border border-slate-200 p-4 h-fit lg:sticky lg:top-4 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold">Live Cart</h2>
          <span className="text-[11px] text-slate-400">v{cart?.version ?? 1}</span>
        </div>

        {!cart || cart.items.length === 0 ? (
          <p className="text-xs text-slate-500 py-4 text-center">Your cart is empty.</p>
        ) : (
          <>
            <p className="text-xs font-medium text-slate-700">{cart.restaurant_name}</p>
            <ul className="text-xs space-y-2 border-y border-slate-100 py-2">
              {cart.items.map((it) => (
                <li key={it.dish_id} className="flex justify-between gap-2">
                  <span>
                    {it.quantity}× {it.name}
                  </span>
                  <span className="font-medium">₹{it.line_total}</span>
                </li>
              ))}
            </ul>
            <div className="flex justify-between text-sm font-bold">
              <span>Total</span>
              <span>₹{cart.total}</span>
            </div>
            {cart.eta_minutes != null && (
              <p className="text-xs text-slate-600">ETA: ~{cart.eta_minutes} min</p>
            )}
            {cart.budget_cap != null && (
              <p className="text-xs text-slate-600">Session cap: ₹{cart.budget_cap}</p>
            )}
            {cart.warnings.map((w, i) => (
              <p key={i} className="text-xs text-amber-800 bg-amber-50 p-2 rounded-lg">
                {w}
              </p>
            ))}
          </>
        )}
      </aside>
    </div>
  );
}
