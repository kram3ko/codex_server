// Folder names mix case and separators ("checker-frontend", "call_center_panel");
// the search ignores both, so "call center" finds "call_center_panel".
const SEPARATORS = /[\s\-_.]+/;
// Short words people type for a part of a project, in either language.
const ALIASES: Record<string, string> = {
  front: "frontend",
  фронт: "frontend",
  back: "backend",
  бек: "backend",
  бэк: "backend"
};
const EXACT = 100;
const PREFIX = 80;
const WORD_START = 60;
const CONTAINS = 40;
const IN_ORDER = 20;

function words(text: string): string[] {
  return text.toLowerCase().split(SEPARATORS).filter(Boolean);
}

function inOrder(word: string, name: string): boolean {
  let at = 0;
  for (const letter of word) {
    at = name.indexOf(letter, at) + 1;
    if (at === 0) return false;
  }
  return true;
}

function scoreWord(word: string, name: string): number | null {
  const parts = words(name);
  const joined = parts.join("");
  if (joined === word) return EXACT;
  if (joined.startsWith(word)) return PREFIX;
  if (parts.some((part) => part.startsWith(word))) return WORD_START;
  if (joined.includes(word)) return CONTAINS;
  return inOrder(word, joined) ? IN_ORDER : null;
}

/**
 * The projects to show for a search, best match first. With no search the
 * chat's own projects lead and the rest follow by name.
 */
export function rankProjects(names: readonly string[], query: string, own: readonly string[]): string[] {
  const asked = words(query).map((word) => ALIASES[word] ?? word);
  if (!asked.length) {
    const first = own.filter((name) => names.includes(name));
    return [...first, ...names.filter((name) => !first.includes(name))];
  }
  const scored: { name: string; score: number }[] = [];
  for (const name of names) {
    let score = 0;
    for (const word of asked) {
      const found = scoreWord(word, name);
      if (found === null) {
        score = -1;
        break;
      }
      score += found;
    }
    if (score >= 0) scored.push({ name, score });
  }
  return scored.sort((a, b) => b.score - a.score).map(({ name }) => name);
}
