import { useEffect, useState } from "react";
import { api } from "./api";
import { AuthScreen } from "./components/AuthScreen";
import { ChatScreen } from "./components/ChatScreen";
import { OrdersScreen } from "./components/OrdersScreen";
import { ProfileScreen } from "./components/ProfileScreen";
import type { Profile } from "./types";

type Tab = "chat" | "orders" | "profile";

export function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<Tab>("chat");

  useEffect(() => {
    api
      .getProfile()
      .then(setProfile)
      .catch(() => setProfile(null))
      .finally(() => setLoading(false));
  }, []);

  const handleLogout = async () => {
    await api.logout().catch(() => undefined);
    setProfile(null);
    setTab("chat");
  };

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-sm text-slate-500">
        Loading Twiggy Genie...
      </div>
    );
  }

  if (!profile) {
    return <AuthScreen onAuth={setProfile} />;
  }

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="sticky top-0 z-10 bg-white border-b border-slate-200 px-4 py-2.5">
        <div className="max-w-6xl mx-auto flex items-center justify-between gap-3">
          <span className="font-bold text-slate-900">Twiggy Genie</span>
          <nav className="flex items-center gap-1" aria-label="Main navigation">
            {(["chat", "orders", "profile"] as const).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setTab(t)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium capitalize transition ${
                  tab === t ? "bg-orange-100 text-orange-800" : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                {t}
              </button>
            ))}
            <button
              type="button"
              onClick={handleLogout}
              className="ml-2 px-2.5 py-1.5 rounded-lg text-xs text-slate-500 hover:text-red-700"
            >
              Log out
            </button>
          </nav>
        </div>
      </header>

      <main>
        {tab === "chat" && (
          <ChatScreen profile={profile} onOpenProfile={() => setTab("profile")} />
        )}
        {tab === "orders" && <OrdersScreen />}
        {tab === "profile" && <ProfileScreen profile={profile} onUpdate={setProfile} />}
      </main>
    </div>
  );
}
export default App;
