export type Speaker = "you" | "codex";

export interface CallLine {
  speaker: Speaker;
  text: string;
  done: boolean;
}

/** Subtitles keep only the last few utterances on screen. */
export const SHOWN_LINES = 4;

/**
 * Adds a piece of speech: pieces build the speaker's open line, a finished piece replaces it whole.
 * The other side may start talking before a line is finished, so the open line is not always last.
 */
export function addPiece(lines: CallLine[], speaker: Speaker, text: string, done: boolean): CallLine[] {
  const open = [...lines].reverse().find((line) => line.speaker === speaker && !line.done);
  const next = open
    ? lines.map((line) => (line === open ? { speaker, text: done ? text : open.text + text, done } : line))
    : [...lines, { speaker, text, done }];
  return next.filter((line) => line.text.trim() !== "").slice(-SHOWN_LINES);
}
