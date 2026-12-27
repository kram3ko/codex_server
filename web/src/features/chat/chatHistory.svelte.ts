import type { Message as ChatMessage } from "../../gen/codex/v1/message_pb";
import { messageClient } from "../../shared/lib/clients";
import { clientIdOf } from "./liveTurn";

const PAGE_SIZE = 10;

/** The messages of the open chat and the paging back through older ones. */
export class ChatHistory {
  messages = $state<ChatMessage[]>([]);
  loadingOlder = $state(false);
  hasMoreOlder = $state(false);

  reset(): void {
    this.messages = [];
    this.loadingOlder = false;
    this.hasMoreOlder = false;
  }

  append(...rows: ChatMessage[]): void {
    this.messages = [...this.messages, ...rows];
  }

  dropClient(clientId: string): void {
    this.messages = this.messages.filter((m) => clientIdOf(m) !== clientId);
  }

  /** False when the chat was left before the page arrived. */
  async loadLatest(chatId: bigint, signal: AbortSignal): Promise<boolean> {
    const page = await this.page(chatId, signal);
    if (signal.aborted) return false;
    this.messages = page.rows;
    this.hasMoreOlder = page.full;
    return true;
  }

  async loadOlder(chatId: bigint, signal: AbortSignal): Promise<void> {
    const oldest = this.messages[0];
    if (this.loadingOlder || !this.hasMoreOlder || !oldest) return;
    this.loadingOlder = true;
    try {
      const page = await this.page(chatId, signal, oldest.id);
      if (signal.aborted) return;
      this.messages = [...page.rows, ...this.messages];
      this.hasMoreOlder = page.full;
    } finally {
      if (!signal.aborted) this.loadingOlder = false;
    }
  }

  private async page(chatId: bigint, signal: AbortSignal, beforeId?: bigint) {
    const response = await messageClient.listMessages(
      { chatId, pagination: { limit: PAGE_SIZE }, ...(beforeId !== undefined ? { beforeId } : {}) },
      { signal }
    );
    return {
      rows: response.messages.filter((m) => m.chatId === chatId),
      full: response.messages.length >= PAGE_SIZE
    };
  }
}
