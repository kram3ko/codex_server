import type { Chat } from "../../gen/codex/v1/chat_pb";

export function chatName(chat: Chat, telegram: boolean): string {
  if (chat.title) return chat.title;
  if (!telegram) return `Chat #${chat.id}`;
  if (chat.tgTopicId !== undefined) return `Telegram · topic ${chat.tgTopicId}`;
  // Telegram gives groups negative ids and private chats positive ones.
  return chat.tgChatId !== undefined && chat.tgChatId < 0n ? "Telegram group" : "Telegram";
}
