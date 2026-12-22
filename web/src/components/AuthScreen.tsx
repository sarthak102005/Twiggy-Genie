import { useState, type FormEvent } from "react";
import { api } from "../api";
import { ALLERGENS, CITIES, DIETS, type Profile } from "../types";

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
    <main className="min-h-screen flex items-center justify-center p-4 bg-gradient-to-br from-orange-50 to-slate-100">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-sm border border-slate-200 p-6">
        <h1 className="text-2xl font-bold text-slate-900">Twiggy Genie</h1>
        <p className="text-sm text-slate-600 mt-1">
          Order food safely through MCP. Deterministic guardrails enforced in code.
        </p>

        <div className="flex gap-2 mt-5 p-1 bg-slate-100 rounded-lg" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "login"}
            onClick={() => setMode("login")}
            className={`flex-1 py-1.5 text-sm font-medium rounded-md transition ${
              mode === "login" ? "bg-white shadow-sm text-slate-900" : "text-slate-600"
            }`}
          >
            Log in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "signup"}
            onClick={() => setMode("signup")}
            className={`flex-1 py-1.5 text-sm font-medium rounded-md transition ${
              mode === "signup" ? "bg-white shadow-sm text-slate-900" : "text-slate-600"
            }`}
          >
            Sign up
          </button>
        </div>

        <form onSubmit={onSubmit} className="mt-4 space-y-3">
          <div>
            <label htmlFor="auth-email" className="block text-xs font-medium text-slate-700 mb-1">
              Email
            </label>
            <input
              id="auth-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label htmlFor="auth-pw" className="block text-xs font-medium text-slate-700 mb-1">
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
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>

          {mode === "signup" && (
            <>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label htmlFor="auth-city" className="block text-xs font-medium text-slate-700 mb-1">
                    City
                  </label>
                  <select
                    id="auth-city"
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    className="w-full rounded-lg border border-slate-300 px-2.5 py-2 text-sm"
                  >
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="auth-diet" className="block text-xs font-medium text-slate-700 mb-1">
                    Diet
                  </label>
                  <select
                    id="auth-diet"
                    value={diet}
                    onChange={(e) => setDiet(e.target.value)}
                    className="w-full rounded-lg border border-slate-300 px-2.5 py-2 text-sm capitalize"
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
                <label htmlFor="auth-addr" className="block text-xs font-medium text-slate-700 mb-1">
                  Delivery address
                </label>
                <input
                  id="auth-addr"
                  type="text"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  placeholder="Flat, street, area"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>

              <div>
                <span className="block text-xs font-medium text-slate-700 mb-1">Allergens</span>
                <div className="flex flex-wrap gap-1.5">
                  {ALLERGENS.map((a) => (
                    <button
                      key={a}
                      type="button"
                      aria-pressed={allergens.includes(a)}
                      onClick={() => toggleAllergen(a)}
                      className={`px-2.5 py-1 rounded-full text-xs border transition ${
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
                <label htmlFor="auth-budget" className="block text-xs font-medium text-slate-700 mb-1">
                  Default budget (₹, optional soft warning)
                </label>
                <input
                  id="auth-budget"
                  type="number"
                  min={50}
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                  placeholder="e.g. 300"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            </>
          )}

          {error && (
            <p role="alert" className="text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-2">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={busy}
            className="w-full bg-orange-600 hover:bg-orange-700 disabled:opacity-50 text-white font-medium py-2.5 rounded-lg text-sm transition"
          >
            {busy ? "Please wait..." : mode === "login" ? "Log in" : "Create account"}
          </button>
        </form>
      </div>
    </main>
  );
}
