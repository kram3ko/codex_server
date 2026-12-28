// What Codex said about a turn besides the reply: live as `notice` events,
// and kept with the reply in `meta.notices`.
export const NOTICE_COMPACTED = "compacted";
export const NOTICE_REROUTED = "rerouted";
export const NOTICE_WARNING = "warning";

export type Notice = { kind: string; text: string };

export function noticesFrom(raw: unknown): Notice[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((entry) => {
    const obj = (entry ?? {}) as Record<string, unknown>;
    if (typeof obj.kind !== "string") return [];
    return [{ kind: obj.kind, text: typeof obj.text === "string" ? obj.text : "" }];
  });
}

export function noticeLabel(notice: Notice): string {
  switch (notice.kind) {
    case NOTICE_COMPACTED:
      return "Context compacted";
    case NOTICE_REROUTED:
      return `Model switched: ${notice.text}`;
    default:
      return notice.text;
  }
}
