import { Fragment, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, api, streamChat } from "../api";
import {
  capitalizeAllergen,
  classifySessionAllergens,
  displayAllergen,
} from "../allergens";
import type {
  CartData,
  ChatMsg,
  DishOption,
  PreviewData,
  Profile,
  ToolTraceEntry,
} from "../types";
import {
  ClockIcon,
  CloseIcon,
  FilterIcon,
  FlameIcon,
  getCuisineTile,
  MicIcon,
  PlusIcon,
  SendIcon,
  StopIcon,
  VolumeIcon,
} from "./Icons";
import { NoLLMFilterPanel } from "./NoLLMFilterPanel";
import { OrdersScreen } from "./OrdersScreen";
import { OrderTrackingCard } from "./OrderTrackingCard";
import {
  buildSuggestions,
  fetchWeatherForCity,
  getIstHour,
  getTimeBucket,
  type WeatherResult,
} from "../suggestions";
import {
  getSpeechRecognitionCtor,
  isBareConfirmation,
  readVoiceReadAloudPref,
  speakReply,
  stopSpeaking,
  writeVoiceReadAloudPref,
  type SpeechRecognitionLike,
} from "../voice";

/** Safe inline renderer: strips backticks, formats UUID order IDs, supports **bold** and line breaks only. */
function renderSafeMarkdown(text: string): ReactNode {
  const cleaned = text
    .replace(/Order ID:\s*`?([0-9a-f]{8})-[0-9a-f-]{27}`?/gi, "Order #$1")
    .replace(/`([0-9a-f]{8})-[0-9a-f-]{27}`/gi, "Order #$1")
    .replace(/`/g, "");
  const lines = cleaned.split("\n");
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

function humanizeToolEntry(t: ToolTraceEntry): string {
  const args = t.arguments ?? {};
  switch (t.tool) {
    case "search_restaurants": {
      const q = args.query ? `"${String(args.query)}"` : args.cuisine ? String(args.cuisine) : "dishes";
      const bounds: string[] = [];
      if (args.min_price != null) bounds.push(`min ₹${String(args.min_price)}`);
      if (args.max_price != null) bounds.push(`max ₹${String(args.max_price)}`);
      if (args.max_eta_min != null) bounds.push(`≤${String(args.max_eta_min)} min`);
      return `Searched ${q}${bounds.length ? ` (${bounds.join(", ")})` : ""}`;
    }
    case "get_menu":
      return `Checked menu for ${String(args.restaurant_id ?? "restaurant")}`;
    case "add_to_cart":
      return args.quantity === 0
        ? `Removed ${String(args.dish_id ?? "item")} from cart`
        : `Updated cart (${String(args.dish_id ?? "item")} × ${String(args.quantity ?? 1)})`;
    case "view_cart":
      return "Checked current cart";
    case "preview_order":
      return "Prepared order preview";
    case "place_order":
      return "Confirmed & placed order";
    case "track_order":
      return "Checked order status";
    case "cancel_order":
      return "Cancelled order";
    default:
      return t.tool.replaceAll("_", " ");
  }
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
  onCartCountChange,
  mobileCartOpen = false,
  onCloseMobileCart,
  onRegisterMic,
  onVoiceStateChange,
}: {
  profile: Profile;
  onOpenProfile?: () => void;
  onCartCountChange?: (count: number) => void;
  mobileCartOpen?: boolean;
  onCloseMobileCart?: () => void;
  onRegisterMic?: (fn: () => void) => void;
  onVoiceStateChange?: (state: { supported: boolean; listening: boolean }) => void;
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
  const [pendingSwitchLabel, setPendingSwitchLabel] = useState<string | null>(null);
  const [weather, setWeather] = useState<WeatherResult | null>(null);
  const [sessionAllergens, setSessionAllergens] = useState<string[]>([]);
  const [lockedSessionAllergens, setLockedSessionAllergens] = useState<string[] | undefined>(
    undefined,
  );
  const [softSessionAllergens, setSoftSessionAllergens] = useState<string[] | undefined>(undefined);
  const [sessionMinPrice, setSessionMinPrice] = useState<number | null>(null);
  const [sessionBudgetCap, setSessionBudgetCap] = useState<number | null>(null);
  const [sessionMaxEta, setSessionMaxEta] = useState<number | null>(null);
  const [confirmNewOrder, setConfirmNewOrder] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [reorderingId, setReorderingId] = useState<string | null>(null);
  const [usualOrder, setUsualOrder] = useState<{
    orderId: string;
    restaurantName: string;
    summary: string;
  } | null>(null);
  // Browser-only voice ordering (Web Speech API) — kept strictly unchanged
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
    onVoiceStateChange?.({ supported: voiceSupported, listening });
  }, [voiceSupported, listening, onVoiceStateChange]);

  useEffect(() => {
    const count = (cart?.items ?? []).reduce((sum, it) => sum + it.quantity, 0);
    onCartCountChange?.(count);
  }, [cart, onCartCountChange]);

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
    let active = true;
    void fetchWeatherForCity(profile.city).then((res) => {
      if (active && res) setWeather(res);
    });
    return () => {
      active = false;
    };
  }, [profile.city]);

  useEffect(() => {
    api.getCart().then(setCart).catch(() => undefined);
    api
      .getChatHistory()
      .then((h) => {
        const hist = h as unknown as Record<string, unknown>;
        setSessionAllergens(Array.isArray(h.session_allergens) ? h.session_allergens : []);
        setLockedSessionAllergens(
          Array.isArray(h.locked_session_allergens) ? h.locked_session_allergens : undefined,
        );
        setSoftSessionAllergens(
          Array.isArray(h.soft_session_allergens) ? h.soft_session_allergens : undefined,
        );
        setSessionBudgetCap(typeof h.budget_cap === "number" ? h.budget_cap : null);
        setSessionMinPrice(typeof hist.min_price === "number" ? hist.min_price : null);
        setSessionMaxEta(typeof hist.max_eta_min === "number" ? hist.max_eta_min : null);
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

    // Compute "Your usual" strictly from /api/orders (only shown when >= 2 past orders exist)
    api
      .listOrders()
      .then(async (res) => {
        const orders = res.orders ?? [];
        if (orders.length < 2) {
          setUsualOrder(null);
          return;
        }
        const recent = orders.slice(0, 10);
        const details = await Promise.all(
          recent.map((o) => api.getOrder(o.order_id).catch(() => null)),
        );
        const counts = new Map<
          string,
          { count: number; orderId: string; restaurantName: string; summary: string }
        >();
        for (const d of details) {
          if (!d || !d.items || d.items.length === 0) continue;
          const sig = `${d.restaurant_id}|${d.items
            .map((it) => `${it.dish_id}:${it.quantity}`)
            .sort()
            .join(",")}`;
          const prev = counts.get(sig);
          if (prev) {
            prev.count += 1;
          } else {
            const first = d.items[0].name;
            const extra = d.items.length > 1 ? ` +${d.items.length - 1}` : "";
            counts.set(sig, {
              count: 1,
              orderId: d.order_id,
              restaurantName: d.restaurant_name,
              summary: `${first}${extra}`,
            });
          }
        }
        const best = [...counts.values()].sort((a, b) => b.count - a.count)[0];
        if (best) {
          setUsualOrder({
            orderId: best.orderId,
            restaurantName: best.restaurantName,
            summary: best.summary,
          });
        }
      })
      .catch(() => undefined);
  }, []);

  /** Reorder a past order through existing cart + preview endpoints (keeps valid items on partial error). */
  const handleReorder = async (orderId: string) => {
    setReorderingId(orderId);
    setCartError(null);
    setChatError(null);
    setHighValueTotal(null);
    setPreview(null);
    const errors: string[] = [];
    let latestCart: CartData | null = null;
    try {
      const detail = await api.getOrder(orderId);
      let replacedOnce = false;
      for (let i = 0; i < detail.items.length; i += 1) {
        const it = detail.items[i];
        try {
          latestCart = await api.mutateCart({
            dish_id: it.dish_id,
            quantity: it.quantity,
            mode: "add",
            replace_cart: !replacedOnce,
          });
          replacedOnce = true;
          setCart(latestCart);
        } catch (err) {
          errors.push(`${it.name}: ${formatFriendlyError(err)}`);
        }
      }
      if (latestCart && latestCart.items.length > 0) {
        try {
          const freshPreview = await api.previewOrder(false);
          setPreview(freshPreview);
        } catch (pErr) {
          if (pErr instanceof ApiError && pErr.code === "HIGH_VALUE_ACK_REQUIRED") {
            setHighValueTotal(latestCart.total);
          } else {
            errors.push(formatFriendlyError(pErr));
          }
        }
      }
      if (errors.length > 0) {
        setCartError(errors.join(" "));
      }
    } catch (err) {
      setCartError(formatFriendlyError(err));
    } finally {
      setReorderingId(null);
    }
  };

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
      setLockedSessionAllergens([]);
      setSoftSessionAllergens([]);
      setSessionMinPrice(null);
      setSessionBudgetCap(null);
      setSessionMaxEta(null);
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
    setPreview(null);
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
    setPendingSwitchLabel(null);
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
            if (reply.trim() === "Cart cleared.") {
              setPreview(null);
              setHighValueTotal(null);
            }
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
            if (!Array.isArray(nextCart.items) || nextCart.items.length === 0) {
              setPreview(null);
              setHighValueTotal(null);
            }
            if (Array.isArray(nextCart.excluded_allergens)) {
              setSessionAllergens(nextCart.excluded_allergens);
            }
            setSessionBudgetCap(
              typeof nextCart.budget_cap === "number" ? nextCart.budget_cap : null,
            );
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
              if (code === "DIFFERENT_RESTAURANT") {
                const raw = String(data.message ?? "");
                const m = raw.match(/Want to switch to (.+?)\?/i);
                setPendingSwitchLabel(m ? `Switch to ${m[1]}` : "Switch restaurant");
              }
              setChatError(friendly);
            }
          } else if (event === "done") {
            if (Array.isArray(data.session_allergens)) {
              setSessionAllergens(data.session_allergens.map(String));
            }
            if (Array.isArray(data.locked_session_allergens)) {
              setLockedSessionAllergens(data.locked_session_allergens.map(String));
            }
            if (Array.isArray(data.soft_session_allergens)) {
              setSoftSessionAllergens(data.soft_session_allergens.map(String));
            }
            if ("budget_cap" in data) {
              setSessionBudgetCap(typeof data.budget_cap === "number" ? data.budget_cap : null);
            }
            if ("min_price" in data) {
              setSessionMinPrice(typeof data.min_price === "number" ? data.min_price : null);
            }
            if ("max_eta_min" in data) {
              setSessionMaxEta(typeof data.max_eta_min === "number" ? data.max_eta_min : null);
            }
            if (data.no_llm_mode) {
              setNoLlmMode(true);
              setShowFilters(true);
            }
            if (readAloudRef.current && reply) {
              speakReply(reply);
            }
          }
        },
      );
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

  useEffect(() => {
    onRegisterMic?.(toggleMic);
  });

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const t = input.trim();
    if (!t) return;
    setInput("");
    void send(t);
  };

  const defaultAddr = isDefaultAddress(profile.address_text);

  const priceChipLabel =
    sessionMinPrice != null && sessionBudgetCap != null
      ? `₹${sessionMinPrice}–₹${sessionBudgetCap}`
      : sessionMinPrice != null
        ? `Above ₹${sessionMinPrice}`
        : sessionBudgetCap != null
          ? `Under ₹${sessionBudgetCap}`
          : null;

  const hasConstraintChips =
    sessionAllergens.length > 0 || priceChipLabel !== null || sessionMaxEta != null;

  const cartPanelContent = (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-bold text-ink">Live Cart</h2>
      </div>

      {!cart || cart.items.length === 0 ? (
        <div className="py-10 text-center space-y-1.5">
          <p className="text-xs font-semibold text-ink">Your cart is empty</p>
          <p className="text-[11px] text-muted">Pick a dish card to add items safely.</p>
        </div>
      ) : (
        <>
          <p className="text-xs font-semibold text-ink truncate">{cart.restaurant_name}</p>
          <ul className="text-xs space-y-2.5 border-y border-line py-3">
            {cart.items.map((it) => (
              <li key={it.dish_id} className="space-y-1.5">
                <div className="flex justify-between gap-2">
                  <span className="truncate font-medium text-ink">{it.name}</span>
                  <span className="font-bold text-ink shrink-0">₹{it.line_total}</span>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    aria-label={`Decrease quantity of ${it.name}`}
                    disabled={updatingCart || streaming || it.quantity <= 1}
                    onClick={() => void setItemQty(it.dish_id, it.quantity - 1)}
                    className="w-7 h-7 rounded-lg border border-line bg-surface-soft text-xs font-bold text-ink disabled:opacity-40"
                  >
                    −
                  </button>
                  <span className="w-5 text-center font-semibold text-ink">{it.quantity}</span>
                  <button
                    type="button"
                    aria-label={`Increase quantity of ${it.name}`}
                    disabled={updatingCart || streaming || it.quantity >= 20}
                    onClick={() => void setItemQty(it.dish_id, it.quantity + 1)}
                    className="w-7 h-7 rounded-lg border border-line bg-surface-soft text-xs font-bold text-ink disabled:opacity-40"
                  >
                    +
                  </button>
                  <button
                    type="button"
                    aria-label={`Remove ${it.name}`}
                    disabled={updatingCart || streaming}
                    onClick={() => void setItemQty(it.dish_id, 0)}
                    className="ml-auto text-[11px] font-semibold text-blocked hover:underline disabled:opacity-40"
                  >
                    Remove
                  </button>
                </div>
              </li>
            ))}
          </ul>
          <div className="flex justify-between text-base font-extrabold text-ink">
            <span>Total</span>
            <span>₹{cart.total}</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {cart.eta_minutes != null && (
              <span className="stat-chip">
                <ClockIcon /> ~{cart.eta_minutes} min
              </span>
            )}
            {cart.budget_cap != null && <span className="stat-chip">Cap ₹{cart.budget_cap}</span>}
          </div>
          {cart.warnings.map((w, i) => (
            <p key={i} className="text-xs text-allergen bg-allergen-bg p-2.5 rounded-xl font-medium">
              {w}
            </p>
          ))}
        </>
      )}
      {cartError && (
        <p role="alert" className="text-xs text-blocked bg-blocked-bg border border-blocked/20 rounded-xl p-2.5 font-medium">
          {cartError}
        </p>
      )}
    </div>
  );

  return (
    <div className="max-w-[1440px] mx-auto px-2 pt-2 lg:px-5 lg:pt-1 grid lg:grid-cols-[310px_1fr_320px] gap-4 overflow-x-hidden">
      {/* Left Orders Sidebar (Desktop) */}
      <aside className="hidden lg:flex flex-col card-panel p-4 h-[calc(100vh-88px)] overflow-hidden">
        <div className="flex items-center justify-between gap-2 mb-3">
          <h2 className="text-sm font-bold text-ink">Recent orders</h2>
          {profile.allergens.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded-full bg-allergen-bg text-allergen px-2.5 py-0.5 text-[10px] font-semibold truncate max-w-[160px]">
              No {profile.allergens[0].replace("_", " ")}
              {profile.allergens.length > 1 ? ` +${profile.allergens.length - 1}` : ""}
            </span>
          )}
        </div>
        <div className="flex-1 overflow-y-auto pr-0.5">
          <OrdersScreen
            compact
            onReorder={(id) => void handleReorder(id)}
            reorderingId={reorderingId}
          />
        </div>
      </aside>

      {/* Center Chat Panel */}
      <div className="flex flex-col card-panel min-h-[calc(100vh-92px)] lg:h-[calc(100vh-88px)] overflow-hidden">
        {/* Top panel bar — title & profile line shown only on mobile (desktop header already shows them) */}
        <div className="px-4 py-3 border-b border-line flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0 lg:invisible">
            <span className="lg:hidden w-8 h-8 rounded-xl bg-charcoal text-white flex items-center justify-center font-extrabold text-xs shrink-0">
              TG
            </span>
            <div className="min-w-0 lg:hidden">
              <p className="text-sm font-bold text-ink leading-tight truncate">Twiggy Genie</p>
              <p className="text-[11px] text-muted truncate">
                {profile.city} · <span className="capitalize">{profile.diet}</span>
                {profile.allergens.length > 0 ? ` · No ${profile.allergens.join(", ")}` : ""}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={toggleReadAloud}
              aria-pressed={readAloud}
              aria-label={readAloud ? "Turn spoken replies off" : "Turn spoken replies on"}
              title={readAloud ? "Spoken replies on" : "Spoken replies off"}
              className={`icon-btn ${readAloud ? "border-action text-action bg-action/5" : "text-muted"}`}
            >
              <VolumeIcon muted={!readAloud} />
            </button>
            <button
              type="button"
              onClick={() => setShowFilters((s) => !s)}
              aria-pressed={showFilters}
              aria-label={showFilters ? "Hide filters" : "Open filter mode"}
              title={showFilters ? "Hide filters" : "Filter mode"}
              className={`icon-btn ${showFilters ? "border-charcoal bg-charcoal text-white" : "text-ink"}`}
            >
              <FilterIcon />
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
              className="px-3 h-9 rounded-xl border border-line bg-surface hover:bg-surface-soft text-xs font-semibold text-ink disabled:opacity-40 transition"
            >
              {resetting ? "Resetting..." : "New order"}
            </button>
          </div>
        </div>

        {confirmNewOrder && (
          <div className="px-4 py-2.5 bg-allergen-bg border-b border-allergen/20 flex items-center justify-between gap-2 text-xs text-allergen">
            <span className="font-medium">This will clear your cart and start a new chat session.</span>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                disabled={resetting}
                onClick={() => setConfirmNewOrder(false)}
                className="px-3 py-1 rounded-full border border-allergen/30 bg-surface text-ink font-semibold"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={resetting}
                onClick={() => void performReset(true)}
                className="px-3 py-1 rounded-full bg-action hover:bg-action-hover text-white font-semibold disabled:opacity-50"
              >
                {resetting ? "Clearing..." : "Clear & start new"}
              </button>
            </div>
          </div>
        )}

        {(noLlmMode || showFilters) && (
          <div className="p-3 border-b border-line">
            <NoLLMFilterPanel onCartUpdate={setCart} />
          </div>
        )}

        {/* Messages stream */}
        <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-4">
          {messages.length === 0 && (
            <div className="py-10 sm:py-14 max-w-lg mx-auto text-center space-y-5">
              <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight leading-[1.12]">
                <span className="text-ink block">Tell Genie what you’re craving</span>
                <span className="text-muted font-semibold block mt-1">
                  safe, fast, and confirmed.
                </span>
              </h1>
              <div className="flex flex-wrap justify-center gap-2 pt-1">
                {usualOrder && (
                  <button
                    type="button"
                    disabled={reorderingId !== null}
                    onClick={() => void handleReorder(usualOrder.orderId)}
                    className="inline-flex items-center rounded-full border border-charcoal bg-charcoal text-white px-4 py-2 text-xs font-semibold hover:bg-charcoal-soft transition disabled:opacity-50"
                  >
                    {reorderingId === usualOrder.orderId
                      ? "Loading your usual..."
                      : `Your usual: ${usualOrder.summary} · ${usualOrder.restaurantName}`}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setInput("spicy veg dish under 300")}
                  className="rounded-full border border-line bg-surface-soft hover:bg-line/50 text-ink px-4 py-2 text-xs font-semibold transition"
                >
                  Spicy veg dish under ₹300
                </button>
                <button
                  type="button"
                  onClick={() => setInput("thali between 300 and 500")}
                  className="rounded-full border border-line bg-surface-soft hover:bg-line/50 text-ink px-4 py-2 text-xs font-semibold transition"
                >
                  Thali between ₹300 and ₹500
                </button>
                <button
                  type="button"
                  onClick={() => setInput("kuch spicy veg order karo")}
                  className="inline-flex items-center rounded-full border border-action/30 bg-action/10 text-ink px-4 py-2 text-xs font-semibold hover:bg-action/15 transition"
                >
                  Say it: &apos;kuch spicy veg order karo&apos;
                </button>
              </div>
              {(() => {
                const { contextLine, chips } = buildSuggestions(
                  getTimeBucket(getIstHour()),
                  weather,
                  profile.city,
                );
                return (
                  <div className="pt-2 space-y-2 max-w-lg mx-auto">
                    <div className="space-y-0.5">
                      <p className="text-[11px] font-semibold uppercase tracking-wide text-muted">
                        Suggested for now
                      </p>
                      <p className="text-xs text-muted">{contextLine}</p>
                    </div>
                    <div className="flex flex-wrap justify-center gap-2">
                      {chips.map((chip) => (
                        <button
                          key={chip.label}
                          type="button"
                          onClick={() => void send(chip.prompt)}
                          className="inline-flex items-center rounded-full border border-line bg-surface px-3.5 py-2 text-xs font-medium text-ink hover:bg-surface-soft focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action transition"
                        >
                          {chip.label}
                        </button>
                      ))}
                    </div>
                  </div>
                );
              })()}
            </div>
          )}

          {messages.map((m) => (
            <div
              key={m.id}
              className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}
            >
              <div
                className={`max-w-[88%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap ${
                  m.role === "user"
                    ? "bg-charcoal text-white rounded-br-md"
                    : "bg-surface-soft text-ink border border-line rounded-bl-md"
                }`}
              >
                {m.content
                  ? renderSafeMarkdown(m.content)
                  : streaming && m.role === "assistant"
                    ? "Thinking..."
                    : ""}
              </div>

              {m.toolTrace && m.toolTrace.length > 0 && (
                <details className="mt-1.5 max-w-[88%] text-xs text-muted bg-surface border border-line rounded-2xl px-3 py-1.5">
                  <summary className="cursor-pointer font-semibold text-ink select-none">
                    Steps ({m.toolTrace.length})
                  </summary>
                  <ul className="mt-2 space-y-1.5 pb-1">
                    {m.toolTrace.map((t, idx) => (
                      <li key={idx} className="flex items-start gap-2 text-[11px]">
                        <span
                          className={`px-1.5 py-0.5 rounded-full text-[10px] font-bold shrink-0 ${
                            t.is_error
                              ? "bg-blocked-bg text-blocked"
                              : "bg-safe-bg text-safe"
                          }`}
                        >
                          {t.is_error ? "Blocked" : "OK"}
                        </span>
                        <span className="text-ink">{humanizeToolEntry(t)}</span>
                      </li>
                    ))}
                  </ul>
                </details>
              )}

              {m.options && m.options.length > 0 && (
                <div className="mt-2.5 grid sm:grid-cols-2 gap-2.5 w-full max-w-[96%]">
                  {m.options.map((opt) => {
                    const tile = getCuisineTile(opt.name, opt.restaurant_name);
                    return (
                      <button
                        key={opt.dish_id}
                        type="button"
                        disabled={streaming}
                        onClick={() =>
                          void send(`add ${opt.dish_id}`, {
                            label: `${opt.name} from ${opt.restaurant_name}`,
                          })
                        }
                        className="group text-left bg-surface border border-line hover:border-ink/40 rounded-card p-3.5 shadow-soft transition disabled:opacity-50 flex gap-3"
                      >
                        <div
                          className={`w-12 h-12 rounded-tile shrink-0 flex items-center justify-center ${tile.bg} ${tile.fg}`}
                        >
                          {tile.icon}
                        </div>
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex items-start justify-between gap-2">
                            <p className="text-xs font-bold text-ink truncate">{opt.name}</p>
                            <span className="text-[10px] font-mono text-muted shrink-0">
                              {opt.dish_id}
                            </span>
                          </div>
                          <p className="text-[11px] text-muted truncate">{opt.restaurant_name}</p>
                          <div className="flex flex-wrap items-center gap-1 pt-0.5">
                            <span className="stat-chip font-bold">₹{opt.price}</span>
                            {opt.spice_level != null && (
                              <span className="stat-chip">
                                <FlameIcon /> {opt.spice_level}/5
                              </span>
                            )}
                            {opt.eta_minutes != null && (
                              <span className="stat-chip">
                                <ClockIcon /> {opt.eta_minutes}m
                              </span>
                            )}
                            {opt.allergens && opt.allergens.length > 0 && (
                              <span className="inline-flex items-center rounded-full bg-allergen-bg text-allergen px-2 py-0.5 text-[10px] font-semibold">
                                Contains {opt.allergens.map((a) => a.replace("_", " ")).join(", ")}
                              </span>
                            )}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}

              {m.orderId && (
                <div className="mt-2.5 w-full max-w-[96%]">
                  <OrderTrackingCard orderId={m.orderId} />
                </div>
              )}
            </div>
          ))}

          {defaultAddr && !addrNoticeDismissed && (
            <div className="text-xs text-allergen bg-allergen-bg border border-allergen/25 rounded-2xl px-3.5 py-2.5 flex items-center justify-between gap-2">
              <span className="font-medium">
                Using default delivery address.{" "}
                {onOpenProfile && (
                  <button
                    type="button"
                    onClick={onOpenProfile}
                    className="underline font-bold"
                  >
                    Update in Profile
                  </button>
                )}
              </span>
              <button
                type="button"
                aria-label="Dismiss address notice"
                onClick={() => setAddrNoticeDismissed(true)}
                className="p-1 text-allergen hover:opacity-70"
              >
                <CloseIcon className="w-3.5 h-3.5" />
              </button>
            </div>
          )}

          {highValueTotal !== null && (
            <div className="rounded-card border-2 border-allergen/40 bg-allergen-bg p-4 space-y-2.5">
              <h3 className="text-sm font-bold text-allergen">High-value order confirmation</h3>
              <p className="text-xs text-ink">
                Your order total (<strong>₹{highValueTotal}</strong>) exceeds ₹2,000. Please
                confirm this amount explicitly before generating your final order preview.
              </p>
              <button
                type="button"
                disabled={updatingCart || streaming}
                onClick={() => void acknowledgeHighValue()}
                className="px-4 py-2 text-xs font-semibold rounded-full bg-action hover:bg-action-hover text-white disabled:opacity-50"
              >
                {updatingCart ? "Confirming..." : `Yes, confirm ₹${highValueTotal}`}
              </button>
            </div>
          )}

          {/* Dark charcoal Order Preview Card with orange Confirm & place button */}
          {(preview || updatingCart) && cart && cart.items.length > 0 && (
            <div
              ref={previewCardRef}
              className={`lg:static sticky bottom-0 z-10 rounded-card bg-charcoal text-white p-5 shadow-soft space-y-3.5 ${
                highlightConfirm ? "ring-4 ring-action/60" : ""
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold text-white">Order preview</h3>
                  {preview && (
                    <p className="text-xs text-charcoal-muted mt-0.5">
                      <strong className="text-white">{preview.snapshot.restaurant_name}</strong> →{" "}
                      {preview.snapshot.address_snapshot}
                    </p>
                  )}
                </div>
                <span className="inline-flex items-center gap-1 rounded-full bg-charcoal-soft text-white px-2.5 py-1 text-[11px] font-semibold shrink-0">
                  <ClockIcon />
                  {updatingCart ? "Updating..." : `~${preview?.eta_minutes ?? 0} min`}
                </span>
              </div>

              <ul className="text-xs space-y-2 border-y border-white/10 py-3">
                {(preview?.snapshot.items ?? cart?.items ?? []).map((it) => (
                  <li key={it.dish_id} className="flex items-center justify-between gap-2">
                    <span className="truncate text-white font-medium">{it.name}</span>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        aria-label={`Decrease quantity of ${it.name}`}
                        disabled={updatingCart || streaming || it.quantity <= 1}
                        onClick={() => void setItemQty(it.dish_id, it.quantity - 1)}
                        className="w-7 h-7 rounded-lg bg-charcoal-soft text-white text-xs font-bold disabled:opacity-40"
                      >
                        −
                      </button>
                      <span className="w-5 text-center font-semibold">{it.quantity}</span>
                      <button
                        type="button"
                        aria-label={`Increase quantity of ${it.name}`}
                        disabled={updatingCart || streaming || it.quantity >= 20}
                        onClick={() => void setItemQty(it.dish_id, it.quantity + 1)}
                        className="w-7 h-7 rounded-lg bg-charcoal-soft text-white text-xs font-bold disabled:opacity-40"
                      >
                        +
                      </button>
                      <button
                        type="button"
                        aria-label={`Remove ${it.name}`}
                        disabled={updatingCart || streaming}
                        onClick={() => void setItemQty(it.dish_id, 0)}
                        className="w-7 h-7 rounded-lg bg-white/10 hover:bg-blocked text-white text-xs disabled:opacity-40"
                      >
                        ×
                      </button>
                      <span className="w-12 text-right font-bold">₹{it.line_total}</span>
                    </div>
                  </li>
                ))}
              </ul>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <span className="block text-[10px] uppercase tracking-wider text-charcoal-muted">
                    Total
                  </span>
                  <span className="text-xl font-extrabold text-white">
                    ₹{preview?.total ?? cart?.total ?? 0}
                  </span>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={streaming || updatingCart}
                    onClick={() => {
                      setPreview(null);
                      setHighValueTotal(null);
                      void send("cancel", { label: "Cancel" });
                    }}
                    className="px-4 py-2 text-xs font-semibold rounded-full bg-charcoal-soft hover:bg-white/15 text-white disabled:opacity-50"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={
                      streaming ||
                      updatingCart ||
                      !preview ||
                      !cart ||
                      cart.items.length === 0 ||
                      highValueTotal !== null
                    }
                    onClick={() =>
                      void send("", {
                        confirm: true,
                        confirmationId: preview?.confirmation_id,
                        label: "Confirm order",
                      })
                    }
                    className={`px-5 py-2 text-xs font-semibold rounded-full bg-action hover:bg-action-hover text-white disabled:opacity-50 flex items-center gap-1.5 ${
                      highlightConfirm ? "ring-4 ring-white/50 animate-pulse" : ""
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
            <div
              role="alert"
              className="text-xs text-blocked bg-blocked-bg border border-blocked/20 rounded-2xl px-3.5 py-2.5 font-medium space-y-2"
            >
              <p>{cartError || chatError}</p>
              {pendingSwitchLabel && (
                <button
                  type="button"
                  disabled={streaming}
                  onClick={() => void send("replace cart")}
                  className="inline-flex items-center rounded-full bg-action hover:bg-action-hover text-white px-3.5 py-1.5 text-[11px] font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-action disabled:opacity-50"
                >
                  {pendingSwitchLabel}
                </button>
              )}
            </div>
          )}
          <div ref={endRef} />
        </div>

        {/* Active session constraint chips + persistent allergen alert strip above input */}
        {(() => {
          const classified = classifySessionAllergens({
            profileAllergens: profile.allergens,
            sessionAllergens,
            lockedAllergens: lockedSessionAllergens,
            softAllergens: softSessionAllergens,
          });
          const hasAnyChip =
            classified.profilePassive.length > 0 ||
            priceChipLabel != null ||
            sessionMaxEta != null;
          const hasStrip = classified.soft.length > 0 || classified.locked.length > 0;
          if (!hasAnyChip && !hasStrip && !hasConstraintChips) return null;
          return (
            <>
              {hasStrip && (
                <div
                  role="status"
                  aria-live="polite"
                  className="px-4 py-2 bg-allergen-bg border-t border-allergen/25 text-ink text-xs flex flex-col gap-1.5"
                >
                  {classified.locked.length > 0 && (
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">
                        {classified.locked.map(capitalizeAllergen).join(", ")} is excluded because
                        of an allergy you mentioned. Allergies can only be changed in Profile.
                      </span>
                      {onOpenProfile && (
                        <button
                          type="button"
                          onClick={onOpenProfile}
                          className="shrink-0 rounded-full border border-allergen/40 bg-surface px-2.5 py-0.5 text-[11px] font-semibold text-allergen hover:bg-surface-soft focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-allergen"
                        >
                          Open Profile
                        </button>
                      )}
                    </div>
                  )}
                  {classified.soft.length > 0 && (
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">
                        {classified.hasSplit
                          ? `${classified.soft.map(capitalizeAllergen).join(", ")} is filtered out for this chat (from what you said).`
                          : `${classified.soft.map(capitalizeAllergen).join(", ")} is excluded for this chat.`}
                      </span>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {classified.soft.map((a) => {
                          const label = displayAllergen(a);
                          const btnText = classified.hasSplit
                            ? "Remove filter"
                            : `Allow ${label}`;
                          return (
                            <button
                              key={a}
                              type="button"
                              disabled={streaming}
                              onClick={() => void send(`allow ${label}`)}
                              className="shrink-0 rounded-full border border-allergen/40 bg-surface px-2.5 py-0.5 text-[11px] font-semibold text-allergen hover:bg-surface-soft focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-allergen disabled:opacity-50"
                            >
                              {btnText}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
              {hasAnyChip && (
                <div
                  aria-label="Active session constraints"
                  className="px-4 pt-2.5 pb-1 bg-surface border-t border-line flex flex-wrap items-center gap-1.5"
                >
                  {classified.profilePassive.map((a) => (
                    <span
                      key={a}
                      title="Locked by your profile"
                      className="inline-flex items-center rounded-full bg-allergen-bg text-allergen px-2.5 py-0.5 text-[11px] font-semibold"
                    >
                      No {displayAllergen(a)}
                    </span>
                  ))}
                  {priceChipLabel && <span className="stat-chip">{priceChipLabel}</span>}
                  {sessionMaxEta != null && (
                    <span className="stat-chip">
                      <ClockIcon /> Within {sessionMaxEta} min
                    </span>
                  )}
                </div>
              )}
            </>
          );
        })()}

        {/* Voice status bar (exact existing behaviour) */}
        {(listening || voiceNotice || pendingVoiceSend) && (
          <div
            role="status"
            className="px-4 py-2 bg-surface-soft border-t border-line text-xs flex items-center justify-between gap-2"
          >
            {listening && (
              <span className="inline-flex items-center gap-1.5 text-blocked font-semibold">
                <span className="w-2 h-2 rounded-full bg-blocked animate-pulse" aria-hidden="true" />
                Listening (en-IN)...
              </span>
            )}
            {!listening && pendingVoiceSend && (
              <span className="text-ink truncate">
                Sending in 1.5s: <strong>{pendingVoiceSend}</strong>
              </span>
            )}
            {!listening && !pendingVoiceSend && voiceNotice && (
              <span className="text-allergen font-semibold">{voiceNotice}</span>
            )}
            {pendingVoiceSend && (
              <button
                type="button"
                onClick={cancelVoiceCountdown}
                className="shrink-0 text-xs font-bold text-action hover:underline"
              >
                Cancel
              </button>
            )}
          </div>
        )}

        {/* Input bar */}
        <form onSubmit={onSubmit} className="p-3 border-t border-line flex items-center gap-2 bg-surface">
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
            className="flex-1 rounded-full border border-line bg-surface-soft px-4 py-2.5 text-sm text-ink placeholder:text-muted"
          />
          {voiceSupported && (
            <button
              type="button"
              disabled={streaming}
              onClick={toggleMic}
              aria-label={listening ? "Stop listening" : "Start voice input"}
              aria-pressed={listening}
              className={`hidden lg:inline-flex items-center justify-center w-10 h-10 rounded-full border transition disabled:opacity-40 ${
                listening
                  ? "bg-blocked border-blocked text-white"
                  : "bg-charcoal border-charcoal text-white hover:bg-charcoal-soft"
              }`}
            >
              {listening ? <StopIcon className="w-4 h-4" /> : <MicIcon className="w-4 h-4" />}
            </button>
          )}
          <button
            type="submit"
            disabled={streaming || !input.trim()}
            aria-label="Send message"
            className="inline-flex items-center justify-center gap-1.5 bg-action hover:bg-action-hover disabled:opacity-40 text-white text-sm font-semibold px-4 h-10 rounded-full transition"
          >
            <SendIcon className="w-4 h-4" />
            <span className="hidden sm:inline">{streaming ? "..." : "Send"}</span>
          </button>
        </form>
      </div>

      {/* Desktop Live Cart Panel */}
      <aside className="hidden lg:block card-panel p-5 h-fit sticky top-4">
        {cartPanelContent}
      </aside>

      {/* Mobile Cart Drawer */}
      {mobileCartOpen && (
        <div className="lg:hidden fixed inset-0 z-40 flex flex-col justify-end" role="dialog" aria-modal="true" aria-label="Live cart">
          <button
            type="button"
            aria-label="Close cart drawer"
            onClick={onCloseMobileCart}
            className="flex-1 bg-ink/40 backdrop-blur-[1px]"
          />
          <div className="bg-surface rounded-t-[28px] p-5 max-h-[75vh] overflow-y-auto shadow-soft space-y-3">
            <div className="flex justify-center pb-1">
              <span className="w-10 h-1 rounded-full bg-line" aria-hidden="true" />
            </div>
            {cartPanelContent}
            <button
              type="button"
              onClick={onCloseMobileCart}
              className="w-full py-2.5 rounded-full bg-charcoal text-white text-xs font-semibold flex items-center justify-center gap-1.5"
            >
              <PlusIcon className="w-3.5 h-3.5 rotate-45" /> Done
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
