import { useState, type FormEvent } from "react";
import { api } from "../api";
import type { CartData, SearchRestaurant } from "../types";

export function NoLLMFilterPanel({
  onCartUpdate,
}: {
  onCartUpdate: (cart: CartData) => void;
}) {
  const [cuisine, setCuisine] = useState("");
  const [vegOnly, setVegOnly] = useState(false);
  const [maxPrice, setMaxPrice] = useState("");
  const [minRating, setMinRating] = useState("");
  const [maxEta, setMaxEta] = useState("");
  const [minSpice, setMinSpice] = useState("");
  const [results, setResults] = useState<SearchRestaurant[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const search = async (e: FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    const params = new URLSearchParams();
    if (cuisine.trim()) params.set("cuisine", cuisine.trim());
    if (vegOnly) params.set("veg_only", "true");
    if (maxPrice) params.set("max_price", maxPrice);
    if (minRating) params.set("min_rating", minRating);
    if (maxEta) params.set("max_eta", maxEta);
    if (minSpice) params.set("min_spice", minSpice);
    params.set("limit", "5");
    try {
      const r = await api.searchRestaurants(params);
      setResults(r.restaurants);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed");
    } finally {
      setLoading(false);
    }
  };

  const add = async (dishId: string) => {
    setError(null);
    try {
      const cart = await api.mutateCart({ dish_id: dishId, quantity: 1 });
      onCartUpdate(cart);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add dish");
    }
  };

  return (
    <section className="rounded-xl border border-amber-300 bg-amber-50 p-4 space-y-3">
      <div>
        <h3 className="text-sm font-semibold text-amber-900">Filter mode (no-LLM fallback)</h3>
        <p className="text-xs text-amber-800">
          AI models are temporarily unavailable. Use these filters directly over the same safe policy layer.
        </p>
      </div>
      <form onSubmit={search} className="grid grid-cols-2 sm:grid-cols-3 gap-2">
        <input
          aria-label="Cuisine"
          placeholder="Cuisine"
          value={cuisine}
          onChange={(e) => setCuisine(e.target.value)}
          className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white"
        />
        <input
          aria-label="Max price"
          type="number"
          placeholder="Max ₹"
          value={maxPrice}
          onChange={(e) => setMaxPrice(e.target.value)}
          className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white"
        />
        <input
          aria-label="Min rating"
          type="number"
          step="0.1"
          min="0"
          max="5"
          placeholder="Min rating"
          value={minRating}
          onChange={(e) => setMinRating(e.target.value)}
          className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white"
        />
        <input
          aria-label="Max ETA minutes"
          type="number"
          placeholder="Max ETA (min)"
          value={maxEta}
          onChange={(e) => setMaxEta(e.target.value)}
          className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white"
        />
        <input
          aria-label="Min spice (0-5)"
          type="number"
          min="0"
          max="5"
          placeholder="Min spice (0-5)"
          value={minSpice}
          onChange={(e) => setMinSpice(e.target.value)}
          className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white"
        />
        <label className="flex items-center gap-1.5 text-xs text-slate-800 px-1">
          <input type="checkbox" checked={vegOnly} onChange={(e) => setVegOnly(e.target.checked)} />
          Veg only
        </label>
        <button
          type="submit"
          disabled={loading}
          className="col-span-2 sm:col-span-3 bg-slate-900 text-white text-xs font-medium py-1.5 rounded-md disabled:opacity-50"
        >
          {loading ? "Searching..." : "Search safe dishes"}
        </button>
      </form>

      {error && <p className="text-xs text-red-700">{error}</p>}

      {results.length > 0 && (
        <div className="space-y-2">
          {results.map((r) => (
            <div key={r.id} className="bg-white rounded-lg border border-slate-200 p-2.5 space-y-1.5">
              <div className="flex justify-between text-xs">
                <span className="font-semibold">{r.name}</span>
                <span className="text-slate-500">{r.is_open ? `${r.rating}★` : "Closed"}</span>
              </div>
              {r.matching_dishes.map((d) => (
                <div key={d.id} className="flex items-center justify-between text-xs border-t pt-1.5">
                  <span>
                    {d.name} · ₹{d.price} · spice {d.spice_level}/5
                    {d.eta_minutes != null ? ` · ${d.eta_minutes}m` : ""}
                  </span>
                  <button
                    type="button"
                    disabled={!r.is_open}
                    onClick={() => add(d.id)}
                    className="bg-orange-600 text-white px-2.5 py-1 rounded text-[11px] disabled:opacity-40"
                  >
                    Add
                  </button>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
