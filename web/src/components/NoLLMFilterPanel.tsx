import { useState, type FormEvent } from "react";
import { api } from "../api";
import type { CartData, SearchRestaurant } from "../types";
import { PlusIcon } from "./Icons";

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
    <section className="rounded-tile border border-line bg-surface-soft p-4 space-y-3">
      <div>
        <h3 className="text-xs font-bold text-ink">Direct filter mode</h3>
        <p className="text-[11px] text-muted">
          Search dishes directly through the same safe policy layer.
        </p>
      </div>
      <form onSubmit={search} className="grid grid-cols-2 sm:grid-cols-3 gap-2">
        <input
          aria-label="Cuisine"
          placeholder="Cuisine"
          value={cuisine}
          onChange={(e) => setCuisine(e.target.value)}
          className="rounded-xl border border-line px-3 py-2 text-xs bg-surface text-ink placeholder:text-muted"
        />
        <input
          aria-label="Max price"
          type="number"
          placeholder="Max ₹"
          value={maxPrice}
          onChange={(e) => setMaxPrice(e.target.value)}
          className="rounded-xl border border-line px-3 py-2 text-xs bg-surface text-ink placeholder:text-muted"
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
          className="rounded-xl border border-line px-3 py-2 text-xs bg-surface text-ink placeholder:text-muted"
        />
        <input
          aria-label="Max ETA minutes"
          type="number"
          placeholder="Max ETA (min)"
          value={maxEta}
          onChange={(e) => setMaxEta(e.target.value)}
          className="rounded-xl border border-line px-3 py-2 text-xs bg-surface text-ink placeholder:text-muted"
        />
        <input
          aria-label="Min spice (0-5)"
          type="number"
          min="0"
          max="5"
          placeholder="Min spice (0-5)"
          value={minSpice}
          onChange={(e) => setMinSpice(e.target.value)}
          className="rounded-xl border border-line px-3 py-2 text-xs bg-surface text-ink placeholder:text-muted"
        />
        <label className="flex items-center gap-2 text-xs text-ink font-medium px-2">
          <input
            type="checkbox"
            checked={vegOnly}
            onChange={(e) => setVegOnly(e.target.checked)}
            className="accent-action"
          />
          Veg only
        </label>
        <button
          type="submit"
          disabled={loading}
          className="col-span-2 sm:col-span-3 bg-charcoal hover:bg-charcoal-soft text-white text-xs font-semibold py-2 rounded-full disabled:opacity-50 transition"
        >
          {loading ? "Searching..." : "Search safe dishes"}
        </button>
      </form>

      {error && (
        <p role="alert" className="text-xs text-blocked bg-blocked-bg rounded-xl px-3 py-1.5 font-medium">
          {error}
        </p>
      )}

      {results.length > 0 && (
        <div className="space-y-2">
          {results.map((r) => (
            <div key={r.id} className="bg-surface rounded-tile border border-line p-3 space-y-2">
              <div className="flex justify-between text-xs">
                <span className="font-semibold text-ink">{r.name}</span>
                <span className="text-muted">{r.is_open ? `${r.rating}★` : "Closed"}</span>
              </div>
              {r.matching_dishes.map((d) => (
                <div key={d.id} className="flex items-center justify-between gap-2 text-xs border-t border-line pt-2">
                  <span className="text-ink">
                    {d.name} · <span className="text-muted">₹{d.price} · spice {d.spice_level}/5</span>
                    {d.eta_minutes != null ? <span className="text-muted"> · {d.eta_minutes}m</span> : ""}
                  </span>
                  <button
                    type="button"
                    disabled={!r.is_open}
                    onClick={() => add(d.id)}
                    className="inline-flex items-center gap-1 bg-action hover:bg-action-hover text-white px-3 py-1 rounded-full text-[11px] font-semibold disabled:opacity-40"
                  >
                    <PlusIcon className="w-3 h-3" /> Add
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
