import assert from "node:assert/strict";
import {
  buildSuggestions,
  classifyWeather,
  getTimeBucket,
  normalizeCity,
} from "./suggestions.ts";

// City normalization
assert.equal(normalizeCity("Bangalore"), "Bengaluru");
assert.equal(normalizeCity("bengaluru"), "Bengaluru");
assert.equal(normalizeCity("Bombay"), "Mumbai");
assert.equal(normalizeCity("New Delhi"), "Delhi");
assert.equal(normalizeCity("Madras"), "Chennai");
assert.equal(normalizeCity("Poona"), "Pune");
assert.equal(normalizeCity("Unknown City"), null);

// Time buckets (IST hours 0..23)
assert.equal(getTimeBucket(6), "morning");
assert.equal(getTimeBucket(10), "morning");
assert.equal(getTimeBucket(11), "lunch");
assert.equal(getTimeBucket(14), "lunch");
assert.equal(getTimeBucket(15), "evening");
assert.equal(getTimeBucket(17), "evening");
assert.equal(getTimeBucket(18), "dinner");
assert.equal(getTimeBucket(22), "dinner");
assert.equal(getTimeBucket(23), "late");
assert.equal(getTimeBucket(0), "late");
assert.equal(getTimeBucket(5), "late");

// Weather classification
assert.equal(classifyWeather({ temperature_2m: 26, precipitation: 1.2, weather_code: 0 }), "rain");
assert.equal(classifyWeather({ temperature_2m: 24, precipitation: 0, weather_code: 61 }), "rain");
assert.equal(classifyWeather({ temperature_2m: 24, precipitation: 0, weather_code: 95 }), "rain");
assert.equal(classifyWeather({ temperature_2m: 32, precipitation: 0, weather_code: 0 }), "hot");
assert.equal(classifyWeather({ temperature_2m: 35, precipitation: 0, weather_code: 1 }), "hot");
assert.equal(classifyWeather({ temperature_2m: 22, precipitation: 0, weather_code: 2 }), "cool");
assert.equal(classifyWeather({ temperature_2m: 16, precipitation: 0, weather_code: 3 }), "cool");
assert.equal(classifyWeather({ temperature_2m: 26, precipitation: 0, weather_code: 1 }), "mild");

// Suggestions (generic, no cuisines/dishes, max 3 chips)
{
  const s = buildSuggestions("evening", { bucket: "rain", tempC: 24 }, "Pune");
  assert.equal(s.contextLine, "Rainy evening in Pune, 24°C");
  assert.equal(s.chips.length, 2);
  assert.equal(s.chips[0].label, "Warm and spicy options under 400");
  assert.equal(s.chips[0].prompt, "show me spicy options under 400");
  assert.equal(s.chips[1].label, "Evening snack");
  assert.equal(s.chips[1].prompt, "show me options under 200");
}
{
  const s = buildSuggestions("lunch", { bucket: "hot", tempC: 34 }, "Delhi");
  assert.equal(s.chips[0].label, "Something mild and cheap");
  assert.equal(s.chips[0].prompt, "show me mild options under 250");
  assert.equal(s.chips[1].label, "Lunch under 300");
}
{
  const s = buildSuggestions("late", null, "Bangalore");
  assert.equal(s.contextLine, "Late night in Bengaluru");
  assert.equal(s.chips.length, 1);
  assert.equal(s.chips[0].label, "Late-night bite");
  assert.equal(s.chips[0].prompt, "show me options under 300");
}

console.log("suggestions.test.mjs: all time-bucket and weather checks passed");
