import { ChatSource, type Chat } from "../../gen/codex/v1/chat_pb";

import { chatName } from "./chatName";

/** A chat with the Telegram bot: read and called here, written to in Telegram. */
export function isTelegramChat(chat: Chat): boolean {
  return chat.source === ChatSource.TELEGRAM;
}

export function chatTitle(chat: Chat): string {
  return chatName(chat, isTelegramChat(chat));
}
