import type { Chat } from "../../gen/codex/v1/chat_pb";

export type ChatGroup = { label: string; chats: Chat[] };

const MS_PER_SECOND = 1000;
const RECENT_DAYS = 7;
const PINNED = "Pinned";
const LABELS = ["Today", "Yesterday", `Previous ${RECENT_DAYS} days`, "Earlier"] as const;

function startOfDay(date: Date, daysBack: number): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() - daysBack).getTime();
}

// Pinned chats come first; the rest fall into buckets by the reader's local
// calendar days, keeping the order chats came in.
export function groupChats(chats: readonly Chat[], now: Date): ChatGroup[] {
  const bounds = [startOfDay(now, 0), startOfDay(now, 1), startOfDay(now, RECENT_DAYS)];
  const buckets: Chat[][] = LABELS.map(() => []);
  const pinned = chats.filter((chat) => chat.pinnedAt);
  for (const chat of chats) {
    if (chat.pinnedAt) continue;
    const stamp = chat.lastMsgAt ?? chat.createdAt;
    const at = stamp ? Number(stamp.seconds) * MS_PER_SECOND : 0;
    const index = bounds.findIndex((bound) => at >= bound);
    buckets[index === -1 ? bounds.length : index]?.push(chat);
  }
  const dated = LABELS.map((label, index) => ({ label, chats: buckets[index] ?? [] }));
  return [{ label: PINNED, chats: pinned }, ...dated].filter((group) => group.chats.length > 0);
}
