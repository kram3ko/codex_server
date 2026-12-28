import { SvelteSet } from "svelte/reactivity";

import type { Chat } from "../../gen/codex/v1/chat_pb";
import type { chatClient } from "../../shared/lib/clients";

const BACKOFF_INITIAL_MS = 1_000;
const BACKOFF_MAX_MS = 30_000;

/** Which chats have a turn running on the server, for the whole account. */
export class ChatActivity {
  readonly busy = new SvelteSet<bigint>();
  private readonly turns = new Map<bigint, bigint>();
  private abort: AbortController | null = null;

  private pending: Set<bigint> | null = null;

  constructor(private readonly client: Pick<typeof chatClient, "streamChatActivity">) {}

  async sync(snapshot: Promise<Chat[]>): Promise<Chat[] | null> {
    // Events received while ListChats was in flight take precedence over its snapshot.
    const touched = new Set<bigint>();
    this.pending = touched;
    try {
      const chats = await snapshot;
      if (this.pending !== touched) return null;
      for (const chat of chats) {
        if (touched.has(chat.id)) continue;
        if (chat.activeTurnId) {
          this.turns.set(chat.id, chat.activeTurnId);
          this.busy.add(chat.id);
        } else {
          this.turns.delete(chat.id);
          this.busy.delete(chat.id);
        }
      }
      return chats;
    } finally {
      if (this.pending === touched) this.pending = null;
    }
  }

  started(chatId: bigint): void {
    this.pending?.add(chatId);
    this.busy.add(chatId);
  }

  /** The turn the server reports as running in the chat. */
  turnOf(chatId: bigint): bigint | undefined {
    return this.turns.get(chatId);
  }

  /**
   * The screen is done with a turn. A different one the server started
   * meanwhile keeps the chat busy.
   */
  shown(chatId: bigint, turnId: bigint | null): void {
    this.pending?.add(chatId);
    const running = this.turns.get(chatId);
    if (running !== undefined && running !== turnId) return;
    this.turns.delete(chatId);
    this.busy.delete(chatId);
  }

  /**
   * Follows the activity stream, reporting each chat whose turn started or
   * ended and each saved message that changed. `resync` reloads the snapshot
   * each time the server says it listens, so nothing between is missed.
   */
  async follow(
    resync: () => void,
    changed: (chatId: bigint) => void,
    updated: (chatId: bigint, messageId: bigint) => void
  ): Promise<void> {
    this.abort?.abort();
    const ctrl = new AbortController();
    this.abort = ctrl;
    let backoff = BACKOFF_INITIAL_MS;
    while (!ctrl.signal.aborted) {
      try {
        for await (const ev of this.client.streamChatActivity({}, { signal: ctrl.signal })) {
          if (ctrl.signal.aborted) return;
          backoff = BACKOFF_INITIAL_MS;
          if (ev.kind.case === "ready") {
            resync();
            continue;
          }
          if (ev.kind.case === "turnStarted") {
            this.turns.set(ev.chatId, ev.kind.value.turnId);
            this.started(ev.chatId);
          } else if (ev.kind.case === "turnEnded") {
            this.shown(ev.chatId, ev.kind.value.turnId);
          } else if (ev.kind.case === "messageChanged") {
            updated(ev.chatId, ev.kind.value.messageId);
            continue;
          } else {
            continue;
          }
          changed(ev.chatId);
        }
      } catch {
        // A transport error and a clean server shutdown both need a new subscription.
      }
      if (ctrl.signal.aborted) return;
      await new Promise((resolve) => setTimeout(resolve, backoff));
      if (ctrl.signal.aborted) return;
      backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
    }
  }

  stop(): void {
    this.pending = null;
    this.abort?.abort();
  }
}
