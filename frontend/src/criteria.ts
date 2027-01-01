import type { Criteria, Scope } from "./api";

export type SearchDraft = Omit<Criteria, "minimum" | "maximum" | "limit" | "sort"> & {
  minimum: string;
  maximum: string;
};
export type InputError = { field: string; message: string };

export const emptyDraft: SearchDraft = {
  patterns: [""], scope: "auto", availability: "available", minimum: "", maximum: "",
};

export const initialCriteria: Criteria = {
  ...emptyDraft, patterns: ["XXXXXXXXXX"], minimum: null, maximum: null, sort: "number_asc", limit: 8,
};

export function validateDraft(draft: SearchDraft): InputError | null {
  const invalid = draft.patterns.findIndex(
    (value) => value.trim() && !/^[0-9xX]{10,12}$/.test(value.trim()),
  );
  if (invalid !== -1) return {
    field: `pattern-${invalid}`, message: "Enter 10 to 12 characters using digits and X.",
  };
  for (const field of ["minimum", "maximum"] as const) {
    const value = draft[field].trim();
    if (value && !/^\+?[0-9]{10,12}$/.test(value)) {
      return { field, message: "Enter a number with 10 to 12 digits." };
    }
  }
  if (draft.minimum.trim() && draft.maximum.trim() && Number(draft.minimum) > Number(draft.maximum)) {
    return { field: "maximum", message: "Enter a number greater than or equal to the start." };
  }
  return null;
}

export function applyDraft(draft: SearchDraft, current: Criteria): Criteria {
  const patterns = [...new Set(draft.patterns.map((value) => value.trim().toUpperCase()).filter(Boolean))];
  if (!patterns.length) patterns.push("XXXXXXXXXX", ...(draft.scope === "full" ? ["XXXXXXXXXXX", "XXXXXXXXXXXX"] : []));
  return { ...current, ...draft, patterns, minimum: draft.minimum.trim() || null, maximum: draft.maximum.trim() || null };
}

export function explainMatches(number: string, patterns: string[], scope: Scope) {
  const matchingPatterns: string[] = [];
  const positions = new Set<number>();
  for (const pattern of patterns) {
    const offset = scope === "auto" && pattern.length === 10 ? number.length - 10 : 0;
    if (number.length - offset !== pattern.length) continue;
    if (![...pattern].every((char, index) => char === "X" || char === number[index + offset])) continue;
    matchingPatterns.push(pattern);
    [...pattern].forEach((char, index) => {
      if (char !== "X") positions.add(index + offset);
    });
  }
  return { patterns: matchingPatterns, positions };
}
