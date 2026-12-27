import type { AgentQuestion } from "../../gen/codex/v1/chat_pb";

/** One answer goes as written; several are labelled with their question. */
export function answerText(questions: readonly AgentQuestion[], answers: readonly string[]): string {
  if (questions.length === 1) return answers[0] ?? "";
  return questions.map((question, index) => `${question.title}\n${answers[index] ?? ""}`).join("\n\n");
}
