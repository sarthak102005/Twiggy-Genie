import assert from "node:assert/strict";
import { classifySessionAllergens, normalizeAllergen } from "./allergens.ts";

// Normalization cases
assert.equal(normalizeAllergen("Peanuts"), "peanut");
assert.equal(normalizeAllergen("peanut"), "peanut");
assert.equal(normalizeAllergen("tree nut"), "tree_nut");
assert.equal(normalizeAllergen("tree nuts"), "tree_nut");
assert.equal(normalizeAllergen("TREE_NUT"), "tree_nut");
assert.equal(normalizeAllergen("Eggs"), "egg");
assert.equal(normalizeAllergen("soya"), "soy");

// 1. profile [peanut] + session [peanuts] -> passive chip only
{
  const r = classifySessionAllergens({
    profileAllergens: ["peanut"],
    sessionAllergens: ["peanuts"],
  });
  assert.deepEqual(r.profilePassive, ["peanut"]);
  assert.deepEqual(r.locked, []);
  assert.deepEqual(r.soft, []);
}

// 2. profile [gluten] + session [gluten] -> passive chip only
{
  const r = classifySessionAllergens({
    profileAllergens: ["gluten"],
    sessionAllergens: ["gluten"],
  });
  assert.deepEqual(r.profilePassive, ["gluten"]);
  assert.deepEqual(r.locked, []);
  assert.deepEqual(r.soft, []);
}

// 3. profile [peanut] + session [gluten soft] -> passive peanut chip + strip for gluten
{
  const r = classifySessionAllergens({
    profileAllergens: ["peanut"],
    sessionAllergens: ["peanut", "gluten"],
    lockedAllergens: [],
    softAllergens: ["gluten"],
  });
  assert.equal(r.hasSplit, true);
  assert.deepEqual(r.profilePassive, ["peanut"]);
  assert.deepEqual(r.locked, []);
  assert.deepEqual(r.soft, ["gluten"]);
}

// 4. locked gluten -> locked strip with no remove button (not in soft)
{
  const r = classifySessionAllergens({
    profileAllergens: [],
    sessionAllergens: ["gluten"],
    lockedAllergens: ["gluten"],
    softAllergens: [],
  });
  assert.equal(r.hasSplit, true);
  assert.deepEqual(r.locked, ["gluten"]);
  assert.deepEqual(r.soft, []);
}

// 5. fallback (no split) -> profile excluded from strip, non-profile in soft
{
  const r = classifySessionAllergens({
    profileAllergens: ["peanut", "tree_nut"],
    sessionAllergens: ["peanuts", "tree nuts", "soy"],
  });
  assert.equal(r.hasSplit, false);
  assert.deepEqual(r.profilePassive, ["peanut", "tree_nut"]);
  assert.deepEqual(r.locked, []);
  assert.deepEqual(r.soft, ["soy"]);
}

console.log("allergens.test.mjs: all allergen normalization & classification checks passed");
