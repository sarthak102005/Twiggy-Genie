export const DIETS = ["veg", "eggetarian", "jain", "nonveg"] as const;
export const ALLERGENS = [
  "dairy",
  "gluten",
  "soy",
  "peanut",
  "tree_nut",
  "egg",
  "shellfish",
] as const;
export const CITIES = [
  "Bengaluru",
  "Chennai",
  "Delhi",
  "Hyderabad",
  "Mumbai",
  "Pune",
] as const;

export interface Profile {
  user_id: string;
  email: string;
  is_eval: boolean;
  city: string;
  address_text: string;
  lat: number | null;
  lng: number | null;
  diet: string;
  allergens: string[];
  default_budget: number | null;
}

export interface CartItem {
  dish_id: string;
  name: string;
  unit_price: number;
  quantity: number;
  line_total: number;
  veg_type: string;
  allergens: string[];
}

export interface CartData {
  version: number;
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartItem[];
  total: number;
  eta_minutes: number | null;
  budget_cap: number | null;
  excluded_allergens: string[];
  warnings: string[];
}

export interface PreviewData {
  confirmation_id: string;
  expires_at: string;
  total: number;
  eta_minutes: number;
  cart_version: number;
  snapshot: {
    restaurant_id: string;
    restaurant_name: string;
    address_snapshot: string;
    total: number;
    eta_minutes: number;
    items: Array<{
      dish_id: string;
      name: string;
      unit_price: number;
      quantity: number;
      line_total: number;
    }>;
  };
}

export interface DishOption {
  dish_id: string;
  name: string;
  restaurant_id: string;
  restaurant_name: string;
  price: number;
  spice_level?: number | null;
  eta_minutes?: number | null;
  allergens?: string[];
}

export interface ToolTraceEntry {
  tool: string;
  arguments?: Record<string, unknown>;
  is_error?: boolean;
  result?: unknown;
}

export interface ChatMsg {
  id: string;
  role: "user" | "assistant";
  content: string;
  toolTrace?: ToolTraceEntry[];
  options?: DishOption[];
  orderId?: string;
}

export interface OrderSummary {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: string;
  total: number;
  placed_at: string;
}

export interface OrderDetail {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: string;
  total: number;
  eta_minutes: number | null;
  remaining_minutes?: number | null;
  placed_at: string;
  cancelled_at: string | null;
  timeline: Array<{ status: string; reached: boolean; at: string }>;
  items: Array<{ dish_id: string; name: string; unit_price: number; quantity: number }>;
}

export interface SearchRestaurant {
  id: string;
  name: string;
  subtitle: string;
  cuisine: string;
  rating: number;
  is_open: boolean;
  eta_minutes: number;
  matching_dishes: Array<{
    id: string;
    name: string;
    veg_type: string;
    spice_level: number;
    price: number;
    eta_minutes: number | null;
  }>;
}
