import { useState, type FormEvent } from "react";
import { api } from "../api";
import { ALLERGENS, CITIES, DIETS, type Profile } from "../types";
import { ShieldIcon } from "./Icons";

export function AuthScreen({ onAuth }: { onAuth: (p: Profile) => void }) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [city, setCity] = useState<string>("Bengaluru");
  const [address, setAddress] = useState("");
  const [diet, setDiet] = useState<string>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const toggleAllergen = (a: string) =>
    setAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const p =
        mode === "login"
          ? await api.login(email, password)
          : await api.signup({
              email,
              password,
              city,
              address_text: address || `Default Address, ${city}`,
              diet,
              allergens,
              default_budget: budget ? Number(budget) : null,
            });
      onAuth(p);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="min-h-screen bg-page flex items-center justify-center p-4">
      <div className="w-full max-w-md card-panel p-7">
        <div className="inline-flex items-center gap-1.5 rounded-full bg-safe-bg text-safe px-3 py-1 text-xs font-semibold mb-4">
          <ShieldIcon className="w-3.5 h-3.5" />
          Deterministic guardrails
        </div>
        <h1 className="text-3xl font-extrabold tracking-tight leading-tight">
          <span className="text-ink">Twiggy Genie.</span>{" "}
          <span className="text-muted font-semibold">Safe AI food ordering.</span>
        </h1>
        <p className="text-sm text-muted mt-2">
          Allergens, diet, budget caps, and order confirmation are enforced in code before any order is placed.
        </p>

        <div className="flex gap-1 mt-6 p-1 bg-surface-soft rounded-full border border-line" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "login"}
            onClick={() => setMode("login")}
            className={`flex-1 py-2 text-xs font-semibold rounded-full transition ${
              mode === "login" ? "bg-surface shadow-soft text-ink" : "text-muted hover:text-ink"
            }`}
          >
            Log in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "signup"}
            onClick={() => setMode("signup")}
            className={`flex-1 py-2 text-xs font-semibold rounded-full transition ${
              mode === "signup" ? "bg-surface shadow-soft text-ink" : "text-muted hover:text-ink"
            }`}
          >
            Sign up
          </button>
        </div>

        <form onSubmit={onSubmit} className="mt-5 space-y-3.5">
          <div>
            <label htmlFor="auth-email" className="block text-xs font-semibold text-ink mb-1">
              Email
            </label>
            <input
              id="auth-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full rounded-xl border border-line bg-surface-soft px-3.5 py-2.5 text-sm text-ink placeholder:text-muted"
            />
          </div>
          <div>
            <label htmlFor="auth-pw" className="block text-xs font-semibold text-ink mb-1">
              Password
            </label>
            <input
              id="auth-pw"
              type="password"
              required
              minLength={6}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-xl border border-line bg-surface-soft px-3.5 py-2.5 text-sm text-ink placeholder:text-muted"
            />
          </div>

          {mode === "signup" && (
            <>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label htmlFor="auth-city" className="block text-xs font-semibold text-ink mb-1">
                    City
                  </label>
                  <select
                    id="auth-city"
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
                  <label htmlFor="auth-diet" className="block text-xs font-semibold text-ink mb-1">
                    Diet
                  </label>
                  <select
                    id="auth-diet"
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
                <label htmlFor="auth-addr" className="block text-xs font-semibold text-ink mb-1">
                  Delivery address
                </label>
                <input
                  id="auth-addr"
                  type="text"
                  placeholder="Optional — never sent to any AI model"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  className="w-full rounded-xl border border-line bg-surface-soft px-3.5 py-2.5 text-sm text-ink placeholder:text-muted"
                />
              </div>

              <div>
                <span className="block text-xs font-semibold text-ink mb-1.5">Allergens to avoid</span>
                <div className="flex flex-wrap gap-1.5">
                  {ALLERGENS.map((a) => (
                    <button
                      key={a}
                      type="button"
                      aria-pressed={allergens.includes(a)}
                      onClick={() => toggleAllergen(a)}
                      className={`px-3 py-1 rounded-full text-xs font-medium border transition ${
                        allergens.includes(a)
                          ? "bg-allergen-bg text-allergen border-allergen/30"
                          : "bg-surface text-muted border-line hover:text-ink"
                      }`}
                    >
                      {a.replace("_", " ")}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label htmlFor="auth-budget" className="block text-xs font-semibold text-ink mb-1">
                  Default budget (₹, optional soft warning)
                </label>
                <input
                  id="auth-budget"
                  type="number"
                  min={50}
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                  className="w-full rounded-xl border border-line bg-surface-soft px-3.5 py-2.5 text-sm text-ink"
                />
              </div>
            </>
          )}

          {error && (
            <p role="alert" className="text-xs text-blocked bg-blocked-bg border border-blocked/20 rounded-xl p-2.5 font-medium">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={busy}
            className="w-full bg-action hover:bg-action-hover disabled:opacity-50 text-white text-sm font-semibold py-3 rounded-full transition"
          >
            {busy ? "Please wait..." : mode === "login" ? "Log in" : "Create account"}
          </button>
        </form>
      </div>
    </main>
  );
}
