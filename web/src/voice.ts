/** Browser-only voice ordering helpers (Web Speech API, zero server calls). */

const BARE_CONFIRMATIONS = new Set<string>([
  "yes",
  "y",
  "yep",
  "yup",
  "yeah",
  "haan",
  "han",
  "haa",
  "ha",
  "haanji",
  "hanji",
  "ji",
  "confirm",
  "confirmed",
  "confirm it",
  "confirm order",
  "place it",
  "place order",
  "place the order",
  "ok",
  "okay",
  "sure",
  "go ahead",
  "proceed",
  "done",
  "do it",
]);

/** Return true ONLY for a bare confirmation phrase (never auto-sent from voice). */
export function isBareConfirmation(text: string): boolean {
  const cleaned = text
    .trim()
    .toLowerCase()
    .replace(/[.!?,]+$/g, "")
    .replace(/\s+/g, " ");
  return BARE_CONFIRMATIONS.has(cleaned);
}

export interface SpeechRecognitionEventLike {
  results: ArrayLike<{
    isFinal: boolean;
    0: { transcript: string };
  }>;
}

export interface SpeechRecognitionErrorEventLike {
  error: string;
}

export interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((ev: SpeechRecognitionEventLike) => void) | null;
  onerror: ((ev: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

export type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

export function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as Record<string, unknown>;
  const ctor = w.SpeechRecognition ?? w.webkitSpeechRecognition;
  return typeof ctor === "function" ? (ctor as SpeechRecognitionCtor) : null;
}

const READ_ALOUD_KEY = "twiggy_voice_read_aloud";

export function readVoiceReadAloudPref(): boolean {
  try {
    return window.localStorage.getItem(READ_ALOUD_KEY) === "1";
  } catch {
    return false;
  }
}

export function writeVoiceReadAloudPref(enabled: boolean): void {
  try {
    window.localStorage.setItem(READ_ALOUD_KEY, enabled ? "1" : "0");
  } catch {
    // ignore storage errors (e.g. private browsing)
  }
}

/** Strip markdown bold, code backticks, UUIDs, and Order IDs before speaking. */
function cleanTextForSpeech(text: string): string {
  return text
    .replace(/Order ID:\s*`?[0-9a-f-]{8,}`?\s*\|?\s*/gi, "")
    .replace(/`[^`]*`/g, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/[|]/g, ". ")
    .replace(/\s+/g, " ")
    .trim();
}

export function stopSpeaking(): void {
  try {
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  } catch {
    // ignore speechSynthesis errors
  }
}

export function speakReply(text: string): void {
  try {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    const cleaned = cleanTextForSpeech(text);
    if (!cleaned) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(cleaned);
    utter.lang = "en-IN";
    const voices = window.speechSynthesis.getVoices();
    const enIn = voices.find((v) => v.lang.toLowerCase().replace("_", "-") === "en-in");
    const enAny = voices.find((v) => v.lang.toLowerCase().startsWith("en"));
    if (enIn) utter.voice = enIn;
    else if (enAny) utter.voice = enAny;
    window.speechSynthesis.speak(utter);
  } catch {
    // ignore speechSynthesis errors
  }
}
