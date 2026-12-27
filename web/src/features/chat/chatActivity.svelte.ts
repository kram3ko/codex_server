import { SvelteSet } from "svelte/reactivity";

import type { Chat } from "../../gen/codex/v1/chat_pb";
import { chatClient } from "../../shared/lib/clients";

const BACKOFF_INITIAL_MS = 1_000;
const BACKOFF_MAX_MS = 30_000;

/** Which chats have a turn running on the server, for the whole account. */
export class ChatActivity {
  readonly busy = new SvelteSet<bigint>();
  private readonly turns = new Map<bigint, bigint>();
  private abort: AbortController | null = null;

  sync(chats: Chat[]): void {
    this.busy.clear();
    this.turns.clear();
    for (const chat of chats) {
      if (!chat.activeTurnId) continue;
      this.busy.add(chat.id);
      this.turns.set(chat.id, chat.activeTurnId);
    }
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
    const running = this.turns.get(chatId);
    if (running !== undefined && running !== turnId) return;
    this.turns.delete(chatId);
    this.busy.delete(chatId);
  }

  /**
   * Follows the activity stream, reporting each chat whose turn started or
   * ended; after a drop `resync` reloads the snapshot.
   */
  async follow(resync: () => void, changed: (chatId: bigint) => void): Promise<void> {
    this.abort?.abort();
    const ctrl = new AbortController();
    this.abort = ctrl;
    let backoff = BACKOFF_INITIAL_MS;
    while (!ctrl.signal.aborted) {
      try {
        for await (const ev of chatClient.streamChatActivity({}, { signal: ctrl.signal })) {
          backoff = BACKOFF_INITIAL_MS;
          if (ev.kind.case === "turnStarted") {
            this.turns.set(ev.chatId, ev.kind.value.turnId);
            this.busy.add(ev.chatId);
          } else if (ev.kind.case === "turnEnded") {
            this.shown(ev.chatId, ev.kind.value.turnId);
          } else {
            continue;
          }
          changed(ev.chatId);
        }
        return;
      } catch {
        if (ctrl.signal.aborted) return;
        resync();
        await new Promise((resolve) => setTimeout(resolve, backoff));
        backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
      }
    }
  }

  stop(): void {
    this.abort?.abort();
  }
}
