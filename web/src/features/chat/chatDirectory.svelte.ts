import type { Chat, ChatSearchHit } from "../../gen/codex/v1/chat_pb";
import { chatClient } from "../../shared/lib/clients";

const CHAT_LIST_LIMIT = 100;
const SEARCH_LIMIT = 30;

function byPinThenActivity(a: Chat, b: Chat): number {
  const pinned = Number(b.pinnedAt?.seconds ?? 0n) - Number(a.pinnedAt?.seconds ?? 0n);
  if (pinned !== 0) return pinned;
  return Number(b.lastMsgAt?.seconds ?? 0n) - Number(a.lastMsgAt?.seconds ?? 0n);
}

/** The account's chats as the sidebar lists them. */
export class ChatDirectory {
  chats = $state<Chat[]>([]);
  archived = $state<Chat[]>([]);

  get first(): Chat | null {
    return this.chats[0] ?? null;
  }

  async load(): Promise<void> {
    const response = await chatClient.listChats({ pagination: { limit: CHAT_LIST_LIMIT } });
    this.chats = [...response.chats];
  }

  async create(title: string): Promise<Chat> {
    const chat = await chatClient.createChat({ title });
    this.chats = [chat, ...this.chats];
    return chat;
  }

  async rename(chat: Chat, title: string): Promise<Chat> {
    const renamed = await chatClient.renameChat({ chatId: chat.id, title });
    this.chats = this.chats.map((c) => (c.id === chat.id ? renamed : c));
    return renamed;
  }

  async remove(chat: Chat): Promise<void> {
    await chatClient.deleteChat({ chatId: chat.id });
    this.chats = this.chats.filter((c) => c.id !== chat.id);
    this.archived = this.archived.filter((c) => c.id !== chat.id);
  }

  async setPinned(chat: Chat, pinned: boolean): Promise<Chat> {
    const updated = await chatClient.setChatPinned({ chatId: chat.id, pinned });
    this.chats = this.chats.map((c) => (c.id === chat.id ? updated : c)).sort(byPinThenActivity);
    return updated;
  }

  async setProject(chat: Chat, project: string | null, related: string[]): Promise<Chat> {
    const updated = await chatClient.setChatProject({
      chatId: chat.id,
      project: project ?? undefined,
      relatedProjects: related
    });
    this.chats = this.chats.map((c) => (c.id === chat.id ? updated : c));
    return updated;
  }

  async setArchived(chat: Chat, archived: boolean): Promise<Chat> {
    const updated = await chatClient.setChatArchived({ chatId: chat.id, archived });
    const others = (list: Chat[]) => list.filter((c) => c.id !== chat.id);
    this.chats = archived ? others(this.chats) : [...others(this.chats), updated].sort(byPinThenActivity);
    this.archived = archived ? [updated, ...others(this.archived)] : others(this.archived);
    return updated;
  }

  async loadArchived(): Promise<void> {
    const response = await chatClient.listChats({
      pagination: { limit: CHAT_LIST_LIMIT },
      archived: true
    });
    this.archived = [...response.chats];
  }

  async search(query: string): Promise<ChatSearchHit[]> {
    const response = await chatClient.searchChats({ query, pagination: { limit: SEARCH_LIMIT } });
    return [...response.hits];
  }

  /** A branch lands on top of the list, where a new chat would. */
  adopt(chat: Chat): void {
    this.chats = [chat, ...this.chats.filter((c) => c.id !== chat.id)];
  }
}
