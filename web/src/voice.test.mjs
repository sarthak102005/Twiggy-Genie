import assert from "node:assert/strict";
import { isBareConfirmation } from "./voice.ts";

// Bare confirmations MUST be caught (never auto-sent from voice)
for (const phrase of [
  "yes",
  "YES!",
  "yeah.",
  "haan",
  "Haan!",
  "confirm",
  "place it",
  "place order",
  "ok",
  "okay?",
]) {
  assert.equal(isBareConfirmation(phrase), true, `Expected true for: ${phrase}`);
}

// Edited / substantive utterances are NOT bare confirmations
for (const phrase of [
  "yes but make it two",
  "haan spicy dosa chahiye",
  "ok add one more",
  "kuch spicy veg order karo",
  "veg thali",
  "",
]) {
  assert.equal(isBareConfirmation(phrase), false, `Expected false for: ${phrase}`);
}

console.log("voice.test.mjs: all bare-confirmation checks passed");
