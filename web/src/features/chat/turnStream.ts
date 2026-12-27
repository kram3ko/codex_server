import { tick } from "svelte";

import type { ChatEvent } from "../../gen/codex/v1/chat_pb";

/** How far a turn has been read; enough to pick its stream up again. */
export type TurnPosition = {
  lastEventId: string;
  serverTurnId: bigint | null;
};

const FROM_THE_START = "0";

export function tailRequest(chatId: bigint, at: TurnPosition) {
  return {
    chatId,
    afterId: at.lastEventId || FROM_THE_START,
    ...(at.serverTurnId !== null ? { turnId: at.serverTurnId } : {})
  };
}

/**
 * Reads a turn's events, keeping `at` current, until `handle` reports the
 * turn's end. False when the stream ran out or the view was left first.
 */
export async function readTurn(
  stream: AsyncIterable<ChatEvent>,
  signal: AbortSignal,
  at: TurnPosition,
  handle: (event: ChatEvent) => Promise<boolean> | boolean
): Promise<boolean> {
  for await (const event of stream) {
    if (signal.aborted) return false;
    if (event.eventId) at.lastEventId = event.eventId;
    if (event.kind.case === "turnStarted") at.serverTurnId = event.kind.value.turnId;
    if (await handle(event)) return true;
    await tick();
  }
  return false;
}
