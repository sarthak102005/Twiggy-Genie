import { Fragment, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, api, streamChat } from "../api";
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
import {
  getSpeechRecognitionCtor,
  isBareConfirmation,
  readVoiceReadAloudPref,
  speakReply,
  stopSpeaking,
  writeVoiceReadAloudPref,
  type SpeechRecognitionLike,
} from "../voice";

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

const FRIENDLY_ERRORS: Record<string, string> = {
  ALLERGEN_BLOCKED: "That item contains an allergen you avoid.",
  DIET_BLOCKED: "That item doesn't match your dietary preference.",
  OVER_BUDGET_CAP: "That total is above your budget limit.",
  RESTAURANT_CLOSED: "That restaurant is currently closed.",
  DIFFERENT_RESTAURANT: "Your cart already has items from another restaurant.",
  EMPTY_CART: "Your cart is empty right now.",
  HIGH_VALUE_ACK_REQUIRED: "This order is above ₹2,000. Please confirm the amount first.",
  CONFIRMATION_INVALID:
    "That order summary is no longer valid. Please review the updated total and confirm again.",
  CONFIRMATION_EXPIRED:
    "That order summary expired. Please review the updated total and confirm again.",
  CART_CHANGED: "Your cart changed, please review the new total.",
  NOT_CANCELLABLE: "This order is already being prepared and can no longer be cancelled.",
  NOT_FOUND: "We couldn't find that item or order.",
  INVALID_INPUT: "Please check your selection and try again.",
};

function formatFriendlyError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code && FRIENDLY_ERRORS[err.code]) return FRIENDLY_ERRORS[err.code];
    if (err.message && !err.message.includes("preview_order") && !err.message.includes("add_to_cart")) {
      return err.message;
    }
    return "Something went wrong. Please review your cart and try again.";
  }
  return err instanceof Error ? err.message : "Something went wrong.";
}

function isDefaultAddress(addr: string): boolean {
  return /^default address|^eval address/i.test(addr.trim());
}

export function ChatScreen({
  profile,
  onOpenProfile,
}: {
  profile: Profile;
  onOpenProfile?: () => void;
}) {
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [cart, setCart] = useState<CartData | null>(null);
  const [preview, setPreview] = useState<PreviewData | null>(null);
  const [highValueTotal, setHighValueTotal] = useState<number | null>(null);
  const [updatingCart, setUpdatingCart] = useState(false);
  const [cartError, setCartError] = useState<string | null>(null);
  const [addrNoticeDismissed, setAddrNoticeDismissed] = useState(false);
  const [noLlmMode, setNoLlmMode] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const [sessionAllergens, setSessionAllergens] = useState<string[]>([]);
  const [sessionBudgetCap, setSessionBudgetCap] = useState<number | null>(null);
  const [confirmNewOrder, setConfirmNewOrder] = useState(false);
  const [resetting, setResetting] = useState(false);
  // Browser-only voice ordering (Web Speech API)
  const [voiceSupported] = useState(() => getSpeechRecognitionCtor() !== null);
  const [listening, setListening] = useState(false);
  const [voiceNotice, setVoiceNotice] = useState<string | null>(null);
  const [highlightConfirm, setHighlightConfirm] = useState(false);
  const [pendingVoiceSend, setPendingVoiceSend] = useState<string | null>(null);
  const [readAloud, setReadAloud] = useState(() => readVoiceReadAloudPref());
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const voiceTimerRef = useRef<number | null>(null);
  const previewCardRef = useRef<HTMLDivElement | null>(null);
  const readAloudRef = useRef(readAloud);
  const previewRef = useRef(preview);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    readAloudRef.current = readAloud;
  }, [readAloud]);

  useEffect(() => {
    previewRef.current = preview;
  }, [preview]);

  useEffect(() => {
    return () => {
      recognitionRef.current?.stop();
      if (voiceTimerRef.current !== null) window.clearTimeout(voiceTimerRef.current);
      stopSpeaking();
    };
  }, []);

  const cancelVoiceCountdown = () => {
    if (voiceTimerRef.current !== null) {
      window.clearTimeout(voiceTimerRef.current);
      voiceTimerRef.current = null;
    }
    setPendingVoiceSend(null);
  };

  const toggleReadAloud = () => {
    setReadAloud((prev) => {
      const next = !prev;
      writeVoiceReadAloudPref(next);
      if (!next) stopSpeaking();
      return next;
    });
  };

  useEffect(() => {
    api.getCart().then(setCart).catch(() => undefined);
    api
      .getChatHistory()
      .then((h) => {
        setSessionAllergens(Array.isArray(h.session_allergens) ? h.session_allergens : []);
        setSessionBudgetCap(typeof h.budget_cap === "number" ? h.budget_cap : null);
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

  const performReset = async (clearCart: boolean) => {
    setResetting(true);
    setChatError(null);
    setCartError(null);
    try {
      const res = await api.resetChat(clearCart);
      setCart(res.cart);
      setMessages([]);
      setPreview(null);
      setHighValueTotal(null);
      setSessionAllergens([]);
      setSessionBudgetCap(null);
      setConfirmNewOrder(false);
    } catch (err) {
      setChatError(formatFriendlyError(err));
    } finally {
      setResetting(false);
    }
  };

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, preview, streaming]);

  /** Deterministic stepper / remove path (no model call). */
  const setItemQty = async (dishId: string, nextQty: number) => {
    const clamped = nextQty <= 0 ? 0 : Math.min(20, Math.max(1, nextQty));
    setCartError(null);
    setHighValueTotal(null);
    setUpdatingCart(true);
    setPreview(null); // Invalidate stale preview immediately until fresh preview arrives
    try {
      const nextCart = await api.mutateCart({ dish_id: dishId, quantity: clamped, mode: "set" });
      setCart(nextCart);
      if (nextCart.items.length === 0) {
        return;
      }
      try {
        const freshPreview = await api.previewOrder(false);
        setPreview(freshPreview);
      } catch (pErr) {
        if (pErr instanceof ApiError && pErr.code === "HIGH_VALUE_ACK_REQUIRED") {
          setHighValueTotal(nextCart.total);
        } else {
          setCartError(formatFriendlyError(pErr));
        }
      }
    } catch (err) {
      setCartError(formatFriendlyError(err));
    } finally {
      setUpdatingCart(false);
    }
  };

  /** Only the explicit "Yes, confirm ₹X" button may send acknowledge_high_value=true. */
  const acknowledgeHighValue = async () => {
    setCartError(null);
    setUpdatingCart(true);
    try {
      const freshPreview = await api.previewOrder(true);
      setHighValueTotal(null);
      setPreview(freshPreview);
    } catch (err) {
      setCartError(formatFriendlyError(err));
    } finally {
      setUpdatingCart(false);
    }
  };

  const send = async (
    text: string,
    opts?: { confirm?: boolean; label?: string; confirmationId?: string },
  ) => {
    if (streaming) return;
    const display = opts?.label ?? text;
    if (!display && !opts?.confirm) return;

    stopSpeaking();
    cancelVoiceCountdown();
    setVoiceNotice(null);
    setHighlightConfirm(false);
    setChatError(null);
    setCartError(null);
    setHighValueTotal(null);
    setStreaming(true);
    const userMsg: ChatMsg = {
      id: `u-${Date.now()}`,
      role: "user",
      content: display || "Confirm order",
    };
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
      await streamChat(
        { message: text, confirm: opts?.confirm, confirmation_id: opts?.confirmationId },
        ({ event, data }) => {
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
            setHighValueTotal(null);
          }
          if (tName === "preview_order" && isErr && resultObj?.code === "HIGH_VALUE_ACK_REQUIRED") {
            const total = cart?.total ?? 0;
            if (total > 2000) setHighValueTotal(total);
          }
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantId
                ? { ...m, toolTrace: [...trace], orderId: placedOrderId ?? m.orderId }
                : m,
            ),
          );
        } else if (event === "cart") {
          const nextCart = data as unknown as CartData;
          setCart(nextCart);
          if (Array.isArray(nextCart.excluded_allergens)) {
            setSessionAllergens(nextCart.excluded_allergens);
          }
          setSessionBudgetCap(
            typeof nextCart.budget_cap === "number" ? nextCart.budget_cap : null,
          );
          if (nextCart.total > 2000 && !preview) {
            // Will show high-value prompt if preview returns HIGH_VALUE_ACK_REQUIRED
          }
        } else if (event === "preview") {
          setHighValueTotal(null);
          setPreview(data as unknown as PreviewData);
        } else if (event === "options") {
          options = (data.options ?? []) as DishOption[];
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, options } : m)),
          );
        } else if (event === "error") {
          const code = String(data.code ?? "");
          const friendly =
            FRIENDLY_ERRORS[code] ??
            (typeof data.message === "string" &&
            !data.message.includes("preview_order") &&
            !data.message.includes("add_to_cart")
              ? data.message
              : "Something went wrong. Please review your cart and try again.");
          if (code === "HIGH_VALUE_ACK_REQUIRED") {
            const raw = String(data.message ?? "");
            const m = raw.match(/₹(\d+)/);
            setHighValueTotal(m ? Number(m[1]) : (cart?.total ?? 2001));
          } else {
            setChatError(friendly);
          }
        } else if (event === "done") {
          if (Array.isArray(data.session_allergens)) {
            setSessionAllergens(data.session_allergens.map(String));
          }
          if ("budget_cap" in data) {
            setSessionBudgetCap(typeof data.budget_cap === "number" ? data.budget_cap : null);
          }
          if (data.no_llm_mode) {
            setNoLlmMode(true);
            setShowFilters(true);
          }
          if (readAloudRef.current && reply) {
            speakReply(reply);
          }
        }
      });
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Streaming failed");
    } finally {
      setStreaming(false);
    }
  };

  const toggleMic = () => {
    if (listening) {
      recognitionRef.current?.stop();
      setListening(false);
      return;
    }
    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) return;
    stopSpeaking();
    cancelVoiceCountdown();
    setVoiceNotice(null);
    setHighlightConfirm(false);
    const rec = new Ctor();
    rec.lang = "en-IN";
    rec.interimResults = true;
    rec.continuous = false;
    let finalTranscript = "";
    let sawError = false;

    rec.onresult = (ev) => {
      let interim = "";
      let finals = "";
      for (let i = 0; i < ev.results.length; i++) {
        const res = ev.results[i];
        const piece = res[0]?.transcript ?? "";
        if (res.isFinal) finals += piece;
        else interim += piece;
      }
      finalTranscript = finals.trim();
      setInput((finalTranscript || interim).trim());
    };

    rec.onerror = (ev) => {
      sawError = true;
      setListening(false);
      if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
        setVoiceNotice("Microphone permission denied — allow mic access in your browser settings.");
      } else {
        setVoiceNotice("Didn't catch that — try again.");
      }
    };

    rec.onend = () => {
      setListening(false);
      const spoken = finalTranscript.trim();
      if (sawError) return;
      if (!spoken) {
        setVoiceNotice("Didn't catch that — try again.");
        return;
      }
      // Safety rule: NEVER auto-send bare confirmations from voice
      if (isBareConfirmation(spoken)) {
        if (previewRef.current) {
          setInput("");
          setHighlightConfirm(true);
          setVoiceNotice("Tap Confirm to place this order");
          previewCardRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
          window.setTimeout(() => setHighlightConfirm(false), 3000);
        } else {
          setInput(spoken);
        }
        return;
      }
      // Auto-send non-confirmation transcript after visible 1.5 s cancellable countdown
      setInput("");
      setPendingVoiceSend(spoken);
      voiceTimerRef.current = window.setTimeout(() => {
        voiceTimerRef.current = null;
        setPendingVoiceSend(null);
        void send(spoken);
      }, 1500);
    };

    recognitionRef.current = rec;
    try {
      rec.start();
      setListening(true);
    } catch {
      setListening(false);
      setVoiceNotice("Didn't catch that — try again.");
    }
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const t = input.trim();
    if (!t) return;
    setInput("");
    void send(t);
  };

  const defaultAddr = isDefaultAddress(profile.address_text);

  return (
    <div className="max-w-6xl mx-auto p-3 sm:p-4 grid lg:grid-cols-[1fr_340px] gap-4">
      {/* Chat column */}
      <div className="flex flex-col bg-white rounded-2xl border border-slate-200 min-h-[72vh] overflow-hidden">
        <div className="px-4 py-2.5 border-b border-slate-100 flex items-center justify-between text-xs text-slate-600">
          <span>
            {profile.city} · <strong className="capitalize">{profile.diet}</strong>
            {profile.allergens.length > 0 && ` · No ${profile.allergens.join(", ")}`}
          </span>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={toggleReadAloud}
              aria-pressed={readAloud}
              title={readAloud ? "Spoken replies on" : "Spoken replies off"}
              className={`text-xs font-medium hover:underline ${readAloud ? "text-orange-700" : "text-slate-500"}`}
            >
              {readAloud ? "🔊 Voice on" : "🔇 Voice off"}
            </button>
            <button
              type="button"
              disabled={streaming || resetting}
              onClick={() => {
                if (cart && cart.items.length > 0) {
                  setConfirmNewOrder(true);
                } else {
                  void performReset(false);
                }
              }}
              className="text-slate-600 font-medium hover:text-slate-900 hover:underline disabled:opacity-40"
            >
              {resetting ? "Resetting..." : "New order"}
            </button>
            <button
              type="button"
              onClick={() => setShowFilters((s) => !s)}
              className="text-orange-700 font-medium hover:underline"
            >
              {showFilters ? "Hide filters" : "Filter mode"}
            </button>
          </div>
        </div>

        {confirmNewOrder && (
          <div className="px-4 py-2.5 bg-amber-50 border-b border-amber-200 flex items-center justify-between gap-2 text-xs text-amber-900">
            <span>This will clear your cart and start a new chat session.</span>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                disabled={resetting}
                onClick={() => setConfirmNewOrder(false)}
                className="px-2.5 py-1 rounded border border-amber-300 bg-white hover:bg-amber-100 font-medium"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={resetting}
                onClick={() => void performReset(true)}
                className="px-2.5 py-1 rounded bg-orange-600 hover:bg-orange-700 text-white font-semibold disabled:opacity-50"
              >
                {resetting ? "Clearing..." : "Clear & start new"}
              </button>
            </div>
          </div>
        )}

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
              <div className="pt-1">
                <button
                  type="button"
                  onClick={() => setInput("kuch spicy veg order karo")}
                  className="inline-flex items-center rounded-full border border-orange-200 bg-orange-50 text-orange-800 px-3 py-1 text-xs font-medium hover:bg-orange-100"
                >
                  Say it: &apos;kuch spicy veg order karo&apos;
                </button>
              </div>
            </div>
          )}

          {messages.map((m) => (
            <div
              key={m.id}
              className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}
            >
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
                        <span
                          className={
                            t.is_error
                              ? "text-red-600 font-semibold"
                              : "text-emerald-700 font-semibold"
                          }
                        >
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
                          label: `${opt.name} from ${opt.restaurant_name}`,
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

          {defaultAddr && !addrNoticeDismissed && (
            <div className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 flex items-center justify-between gap-2">
              <span>
                Using default delivery address.{" "}
                {onOpenProfile && (
                  <button
                    type="button"
                    onClick={onOpenProfile}
                    className="underline font-semibold hover:text-amber-950"
                  >
                    Update in Profile
                  </button>
                )}
              </span>
              <button
                type="button"
                aria-label="Dismiss address notice"
                onClick={() => setAddrNoticeDismissed(true)}
                className="text-amber-700 hover:text-amber-950 font-bold px-1"
              >
                ×
              </button>
            </div>
          )}

          {highValueTotal !== null && (
            <div className="rounded-xl border-2 border-amber-400 bg-amber-50 p-4 space-y-2">
              <h3 className="text-sm font-bold text-amber-900">High-value order confirmation</h3>
              <p className="text-xs text-amber-800">
                Your order total (<strong>₹{highValueTotal}</strong>) exceeds ₹2,000. Please
                confirm this amount explicitly before generating your final order preview.
              </p>
              <button
                type="button"
                disabled={updatingCart || streaming}
                onClick={() => void acknowledgeHighValue()}
                className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-amber-600 hover:bg-amber-700 text-white disabled:opacity-50"
              >
                {updatingCart ? "Confirming..." : `Yes, confirm ₹${highValueTotal}`}
              </button>
            </div>
          )}

          {(preview || (updatingCart && cart && cart.items.length > 0)) && (
            <div
              ref={previewCardRef}
              className={`rounded-xl border-2 bg-orange-50 p-4 space-y-2.5 ${
                highlightConfirm ? "border-amber-500 ring-4 ring-amber-200" : "border-orange-400"
              }`}
            >
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold text-slate-900">Order preview</h3>
                <span className="text-xs font-semibold text-orange-800">
                  {updatingCart ? "Updating..." : `ETA ~${preview?.eta_minutes ?? 0} min`}
                </span>
              </div>
              {preview && (
                <p className="text-xs text-slate-700">
                  <strong>{preview.snapshot.restaurant_name}</strong> →{" "}
                  {preview.snapshot.address_snapshot}
                </p>
              )}
              <ul className="text-xs space-y-1.5 border-y border-orange-200 py-2">
                {(preview?.snapshot.items ?? cart?.items ?? []).map((it) => (
                  <li key={it.dish_id} className="flex items-center justify-between gap-2">
                    <span className="truncate">{it.name}</span>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        aria-label={`Decrease quantity of ${it.name}`}
                        disabled={updatingCart || streaming || it.quantity <= 1}
                        onClick={() => void setItemQty(it.dish_id, it.quantity - 1)}
                        className="w-6 h-6 rounded border border-slate-300 bg-white text-xs font-bold disabled:opacity-40"
                      >
                        −
                      </button>
                      <span className="w-5 text-center font-medium">{it.quantity}</span>
                      <button
                        type="button"
                        aria-label={`Increase quantity of ${it.name}`}
                        disabled={updatingCart || streaming || it.quantity >= 20}
                        onClick={() => void setItemQty(it.dish_id, it.quantity + 1)}
                        className="w-6 h-6 rounded border border-slate-300 bg-white text-xs font-bold disabled:opacity-40"
                      >
                        +
                      </button>
                      <button
                        type="button"
                        aria-label={`Remove ${it.name}`}
                        disabled={updatingCart || streaming}
                        onClick={() => void setItemQty(it.dish_id, 0)}
                        className="w-6 h-6 rounded border border-red-200 bg-white text-red-600 text-xs disabled:opacity-40"
                      >
                        ×
                      </button>
                      <span className="w-12 text-right font-medium">₹{it.line_total}</span>
                    </div>
                  </li>
                ))}
              </ul>
              <div className="flex items-center justify-between">
                <span className="text-sm font-bold">
                  Total: ₹{preview?.total ?? cart?.total ?? 0}
                </span>
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={streaming || updatingCart}
                    onClick={() => {
                      setPreview(null);
                      setHighValueTotal(null);
                      void send("cancel", { label: "Cancel" });
                    }}
                    className="px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 bg-white hover:bg-slate-50 disabled:opacity-50"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={streaming || updatingCart || !preview || highValueTotal !== null}
                    onClick={() =>
                      void send("", {
                        confirm: true,
                        confirmationId: preview?.confirmation_id,
                        label: "Confirm order",
                      })
                    }
                    className={`px-4 py-1.5 text-xs font-semibold rounded-lg bg-orange-600 hover:bg-orange-700 text-white disabled:opacity-50 flex items-center gap-1.5 ${
                      highlightConfirm ? "ring-4 ring-amber-400 animate-pulse" : ""
                    }`}
                  >
                    {updatingCart && (
                      <span
                        className="inline-block w-3 h-3 border-2 border-white border-t-transparent rounded-full animate-spin"
                        aria-hidden="true"
                      />
                    )}
                    {updatingCart ? "Refreshing..." : "Confirm & place"}
                  </button>
                </div>
              </div>
            </div>
          )}

          {(chatError || cartError) && (
            <p role="alert" className="text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-2">
              {cartError || chatError}
            </p>
          )}
          <div ref={endRef} />
        </div>

        {(sessionAllergens.length > 0 || sessionBudgetCap != null) && (
          <div
            aria-label="Active session constraints"
            className="px-3 pt-2 pb-1 bg-slate-50 border-t border-slate-200 flex flex-wrap items-center gap-1.5"
          >
            {sessionAllergens.map((a) => (
              <span
                key={a}
                className="inline-flex items-center rounded-full bg-orange-100 text-orange-800 px-2.5 py-0.5 text-[11px] font-medium"
              >
                No {a.replace("_", " ")}
              </span>
            ))}
            {sessionBudgetCap != null && (
              <span className="inline-flex items-center rounded-full bg-amber-100 text-amber-900 px-2.5 py-0.5 text-[11px] font-medium">
                Under ₹{sessionBudgetCap}
              </span>
            )}
          </div>
        )}

        {(listening || voiceNotice || pendingVoiceSend) && (
          <div
            role="status"
            className="px-3 py-1.5 bg-slate-50 border-t border-slate-200 text-xs flex items-center justify-between gap-2"
          >
            {listening && (
              <span className="inline-flex items-center gap-1.5 text-red-700 font-medium">
                <span className="w-2 h-2 rounded-full bg-red-600 animate-pulse" aria-hidden="true" />
                Listening (en-IN)...
              </span>
            )}
            {!listening && pendingVoiceSend && (
              <span className="text-slate-700 truncate">
                Sending in 1.5s: <strong>{pendingVoiceSend}</strong>
              </span>
            )}
            {!listening && !pendingVoiceSend && voiceNotice && (
              <span className="text-amber-800 font-medium">{voiceNotice}</span>
            )}
            {pendingVoiceSend && (
              <button
                type="button"
                onClick={cancelVoiceCountdown}
                className="shrink-0 text-xs font-semibold text-orange-700 hover:underline"
              >
                Cancel
              </button>
            )}
          </div>
        )}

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
          {voiceSupported && (
            <button
              type="button"
              disabled={streaming}
              onClick={toggleMic}
              aria-label={listening ? "Stop listening" : "Start voice input"}
              aria-pressed={listening}
              className={`px-3 py-2 rounded-xl border text-sm font-medium disabled:opacity-40 ${
                listening
                  ? "bg-red-600 border-red-600 text-white"
                  : "bg-white border-slate-300 text-slate-700 hover:border-orange-400"
              }`}
            >
              {listening ? "Stop" : "🎤"}
            </button>
          )}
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
                <li key={it.dish_id} className="space-y-1">
                  <div className="flex justify-between gap-2">
                    <span className="truncate font-medium">{it.name}</span>
                    <span className="font-semibold">₹{it.line_total}</span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      aria-label={`Decrease quantity of ${it.name}`}
                      disabled={updatingCart || streaming || it.quantity <= 1}
                      onClick={() => void setItemQty(it.dish_id, it.quantity - 1)}
                      className="w-6 h-6 rounded border border-slate-300 text-xs font-bold disabled:opacity-40"
                    >
                      −
                    </button>
                    <span className="w-5 text-center">{it.quantity}</span>
                    <button
                      type="button"
                      aria-label={`Increase quantity of ${it.name}`}
                      disabled={updatingCart || streaming || it.quantity >= 20}
                      onClick={() => void setItemQty(it.dish_id, it.quantity + 1)}
                      className="w-6 h-6 rounded border border-slate-300 text-xs font-bold disabled:opacity-40"
                    >
                      +
                    </button>
                    <button
                      type="button"
                      aria-label={`Remove ${it.name}`}
                      disabled={updatingCart || streaming}
                      onClick={() => void setItemQty(it.dish_id, 0)}
                      className="ml-auto text-[11px] text-red-600 hover:underline disabled:opacity-40"
                    >
                      Remove
                    </button>
                  </div>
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
        {cartError && (
          <p role="alert" className="text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-2">
            {cartError}
          </p>
        )}
      </aside>
    </div>
  );
}
