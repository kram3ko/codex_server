import type { MessageInitShape } from "@bufbuild/protobuf";

import type { ReviewTargetSchema } from "../../gen/codex/v1/chat_pb";

export type ReviewTargetInit = MessageInitShape<typeof ReviewTargetSchema>;

export type PendingUpload = {
  key: string;
  name: string;
  previewUrl: string;
  uploadId?: bigint;
  status: "uploading" | "ready" | "failed";
  error?: string;
};

export type ComposerDraft = {
  text: string;
  pending: PendingUpload[];
  audioUploadIds: bigint[];
};

export type OutgoingMessage = {
  text: string;
  imageIds: bigint[];
  audioIds: bigint[];
  /** Codex reviews code instead of answering `text`. */
  review?: ReviewTargetInit;
};

type Reactive = <T extends object>(value: T) => T;

const UNSAVED_CHAT = "new";

// What is typed and attached belongs to the chat it was started in: an upload
// that finishes after a switch still lands in its own chat's draft.
export class ComposerDrafts {
  private readonly byChat = new Map<string, ComposerDraft>();

  constructor(private readonly reactive: Reactive = (value) => value) {}

  of(chatId: bigint | null): ComposerDraft {
    const key = chatId?.toString() ?? UNSAVED_CHAT;
    let draft = this.byChat.get(key);
    if (!draft) {
      draft = this.reactive<ComposerDraft>({ text: "", pending: [], audioUploadIds: [] });
      this.byChat.set(key, draft);
    }
    return draft;
  }

  discard(chatId: bigint): void {
    const key = chatId.toString();
    const draft = this.byChat.get(key);
    if (!draft) return;
    releasePreviews(draft.pending);
    this.byChat.delete(key);
  }
}

export function isUploading(draft: ComposerDraft): boolean {
  return draft.pending.some((item) => item.status === "uploading");
}

export function isSendable(draft: ComposerDraft): boolean {
  if (isUploading(draft)) return false;
  return (
    draft.text.trim().length > 0 ||
    draft.pending.some((item) => item.status === "ready") ||
    draft.audioUploadIds.length > 0
  );
}

export function addPending(draft: ComposerDraft, item: PendingUpload): void {
  draft.pending = [...draft.pending, item];
}

export function settlePending(
  draft: ComposerDraft,
  key: string,
  outcome: { uploadId: bigint } | { error: string }
): void {
  draft.pending = draft.pending.map((item) => {
    if (item.key !== key) return item;
    return "uploadId" in outcome
      ? { ...item, uploadId: outcome.uploadId, status: "ready" }
      : { ...item, status: "failed", error: outcome.error };
  });
}

export function removePending(draft: ComposerDraft, key: string): void {
  releasePreviews(draft.pending.filter((item) => item.key === key));
  draft.pending = draft.pending.filter((item) => item.key !== key);
}

/** Empties the draft and returns what it held, ready to be sent. */
export function takeMessage(draft: ComposerDraft, extraAudio: bigint[] = []): OutgoingMessage {
  const message: OutgoingMessage = {
    text: draft.text.trim(),
    imageIds: draft.pending.flatMap((item) =>
      item.status === "ready" && item.uploadId !== undefined ? [item.uploadId] : []
    ),
    audioIds: [...draft.audioUploadIds, ...extraAudio]
  };
  releasePreviews(draft.pending);
  draft.text = "";
  draft.pending = [];
  draft.audioUploadIds = [];
  return message;
}

function releasePreviews(items: PendingUpload[]): void {
  for (const item of items) if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
}
