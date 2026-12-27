import type { Attachment as ChatAttachment, ChatEvent } from "../../gen/codex/v1/chat_pb";
import type { Message as ChatMessage } from "../../gen/codex/v1/message_pb";
import { NO_PROGRESS, withProgress, type LiveProgress } from "./liveProgress";
import type { LiveDraft } from "./liveTurn";
import { withToolCall, withToolResult, type ToolEvent } from "./toolEvent";
import type { TurnPosition } from "./turnStream";
import { createTypewriter } from "./typewriter.svelte";

/** The reply being streamed: its text, tools and attachments as they arrive. */
export class LiveReply {
  clientId = $state<string | null>(null);
  tools = $state<ToolEvent[]>([]);
  attachments = $state<ChatAttachment[]>([]);
  progress = $state<LiveProgress>(NO_PROGRESS);
  startedAt = $state<number | undefined>(undefined);
  lastActivityAt = $state<number | undefined>(undefined);
  /** Text already closed as its own message when the user added to the turn. */
  prefix = "";
  readonly typer = createTypewriter();

  begin(clientId: string): void {
    this.clear();
    this.clientId = clientId;
    this.startedAt = Date.now();
    this.lastActivityAt = Date.now();
  }

  clear(): void {
    this.clientId = null;
    this.prefix = "";
    this.startedAt = undefined;
    this.lastActivityAt = undefined;
    this.typer.reset();
    this.tools = [];
    this.attachments = [];
    this.progress = NO_PROGRESS;
  }

  /** The user answered: whatever they sent joins the turn the agent waits in. */
  answered(): void {
    this.progress = { ...this.progress, questions: [] };
  }

  /** Folds one streamed event into what is shown; how a turn ends is the caller's. */
  apply(event: ChatEvent): void {
    this.lastActivityAt = Date.now();
    this.progress = withProgress(this.progress, event.kind);
    switch (event.kind.case) {
      case "token":
        this.typer.push(event.kind.value.delta);
        break;
      case "toolCall":
        this.tools = withToolCall(this.tools, event.kind.value.name, event.kind.value.args);
        break;
      case "toolResult":
        this.tools = withToolResult(this.tools, event.kind.value);
        this.attachments = [...this.attachments, ...event.kind.value.attachments];
        break;
    }
  }

  /** Closes the text shown so far, to stand as a message of its own. */
  closeShownText(): string {
    this.typer.flush();
    const shown = this.typer.displayed;
    if (shown.trim()) {
      this.prefix += shown;
      this.typer.reset();
    }
    this.lastActivityAt = Date.now();
    return shown;
  }

  // The arrays are kept by reference: they are reassigned, never mutated, so
  // the snapshot is stable without copying.
  snapshot(clientId: string, messages: ChatMessage[], at: TurnPosition, flush: boolean): LiveDraft {
    if (flush) this.typer.flush();
    return {
      clientId,
      messages,
      text: this.typer.fullText,
      streamedPrefix: this.prefix,
      lastEventId: at.lastEventId,
      serverTurnId: at.serverTurnId,
      tools: this.tools,
      attachments: this.attachments,
      progress: this.progress,
      draftStartedAt: this.startedAt,
      lastActivityAt: this.lastActivityAt
    };
  }

  restore(draft: LiveDraft): void {
    this.clientId = draft.clientId;
    this.prefix = draft.streamedPrefix;
    this.tools = [...draft.tools];
    this.attachments = [...draft.attachments];
    this.progress = draft.progress;
    this.startedAt = draft.draftStartedAt;
    this.lastActivityAt = draft.lastActivityAt;
    this.typer.reset();
    if (draft.text) {
      this.typer.push(draft.text);
      this.typer.flush();
    }
  }
}
