import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { ALLERGENS, CITIES, DIETS, type Profile } from "../types";

export function ProfileScreen({
  profile,
  onUpdate,
}: {
  profile: Profile;
  onUpdate: (p: Profile) => void;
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
    <div className="max-w-2xl mx-auto p-4 space-y-6">
      <section className="bg-white rounded-xl border border-slate-200 p-5">
        <h2 className="text-lg font-semibold">Profile & dietary guardrails</h2>
        <p className="text-xs text-slate-600 mt-1">
          Diet and allergens are enforced deterministically on every search, cart add, preview, and order.
        </p>

        <form onSubmit={onSave} className="mt-4 space-y-4">
          <div className="grid sm:grid-cols-2 gap-3">
            <div>
              <label htmlFor="prof-city" className="block text-xs font-medium text-slate-700 mb-1">
                City
              </label>
              <select
                id="prof-city"
                value={city}
                onChange={(e) => setCity(e.target.value)}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                {CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="prof-diet" className="block text-xs font-medium text-slate-700 mb-1">
                Diet
              </label>
              <select
                id="prof-diet"
                value={diet}
                onChange={(e) => setDiet(e.target.value)}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm capitalize"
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
            <label htmlFor="prof-addr" className="block text-xs font-medium text-slate-700 mb-1">
              Delivery address (never sent to any LLM)
            </label>
            <input
              id="prof-addr"
              type="text"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
            {/^default address|^eval address/i.test(address.trim()) && (
              <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-md px-2.5 py-1.5 mt-1.5">
                You are still using the default placeholder address. Please update it before ordering.
              </p>
            )}
          </div>

          <div>
            <span className="block text-xs font-medium text-slate-700 mb-1.5">Allergens</span>
            <div className="flex flex-wrap gap-2">
              {ALLERGENS.map((a) => (
                <button
                  key={a}
                  type="button"
                  aria-pressed={allergens.includes(a)}
                  onClick={() => toggleAllergen(a)}
                  className={`px-3 py-1 rounded-full text-xs border transition ${
                    allergens.includes(a)
                      ? "bg-orange-600 text-white border-orange-600"
                      : "bg-white text-slate-700 border-slate-300"
                  }`}
                >
                  {a.replace("_", " ")}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label htmlFor="prof-budget" className="block text-xs font-medium text-slate-700 mb-1">
              Default budget (₹, soft warning only)
            </label>
            <input
              id="prof-budget"
              type="number"
              min={50}
              value={budget}
              onChange={(e) => setBudget(e.target.value)}
              className="w-full sm:w-48 rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>

          {status && <p className="text-xs text-emerald-700">{status}</p>}
          {error && (
            <p role="alert" className="text-xs text-red-700">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={busy}
            className="bg-orange-600 hover:bg-orange-700 disabled:opacity-50 text-white text-sm font-medium px-4 py-2 rounded-lg"
          >
            {busy ? "Saving..." : "Save profile"}
          </button>
        </form>
      </section>

      <section className="bg-white rounded-xl border border-slate-200 p-5 space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-lg font-semibold">MCP bearer token</h2>
            <p className="text-xs text-slate-600">
              For external assistants (Claude Desktop, Cursor, MCP Inspector). Active tokens:{" "}
              <strong>{activeTokens}</strong>
            </p>
          </div>
        </div>

        {newToken && (
          <div className="bg-amber-50 border border-amber-200 rounded-lg p-3 space-y-1">
            <p className="text-xs font-medium text-amber-900">
              Copy this token now — it is shown only once:
            </p>
            <code className="block text-xs break-all bg-white p-2 rounded border border-amber-200 select-all">
              {newToken}
            </code>
          </div>
        )}

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={generateToken}
            className="bg-slate-900 hover:bg-slate-800 text-white text-xs font-medium px-3.5 py-2 rounded-lg"
          >
            Generate MCP token
          </button>
          <button
            type="button"
            onClick={revokeTokens}
            disabled={activeTokens === 0 && !newToken}
            className="border border-red-300 text-red-700 hover:bg-red-50 disabled:opacity-40 text-xs font-medium px-3.5 py-2 rounded-lg"
          >
            Revoke all tokens
          </button>
        </div>
      </section>
    </div>
  );
}
