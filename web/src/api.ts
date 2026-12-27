import type {
  CartData,
  OrderDetail,
  OrderSummary,
  PreviewData,
  Profile,
  SearchRestaurant,
} from "./types";

export class ApiError extends Error {
  code?: string;
  hint?: string;
  constructor(message: string, code?: string, hint?: string) {
    super(message);
    this.code = code;
    this.hint = hint;
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({ message: res.statusText }));
    throw new ApiError(
      body.message || body.detail || `Request failed (${res.status})`,
      body.code,
      body.hint,
    );
  }
  return res.json() as Promise<T>;
}

export const api = {
  getProfile: () => req<Profile>("/api/me/profile"),
  updateProfile: (data: Partial<Profile>) =>
    req<Profile>("/api/me/profile", { method: "PUT", body: JSON.stringify(data) }),
  signup: (data: {
    email: string;
    password: string;
    city: string;
    address_text: string;
    diet: string;
    allergens: string[];
    default_budget: number | null;
  }) => req<Profile>("/api/auth/signup", { method: "POST", body: JSON.stringify(data) }),
  login: (email: string, password: string) =>
    req<Profile>("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  logout: () => req<{ status: string }>("/api/auth/logout", { method: "POST" }),
  mcpTokenStatus: () => req<{ active_count: number }>("/api/me/mcp-token"),
  createMcpToken: () => req<{ token: string }>("/api/me/mcp-token", { method: "POST" }),
  revokeMcpTokens: () => req<{ revoked: number }>("/api/me/mcp-token", { method: "DELETE" }),
  getCart: () => req<CartData>("/api/cart"),
  mutateCart: (body: {
    dish_id: string;
    quantity: number;
    mode?: "add" | "set";
    replace_cart?: boolean;
  }) => req<CartData>("/api/cart", { method: "POST", body: JSON.stringify(body) }),
  previewOrder: (acknowledgeHighValue = false) =>
    req<PreviewData>("/api/cart/preview", {
      method: "POST",
      body: JSON.stringify({ acknowledge_high_value: acknowledgeHighValue }),
    }),
  searchRestaurants: (params: URLSearchParams) =>
    req<{ restaurants: SearchRestaurant[] }>(`/api/restaurants?${params.toString()}`),
  listOrders: () => req<{ orders: OrderSummary[] }>("/api/orders"),
  getOrder: (id: string) => req<OrderDetail>(`/api/orders/${encodeURIComponent(id)}`),
  cancelOrder: (id: string) =>
    req<{ order_id: string; status: string }>(`/api/orders/${encodeURIComponent(id)}/cancel`, {
      method: "POST",
    }),
  getChatHistory: () =>
    req<{
      session_id: string;
      session_allergens?: string[];
      locked_session_allergens?: string[];
      soft_session_allergens?: string[];
      budget_cap?: number | null;
      messages: Array<{ id: string; role: "user" | "assistant"; content: string; tool_trace?: unknown[] }>;
    }>("/api/chat/history"),
  resetChat: (clearCart: boolean) =>
    req<{
      session_id: string;
      session_allergens: string[];
      locked_session_allergens?: string[];
      soft_session_allergens?: string[];
      budget_cap: number | null;
      cart: CartData;
    }>("/api/chat/reset", {
      method: "POST",
      body: JSON.stringify({ clear_cart: clearCart }),
    }),
};

export interface SSEEvent {
  event: string;
  data: Record<string, unknown>;
}

/** Stream POST /api/chat SSE events using fetch + ReadableStream. */
export async function streamChat(
  body: { message: string; confirm?: boolean; confirmation_id?: string },
  onEvent: (ev: SSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch("/api/chat", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) {
    throw new Error(`Chat request failed (${res.status})`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() ?? "";
    for (const chunk of chunks) {
      let ev = "message";
      let dataStr = "";
      for (const line of chunk.split("\n")) {
        if (line.startsWith("event: ")) ev = line.slice(7).trim();
        else if (line.startsWith("data: ")) dataStr += line.slice(6);
      }
      if (dataStr) {
        try {
          onEvent({ event: ev, data: JSON.parse(dataStr) as Record<string, unknown> });
        } catch {
          // ignore malformed SSE line
        }
      }
    }
  }
}
