import type { QueuedMessage } from "../../gen/codex/v1/queue_pb";
import { queueClient } from "../../shared/lib/clients";

/** Messages waiting behind the running turn of the chat on screen. */
export class MessageQueue {
  items = $state<QueuedMessage[]>([]);
  private chatId: bigint | null = null;

  async load(chatId: bigint): Promise<void> {
    if (this.chatId !== chatId) this.items = [];
    this.chatId = chatId;
    const response = await queueClient.listQueuedMessages({ chatId });
    if (this.chatId === chatId) this.items = response.messages;
  }

  clear(): void {
    this.chatId = null;
    this.items = [];
  }

  async add(chatId: bigint, text: string, uploadIds: bigint[]): Promise<void> {
    await queueClient.queueMessage({ chatId, text, uploadIds });
    await this.load(chatId);
  }

  async remove(chatId: bigint, id: bigint): Promise<void> {
    await queueClient.deleteQueuedMessage({ chatId, id });
    await this.load(chatId);
  }

  /** False when the server started nothing: the chat is busy or the limit is reached. */
  async sendNext(chatId: bigint): Promise<boolean> {
    const response = await queueClient.sendQueued({ chatId });
    await this.load(chatId);
    return response.started;
  }
}
