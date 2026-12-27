import { create } from "@bufbuild/protobuf";
import { TimestampSchema } from "@bufbuild/protobuf/wkt";

import type { Message as ChatMessage } from "../../gen/codex/v1/message_pb";
import { MessageSchema } from "../../gen/codex/v1/message_pb";
import type { OutgoingMessage } from "./drafts";
import { ROLE_ASSISTANT, ROLE_USER } from "./liveTurn";

const MS_PER_SECOND = 1000;
const NANOS_PER_MS = 1_000_000;
// The server names the review on the stored message, which replaces this one.
const REVIEW_PENDING_TEXT = "Code review…";

function now() {
  const ms = Date.now();
  return create(TimestampSchema, {
    seconds: BigInt(Math.floor(ms / MS_PER_SECOND)),
    nanos: (ms % MS_PER_SECOND) * NANOS_PER_MS
  });
}

export function withText(message: ChatMessage, text: string): ChatMessage {
  return create(MessageSchema, { ...message, text });
}

/** Rows shown before the server has stored them. */
export class LocalMessages {
  // Negative ids: database ids are positive, so the two never meet.
  private nextId = -1n;

  placeholder(chatId: bigint, clientId: string): ChatMessage {
    return this.assistant(chatId, "", { client_id: clientId });
  }

  /** The reply as far as it got when the user added to the running turn. */
  partial(chatId: bigint, text: string): ChatMessage {
    return this.assistant(chatId, text, { partial: true });
  }

  steered(chatId: bigint, text: string): ChatMessage {
    return this.user(chatId, text, { steered: true });
  }

  outgoing(chatId: bigint, { text, imageIds, audioIds, review }: OutgoingMessage): ChatMessage {
    const meta: { upload_ids?: number[]; audio_upload_ids?: number[]; review?: boolean } = {};
    if (imageIds.length) meta.upload_ids = imageIds.map((id) => Number(id));
    if (audioIds.length) meta.audio_upload_ids = audioIds.map((id) => Number(id));
    if (review) meta.review = true;
    const shown = review ? REVIEW_PENDING_TEXT : text;
    return this.user(chatId, shown, Object.keys(meta).length ? meta : undefined);
  }

  private assistant(chatId: bigint, text: string, meta: Record<string, string | boolean>) {
    return create(MessageSchema, {
      id: this.nextId--,
      chatId,
      role: ROLE_ASSISTANT,
      text,
      meta,
      createdAt: now()
    });
  }

  private user(chatId: bigint, text: string, meta: Record<string, boolean | number[]> | undefined) {
    return create(MessageSchema, {
      id: this.nextId--,
      chatId,
      role: ROLE_USER,
      text,
      meta,
      createdAt: now()
    });
  }
}
