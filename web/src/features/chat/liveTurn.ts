import type { Attachment as ChatAttachment } from "../../gen/codex/v1/chat_pb";
import type { Message as ChatMessage } from "../../gen/codex/v1/message_pb";
import type { LiveProgress } from "./liveProgress";
import type { ToolEvent } from "./toolEvent";

// Each visit or turn owns a distinct signal, even when returning to the same chat.
export class ChatView {
  private controller = new AbortController();

  get signal() {
    return this.controller.signal;
  }

  renew() {
    this.controller.abort();
    this.controller = new AbortController();
    return this.signal;
  }

  async afterDrain(signal: AbortSignal, drained: Promise<void>, commit: () => void) {
    await drained;
    if (signal === this.signal && !signal.aborted) commit();
  }

  dispose() {
    this.controller.abort();
  }
}

export const ROLE_USER = 1;
export const ROLE_ASSISTANT = 2;

export type LiveDraft = {
  clientId: string;
  messages: ChatMessage[];
  text: string;
  streamedPrefix: string;
  lastEventId: string;
  serverTurnId: bigint | null;
  tools: ToolEvent[];
  attachments: ChatAttachment[];
  progress: LiveProgress;
  draftStartedAt: number | undefined;
  lastActivityAt: number | undefined;
};

export type ScrollTarget = "bottom" | "stream";

export type ScrollIntent = {
  seq: number;
  target: ScrollTarget;
};

export function clientIdOf(message: ChatMessage): string | undefined {
  const meta = message.meta as Record<string, unknown> | undefined;
  const cid = meta?.client_id;
  return typeof cid === "string" ? cid : undefined;
}

export function isEmptyAssistantMessage(message: ChatMessage): boolean {
  if (message.role !== ROLE_ASSISTANT || message.text.trim()) return false;
  const meta = message.meta as Record<string, unknown> | undefined;
  return !meta?.partial && !meta?.calls && !meta?.upload_ids;
}

export function suffixAfterPrefix(prefix: string, source: string, current: string): string {
  if (!prefix) return source || current;
  if (!source) return current;
  if (source.startsWith(prefix)) return source.slice(prefix.length) || current;
  return current || source;
}

/** What of the final text the typewriter has not been given yet. */
export function unshownTail(prefix: string, finalText: string, shown: string): string {
  const own = prefix && finalText.startsWith(prefix) ? finalText.slice(prefix.length) : finalText;
  return own.length > shown.length && own.startsWith(shown) ? own.slice(shown.length) : "";
}

/** Puts the stored reply where its placeholder stood, or at the end when the
 * placeholder is gone; a reply with nothing to show leaves no row. */
/** The user's own copy of a message takes the id it was stored under. */
export function withStoredId(messages: ChatMessage[], localId: bigint, storedId: bigint): ChatMessage[] {
  return messages.map((m) => (m.id === localId ? { ...m, id: storedId } : m));
}

export function withStoredReply(
  messages: ChatMessage[],
  clientId: string,
  stored: ChatMessage
): ChatMessage[] {
  const worthShowing = !isEmptyAssistantMessage(stored);
  if (messages.some((m) => clientIdOf(m) === clientId)) {
    return worthShowing
      ? messages.map((m) => (clientIdOf(m) === clientId ? stored : m))
      : messages.filter((m) => clientIdOf(m) !== clientId);
  }
  if (worthShowing && !messages.some((m) => m.id === stored.id)) return [...messages, stored];
  return messages;
}

/** What the user adds to a running turn goes above the reply still streaming,
 * under the part of it shown so far, which closes as a message of its own. */
export function withSteered(
  messages: ChatMessage[],
  streamingClientId: string | null,
  added: ChatMessage,
  shownSoFar: ChatMessage | null
): ChatMessage[] {
  const at = streamingClientId
    ? messages.findIndex((m) => clientIdOf(m) === streamingClientId)
    : -1;
  if (at < 0) return [...messages, added];
  const rows = shownSoFar ? [shownSoFar, added] : [added];
  return [...messages.slice(0, at), ...rows, ...messages.slice(at)];
}

const TURN_ERRORS: Record<string, string> = {
  "turn_timeout:stale-turn-notifications":
    "Codex завис — thread скинуто, історію (20 останніх повідомлень) буде відновлено на наступному turn'і. Повтори запит.",
  "turn_busy:": "Інший turn у цьому чаті вже активний — почекай завершення.",
  "usage_limit:": "Codex limit reached. Send again after it resets, or queue the message."
};

export function turnErrorText(code: string, detail: string | undefined): string {
  return TURN_ERRORS[`${code}:${detail ?? ""}`] ?? TURN_ERRORS[`${code}:`] ?? (detail || code);
}
