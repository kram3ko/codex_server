import type { CodexUsage } from "../../gen/codex/v1/chat_pb";

// Filled from the usage stream; the chat view and the composer read it.
export const codexLimit = $state<{ until: Date | null; resetCredits: number }>({
  until: null,
  resetCredits: 0
});

let limitEnds: ReturnType<typeof setTimeout> | null = null;

// The limit lifts on its own time even if no new snapshot comes.
export function takeUsage(snapshot: CodexUsage): void {
  const until = snapshot.limitedUntil ? new Date(Number(snapshot.limitedUntil.seconds) * 1000) : null;
  if (limitEnds) clearTimeout(limitEnds);
  limitEnds = null;
  codexLimit.resetCredits = snapshot.resetCredits;
  codexLimit.until = until && until.getTime() > Date.now() ? until : null;
  if (codexLimit.until) {
    limitEnds = setTimeout(() => (codexLimit.until = null), codexLimit.until.getTime() - Date.now());
  }
}
