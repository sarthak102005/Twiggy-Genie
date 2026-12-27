/** Pure time-of-day (Asia/Kolkata) and Open-Meteo weather suggestion helpers. */

export type TimeBucket = "morning" | "lunch" | "evening" | "dinner" | "late";
export type WeatherBucket = "rain" | "hot" | "cool" | "mild";
export type SupportedCity = "Bengaluru" | "Mumbai" | "Delhi" | "Hyderabad" | "Chennai" | "Pune";

export interface SuggestionChip {
  label: string;
  prompt: string;
}

export interface WeatherResult {
  bucket: WeatherBucket;
  tempC: number;
}

export const CITY_COORDS: Record<SupportedCity, { lat: number; lng: number }> = {
  Bengaluru: { lat: 12.9716, lng: 77.5946 },
  Mumbai: { lat: 19.076, lng: 72.8777 },
  Delhi: { lat: 28.6139, lng: 77.209 },
  Hyderabad: { lat: 17.385, lng: 78.4867 },
  Chennai: { lat: 13.0827, lng: 80.2707 },
  Pune: { lat: 18.5204, lng: 73.8567 },
};

const _CITY_ALIASES: Record<string, SupportedCity> = {
  bengaluru: "Bengaluru",
  bangalore: "Bengaluru",
  blr: "Bengaluru",
  mumbai: "Mumbai",
  bombay: "Mumbai",
  bom: "Mumbai",
  delhi: "Delhi",
  "new delhi": "Delhi",
  ncr: "Delhi",
  hyderabad: "Hyderabad",
  hyd: "Hyderabad",
  chennai: "Chennai",
  madras: "Chennai",
  pune: "Pune",
  poona: "Pune",
};

export function normalizeCity(raw: string): SupportedCity | null {
  const key = String(raw || "")
    .trim()
    .toLowerCase()
    .replace(/\s+/g, " ");
  return _CITY_ALIASES[key] ?? null;
}

/** Current hour (0..23) in Asia/Kolkata using Intl.DateTimeFormat. */
export function getIstHour(date: Date = new Date()): number {
  const formatted = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    hour12: false,
  }).format(date);
  const parsed = Number.parseInt(formatted, 10);
  if (!Number.isFinite(parsed)) return 12;
  return parsed === 24 ? 0 : parsed;
}

/** Time bucket: morning 6-11, lunch 11-15, evening 15-18, dinner 18-23, late 23-6. */
export function getTimeBucket(hour: number): TimeBucket {
  const h = ((Math.floor(hour) % 24) + 24) % 24;
  if (h >= 6 && h < 11) return "morning";
  if (h >= 11 && h < 15) return "lunch";
  if (h >= 15 && h < 18) return "evening";
  if (h >= 18 && h < 23) return "dinner";
  return "late";
}

function _isRainCode(code: number): boolean {
  return (
    (code >= 51 && code <= 67) ||
    (code >= 71 && code <= 77) ||
    (code >= 80 && code <= 82) ||
    (code >= 95 && code <= 99)
  );
}

/** Classify weather: rain > hot (>=32 C) > cool (<=22 C) > mild. */
export function classifyWeather(current: {
  temperature_2m?: number | null;
  precipitation?: number | null;
  weather_code?: number | null;
}): WeatherBucket {
  const precip = Number(current.precipitation ?? 0);
  const code = Number(current.weather_code ?? 0);
  const temp = Number(current.temperature_2m ?? 25);
  if (precip > 0 || _isRainCode(code)) return "rain";
  if (temp >= 32) return "hot";
  if (temp <= 22) return "cool";
  return "mild";
}

const _TIME_CHIPS: Record<TimeBucket, SuggestionChip> = {
  morning: { label: "A light start", prompt: "show me mild options under 200" },
  lunch: { label: "Lunch under 300", prompt: "show me options under 300" },
  evening: { label: "Evening snack", prompt: "show me options under 200" },
  dinner: { label: "Dinner options", prompt: "show me options under 500" },
  late: { label: "Late-night bite", prompt: "show me options under 300" },
};

const _TIME_LABEL: Record<TimeBucket, string> = {
  morning: "morning",
  lunch: "lunchtime",
  evening: "evening",
  dinner: "dinner time",
  late: "late night",
};

const _WEATHER_ADJECTIVE: Record<WeatherBucket, string> = {
  rain: "Rainy",
  hot: "Hot",
  cool: "Cool",
  mild: "Mild",
};

export function buildSuggestions(
  timeBucket: TimeBucket,
  weather: WeatherResult | null,
  city?: string | null,
): { contextLine: string; chips: SuggestionChip[] } {
  const chips: SuggestionChip[] = [];

  if (weather?.bucket === "rain" || weather?.bucket === "cool") {
    chips.push({
      label: "Warm and spicy options under 400",
      prompt: "show me spicy options under 400",
    });
  } else if (weather?.bucket === "hot") {
    chips.push({
      label: "Something mild and cheap",
      prompt: "show me mild options under 250",
    });
  }

  chips.push(_TIME_CHIPS[timeBucket]);

  const timeWord = _TIME_LABEL[timeBucket];
  const canonCity = city ? normalizeCity(city) ?? city.trim() : "";
  let contextLine: string;
  if (weather && canonCity) {
    contextLine = `${_WEATHER_ADJECTIVE[weather.bucket]} ${timeWord} in ${canonCity}, ${Math.round(weather.tempC)}°C`;
  } else if (canonCity) {
    contextLine = `${timeWord[0].toUpperCase()}${timeWord.slice(1)} in ${canonCity}`;
  } else {
    contextLine = `${timeWord[0].toUpperCase()}${timeWord.slice(1)}`;
  }

  return { contextLine, chips: chips.slice(0, 3) };
}

const _CACHE_TTL_MS = 30 * 60 * 1000;
const _weatherCache = new Map<SupportedCity, { fetchedAt: number; result: WeatherResult }>();

export async function fetchWeatherForCity(rawCity: string): Promise<WeatherResult | null> {
  const city = normalizeCity(rawCity);
  if (!city) return null;

  const cached = _weatherCache.get(city);
  if (cached && Date.now() - cached.fetchedAt < _CACHE_TTL_MS) {
    return cached.result;
  }

  const { lat, lng } = CITY_COORDS[city];
  const url =
    `https://api.open-meteo.com/v1/forecast?latitude=${lat}&longitude=${lng}` +
    "&current=temperature_2m,precipitation,weather_code";

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 3000);
  try {
    const res = await fetch(url, { signal: controller.signal });
    if (!res.ok) return null;
    const data = (await res.json()) as {
      current?: { temperature_2m?: number; precipitation?: number; weather_code?: number };
    };
    const current = data?.current;
    if (!current || typeof current.temperature_2m !== "number") return null;
    const result: WeatherResult = {
      bucket: classifyWeather(current),
      tempC: current.temperature_2m,
    };
    _weatherCache.set(city, { fetchedAt: Date.now(), result });
    return result;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
