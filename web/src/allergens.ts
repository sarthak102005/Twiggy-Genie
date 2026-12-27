/** Allergen normalization & safe UI classification (profile always passive, never a strip). */

const _SYNONYMS: Record<string, string> = {
  peanut: "peanut",
  peanuts: "peanut",
  "tree nut": "tree_nut",
  "tree nuts": "tree_nut",
  treenut: "tree_nut",
  treenuts: "tree_nut",
  dairy: "dairy",
  milk: "dairy",
  gluten: "gluten",
  soy: "soy",
  soya: "soy",
  egg: "egg",
  eggs: "egg",
  shellfish: "shellfish",
};

/** Normalize allergen tokens so e.g. "Peanuts", "peanut", "tree nuts", "tree_nut" match. */
export function normalizeAllergen(raw: string): string {
  const cleaned = String(raw || "")
    .trim()
    .toLowerCase()
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ");
  if (!cleaned) return "";
  if (_SYNONYMS[cleaned]) return _SYNONYMS[cleaned];
  if (cleaned.endsWith("s") && cleaned.length > 3) {
    const singular = cleaned.slice(0, -1);
    if (_SYNONYMS[singular]) return _SYNONYMS[singular];
    return singular.replace(/\s+/g, "_");
  }
  return cleaned.replace(/\s+/g, "_");
}

/** Human-readable display label (e.g. "tree_nut" -> "tree nut"). */
export function displayAllergen(raw: string): string {
  return normalizeAllergen(raw).replace(/_/g, " ");
}

/** Capitalize first letter for alert strip sentences. */
export function capitalizeAllergen(raw: string): string {
  const label = displayAllergen(raw);
  return label ? label[0].toUpperCase() + label.slice(1) : "";
}

export interface ClassifiedAllergens {
  /** Normalized profile allergens (ALWAYS passive chips only, never a strip or button). */
  profilePassive: string[];
  /** Non-profile locked session allergies (only populated when backend sends split). */
  locked: string[];
  /** Non-profile soft session filters (or fallback merged session allergens when no split). */
  soft: string[];
  /** True only when backend exposed locked/soft lists separately. */
  hasSplit: boolean;
}

export function classifySessionAllergens({
  profileAllergens,
  sessionAllergens,
  lockedAllergens,
  softAllergens,
}: {
  profileAllergens: readonly string[];
  sessionAllergens: readonly string[];
  lockedAllergens?: readonly string[];
  softAllergens?: readonly string[];
}): ClassifiedAllergens {
  const profileSet = new Set<string>();
  const profilePassive: string[] = [];
  for (const a of profileAllergens) {
    const n = normalizeAllergen(a);
    if (n && !profileSet.has(n)) {
      profileSet.add(n);
      profilePassive.push(n);
    }
  }

  const hasSplit = Array.isArray(lockedAllergens) || Array.isArray(softAllergens);
  const locked: string[] = [];
  const lockedSet = new Set<string>();
  const soft: string[] = [];
  const softSet = new Set<string>();

  if (hasSplit) {
    for (const a of lockedAllergens ?? []) {
      const n = normalizeAllergen(a);
      if (!n || profileSet.has(n) || lockedSet.has(n)) continue;
      lockedSet.add(n);
      locked.push(n);
    }
    for (const a of softAllergens ?? []) {
      const n = normalizeAllergen(a);
      if (!n || profileSet.has(n) || lockedSet.has(n) || softSet.has(n)) continue;
      softSet.add(n);
      soft.push(n);
    }
  } else {
    for (const a of sessionAllergens) {
      const n = normalizeAllergen(a);
      if (!n || profileSet.has(n) || softSet.has(n)) continue;
      softSet.add(n);
      soft.push(n);
    }
  }

  return { profilePassive, locked, soft, hasSplit };
}
