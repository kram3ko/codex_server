import type { AgentQuestion, ChatEvent, PlanStep } from "../../gen/codex/v1/chat_pb";
import type { Notice } from "./notices";

// The running command's output is kept as its tail: a build that prints
// megabytes would otherwise sit whole in memory and in the DOM.
export const OUTPUT_TAIL_CHARS = 4_000;
const DIFF_FILE_HEADER = "diff --git ";

/** What the agent is doing besides writing the reply. */
export type LiveProgress = {
  reasoning: string;
  plan: PlanStep[];
  planNote: string;
  output: string;
  outputOf: string;
  diff: string;
  diffTruncated: boolean;
  /** What the agent asked and is waiting on; empty once the user has answered. */
  questions: AgentQuestion[];
  notices: Notice[];
};

export const NO_PROGRESS: LiveProgress = {
  reasoning: "",
  plan: [],
  planNote: "",
  output: "",
  outputOf: "",
  diff: "",
  diffTruncated: false,
  questions: [],
  notices: []
};

export function hasProgress(progress: LiveProgress): boolean {
  return Boolean(
    progress.reasoning || progress.plan.length || progress.output || progress.diff || progress.notices.length
  );
}

/** The progress after one event; the same object when the event is not about progress. */
export function withProgress(progress: LiveProgress, kind: ChatEvent["kind"]): LiveProgress {
  switch (kind.case) {
    case "reasoning":
      return { ...progress, reasoning: progress.reasoning + kind.value.delta };
    case "plan":
      return { ...progress, plan: kind.value.steps, planNote: kind.value.explanation };
    case "output": {
      // A new command starts with a clean screen. Its id decides, so another
      // tool starting meanwhile does not wipe the output.
      const same = kind.value.commandId === progress.outputOf;
      const output = (same ? progress.output : "") + kind.value.delta;
      return { ...progress, output: output.slice(-OUTPUT_TAIL_CHARS), outputOf: kind.value.commandId };
    }
    case "diff":
      return { ...progress, diff: kind.value.diff, diffTruncated: kind.value.truncated };
    case "question":
      return { ...progress, questions: kind.value.questions };
    case "notice":
      return { ...progress, notices: [...progress.notices, { kind: kind.value.kind, text: kind.value.text }] };
    default:
      return progress;
  }
}

export function changedFileCount(diff: string): number {
  return diff.split("\n").filter((line) => line.startsWith(DIFF_FILE_HEADER)).length;
}
