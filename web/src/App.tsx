import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { AuthScreen } from "./components/AuthScreen";
import { ChatScreen } from "./components/ChatScreen";
import {
  CartIcon,
  ChatIcon,
  LogoutIcon,
  MicIcon,
  OrdersIcon,
  ProfileIcon,
  StopIcon,
} from "./components/Icons";
import { OrdersScreen } from "./components/OrdersScreen";
import { ProfileScreen } from "./components/ProfileScreen";
import type { Profile } from "./types";

type Tab = "chat" | "orders" | "profile";

function AppLoadingSkeleton() {
  const [waking, setWaking] = useState(false);

  useEffect(() => {
    const t = window.setTimeout(() => setWaking(true), 3000);
    return () => window.clearTimeout(t);
  }, []);

  return (
    <div className="min-h-screen bg-page p-4 sm:p-6 flex flex-col items-center justify-center">
      <div className="w-full max-w-5xl grid lg:grid-cols-[240px_1fr_300px] gap-4">
        <div className="hidden lg:block card-panel p-4 space-y-3 animate-pulse">
          <div className="h-4 w-24 rounded-full bg-surface-soft" />
          <div className="h-14 rounded-tile bg-surface-soft" />
          <div className="h-14 rounded-tile bg-surface-soft" />
        </div>
        <div className="card-panel p-6 space-y-4 animate-pulse min-h-[360px] flex flex-col justify-between">
          <div className="space-y-3">
            <div className="h-6 w-44 rounded-full bg-surface-soft" />
            <div className="h-10 w-3/4 rounded-tile bg-surface-soft" />
            <div className="h-10 w-1/2 rounded-tile bg-surface-soft" />
          </div>
          <div className="h-12 w-full rounded-full bg-surface-soft" />
        </div>
        <div className="hidden lg:block card-panel p-4 space-y-3 animate-pulse">
          <div className="h-4 w-20 rounded-full bg-surface-soft" />
          <div className="h-24 rounded-tile bg-surface-soft" />
        </div>
      </div>
      <p className="mt-5 text-sm text-muted font-medium" role="status">
        {waking ? "Waking the server — this can take a moment on free tier..." : "Loading Twiggy Genie..."}
      </p>
    </div>
  );
}

export function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<Tab>("chat");
  const [mobileCartOpen, setMobileCartOpen] = useState(false);
  const [cartCount, setCartCount] = useState(0);
  const [voiceState, setVoiceState] = useState<{ supported: boolean; listening: boolean }>({
    supported: false,
    listening: false,
  });
  const micTriggerRef = useRef<(() => void) | null>(null);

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
    setMobileCartOpen(false);
  };

  if (loading) {
    return <AppLoadingSkeleton />;
  }

  if (!profile) {
    return <AuthScreen onAuth={setProfile} />;
  }

  const handleCenterMic = () => {
    if (tab !== "chat") {
      setTab("chat");
      window.setTimeout(() => micTriggerRef.current?.(), 150);
    } else {
      micTriggerRef.current?.();
    }
  };

  return (
    <div className="min-h-screen bg-page flex flex-col overflow-x-hidden">
      {/* Compact desktop header */}
      <header className="hidden lg:block px-5 pt-4 pb-2">
        <div className="max-w-[1440px] mx-auto flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-charcoal text-white flex items-center justify-center font-extrabold text-sm shadow-soft">
              TG
            </div>
            <div>
              <span className="font-bold text-base tracking-tight text-ink block leading-none">
                Twiggy Genie
              </span>
              <span className="text-[11px] text-muted">
                {profile.city} · <span className="capitalize">{profile.diet}</span>
                {profile.allergens.length > 0 ? ` · No ${profile.allergens.join(", ")}` : ""}
              </span>
            </div>
          </div>
          <nav className="flex items-center gap-1.5" aria-label="Main navigation">
            {(["chat", "orders", "profile"] as const).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setTab(t)}
                aria-current={tab === t ? "page" : undefined}
                className={`px-4 py-2 rounded-full text-xs font-semibold capitalize transition ${
                  tab === t
                    ? "bg-charcoal text-white"
                    : "bg-surface text-muted border border-line hover:text-ink"
                }`}
              >
                {t}
              </button>
            ))}
            <button
              type="button"
              onClick={handleLogout}
              aria-label="Log out"
              title="Log out"
              className="icon-btn ml-1 text-muted hover:text-blocked hover:border-blocked/30"
            >
              <LogoutIcon />
            </button>
          </nav>
        </div>
      </header>

      <main className="flex-1 pb-24 lg:pb-5">
        {tab === "chat" && (
          <ChatScreen
            profile={profile}
            onOpenProfile={() => setTab("profile")}
            onCartCountChange={setCartCount}
            mobileCartOpen={mobileCartOpen}
            onCloseMobileCart={() => setMobileCartOpen(false)}
            onRegisterMic={(fn) => {
              micTriggerRef.current = fn;
            }}
            onVoiceStateChange={setVoiceState}
          />
        )}
        {tab === "orders" && (
          <div className="p-3 sm:p-5">
            <OrdersScreen />
          </div>
        )}
        {tab === "profile" && (
          <div className="p-3 sm:p-5">
            <ProfileScreen profile={profile} onUpdate={setProfile} onLogout={handleLogout} />
          </div>
        )}
      </main>

      {/* Mobile bottom navigation bar with large black circular centre mic button */}
      <nav
        aria-label="Mobile navigation"
        className="lg:hidden fixed bottom-0 inset-x-0 z-30 bg-surface/95 backdrop-blur border-t border-line px-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] pt-2 shadow-soft"
      >
        <div className="max-w-md mx-auto grid grid-cols-5 items-center">
          <button
            type="button"
            onClick={() => setTab("chat")}
            aria-current={tab === "chat" ? "page" : undefined}
            className={`flex flex-col items-center gap-0.5 py-1 text-[10px] font-semibold ${
              tab === "chat" ? "text-ink" : "text-muted"
            }`}
          >
            <ChatIcon className="w-5 h-5" />
            <span>Chat</span>
          </button>

          <button
            type="button"
            onClick={() => setTab("orders")}
            aria-current={tab === "orders" ? "page" : undefined}
            className={`flex flex-col items-center gap-0.5 py-1 text-[10px] font-semibold ${
              tab === "orders" ? "text-ink" : "text-muted"
            }`}
          >
            <OrdersIcon className="w-5 h-5" />
            <span>Orders</span>
          </button>

          <div className="flex justify-center -mt-6">
            <button
              type="button"
              onClick={handleCenterMic}
              disabled={!voiceState.supported}
              aria-label={voiceState.listening ? "Stop voice input" : "Start voice input"}
              aria-pressed={voiceState.listening}
              title={
                voiceState.supported
                  ? voiceState.listening
                    ? "Stop listening"
                    : "Tap to speak"
                  : "Voice input not supported in this browser"
              }
              className={`w-14 h-14 rounded-full flex items-center justify-center shadow-soft border-4 border-page transition disabled:opacity-40 ${
                voiceState.listening
                  ? "bg-blocked text-white animate-pulse"
                  : "bg-charcoal text-white hover:bg-charcoal-soft"
              }`}
            >
              {voiceState.listening ? <StopIcon className="w-5 h-5" /> : <MicIcon className="w-6 h-6" />}
            </button>
          </div>

          <button
            type="button"
            onClick={() => {
              setTab("chat");
              setMobileCartOpen(true);
            }}
            aria-label={`Open cart (${cartCount} items)`}
            className="relative flex flex-col items-center gap-0.5 py-1 text-[10px] font-semibold text-muted hover:text-ink"
          >
            <CartIcon className="w-5 h-5" />
            <span>Cart</span>
            {cartCount > 0 && (
              <span className="absolute top-0 right-4 min-w-[16px] h-4 px-1 rounded-full bg-action text-white text-[10px] font-bold flex items-center justify-center">
                {cartCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setTab("profile")}
            aria-current={tab === "profile" ? "page" : undefined}
            className={`flex flex-col items-center gap-0.5 py-1 text-[10px] font-semibold ${
              tab === "profile" ? "text-ink" : "text-muted"
            }`}
          >
            <ProfileIcon className="w-5 h-5" />
            <span>Profile</span>
          </button>
        </div>
      </nav>
    </div>
  );
}
export default App;
