import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { ALLERGENS, CITIES, DIETS, type Profile } from "../types";
import { LogoutIcon, ShieldIcon } from "./Icons";

export function ProfileScreen({
  profile,
  onUpdate,
  onLogout,
}: {
  profile: Profile;
  onUpdate: (p: Profile) => void;
  onLogout?: () => void;
}) {
  const [city, setCity] = useState(profile.city);
  const [address, setAddress] = useState(profile.address_text);
  const [diet, setDiet] = useState(profile.diet);
  const [allergens, setAllergens] = useState<string[]>(profile.allergens);
  const [budget, setBudget] = useState(profile.default_budget ? String(profile.default_budget) : "");
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [activeTokens, setActiveTokens] = useState<number>(0);
  const [newToken, setNewToken] = useState<string | null>(null);

  useEffect(() => {
    api.mcpTokenStatus().then((r) => setActiveTokens(r.active_count)).catch(() => undefined);
  }, []);

  const toggleAllergen = (a: string) =>
    setAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));

  const onSave = async (e: FormEvent) => {
    e.preventDefault();
    setStatus(null);
    setError(null);
    setBusy(true);
    try {
      const updated = await api.updateProfile({
        city,
        address_text: address,
        diet,
        allergens,
        default_budget: budget ? Number(budget) : null,
      });
      onUpdate(updated);
      setStatus("Profile saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save profile");
    } finally {
      setBusy(false);
    }
  };

  const generateToken = async () => {
    setError(null);
    try {
      const r = await api.createMcpToken();
      setNewToken(r.token);
      setActiveTokens((c) => c + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not generate token");
    }
  };

  const revokeTokens = async () => {
    setError(null);
    try {
      await api.revokeMcpTokens();
      setNewToken(null);
      setActiveTokens(0);
      setStatus("All MCP tokens revoked.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not revoke tokens");
    }
  };

  return (
    <div className="max-w-2xl mx-auto space-y-5">
      <section className="card-panel p-6">
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="inline-flex items-center gap-1.5 rounded-full bg-safe-bg text-safe px-2.5 py-0.5 text-[11px] font-semibold mb-2">
              <ShieldIcon className="w-3 h-3" />
              Permanent safety rules
            </div>
            <h2 className="text-xl font-bold tracking-tight text-ink">Profile & dietary guardrails</h2>
            <p className="text-xs text-muted mt-1">
              Diet and allergens are enforced deterministically on every search, cart add, preview, and order.
            </p>
          </div>
          {onLogout && (
            <button
              type="button"
              onClick={onLogout}
              className="lg:hidden icon-btn text-muted hover:text-blocked"
              aria-label="Log out"
              title="Log out"
            >
              <LogoutIcon />
            </button>
          )}
        </div>

        <form onSubmit={onSave} className="mt-5 space-y-4">
          <div className="grid sm:grid-cols-2 gap-3">
            <div>
              <label htmlFor="prof-city" className="block text-xs font-semibold text-ink mb-1">
                City
              </label>
              <select
                id="prof-city"
                value={city}
                onChange={(e) => setCity(e.target.value)}
                className="w-full rounded-xl border border-line bg-surface-soft px-3 py-2.5 text-sm text-ink"
              >
                {CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="prof-diet" className="block text-xs font-semibold text-ink mb-1">
                Diet
              </label>
              <select
                id="prof-diet"
                value={diet}
                onChange={(e) => setDiet(e.target.value)}
                className="w-full rounded-xl border border-line bg-surface-soft px-3 py-2.5 text-sm text-ink capitalize"
              >
                {DIETS.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label htmlFor="prof-addr" className="block text-xs font-semibold text-ink mb-1">
              Delivery address (never sent to any LLM)
            </label>
            <input
              id="prof-addr"
              type="text"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="w-full rounded-xl border border-line bg-surface-soft px-3.5 py-2.5 text-sm text-ink"
            />
            {/^default address|^eval address/i.test(address.trim()) && (
              <p className="text-xs text-allergen bg-allergen-bg border border-allergen/20 rounded-xl px-3 py-2 mt-2 font-medium">
                You are still using the default placeholder address. Please update it before ordering.
              </p>
            )}
          </div>

          <div>
            <span className="block text-xs font-semibold text-ink mb-1.5">Allergens</span>
            <div className="flex flex-wrap gap-2">
              {ALLERGENS.map((a) => (
                <button
                  key={a}
                  type="button"
                  aria-pressed={allergens.includes(a)}
                  onClick={() => toggleAllergen(a)}
                  className={`px-3.5 py-1.5 rounded-full text-xs font-semibold border transition ${
                    allergens.includes(a)
                      ? "bg-allergen-bg text-allergen border-allergen/40"
                      : "bg-surface text-muted border-line hover:text-ink"
                  }`}
                >
                  {a.replace("_", " ")}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label htmlFor="prof-budget" className="block text-xs font-semibold text-ink mb-1">
              Default budget (₹, soft warning only)
            </label>
            <input
              id="prof-budget"
              type="number"
              min={50}
              value={budget}
              onChange={(e) => setBudget(e.target.value)}
              className="w-full sm:w-48 rounded-xl border border-line bg-surface-soft px-3.5 py-2.5 text-sm text-ink"
            />
          </div>

          {status && (
            <p className="text-xs text-safe bg-safe-bg rounded-xl px-3 py-2 font-medium">{status}</p>
          )}
          {error && (
            <p role="alert" className="text-xs text-blocked bg-blocked-bg rounded-xl px-3 py-2 font-medium">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={busy}
            className="bg-action hover:bg-action-hover disabled:opacity-50 text-white text-sm font-semibold px-6 py-2.5 rounded-full transition"
          >
            {busy ? "Saving..." : "Save profile"}
          </button>
        </form>
      </section>

      <section className="card-panel p-6 space-y-4">
        <div>
          <h2 className="text-lg font-bold text-ink">MCP bearer token</h2>
          <p className="text-xs text-muted mt-0.5">
            For external assistants (Claude Desktop, Cursor, MCP Inspector). Active tokens:{" "}
            <strong className="text-ink">{activeTokens}</strong>
          </p>
        </div>

        {newToken && (
          <div className="bg-allergen-bg border border-allergen/25 rounded-tile p-3.5 space-y-1.5">
            <p className="text-xs font-semibold text-allergen">
              Copy this token now — it is shown only once:
            </p>
            <code className="block text-xs break-all bg-surface p-2.5 rounded-xl border border-line select-all text-ink">
              {newToken}
            </code>
          </div>
        )}

        <div className="flex flex-wrap gap-2.5">
          <button
            type="button"
            onClick={generateToken}
            className="bg-charcoal hover:bg-charcoal-soft text-white text-xs font-semibold px-4 py-2.5 rounded-full transition"
          >
            Generate MCP token
          </button>
          <button
            type="button"
            onClick={revokeTokens}
            disabled={activeTokens === 0 && !newToken}
            className="border border-blocked/30 text-blocked hover:bg-blocked-bg disabled:opacity-40 text-xs font-semibold px-4 py-2.5 rounded-full transition"
          >
            Revoke all tokens
          </button>
        </div>
      </section>
    </div>
  );
}
