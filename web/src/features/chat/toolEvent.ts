import type { ToolError } from "../../gen/codex/v1/chat_pb";

export type ToolEvent = {
  id: string;
  name: string;
  args?: unknown;
  text?: string;
  error?: ToolError;
  status: "running" | "done" | "error";
};

type ToolOutcome = { name: string; text: string; error?: ToolError };

function nextId(tools: ToolEvent[]): string {
  return `${Date.now()}:${tools.length}`;
}

export function withToolCall(tools: ToolEvent[], name: string, args: unknown): ToolEvent[] {
  return [...tools, { id: nextId(tools), name, args, status: "running" }];
}

/** A result closes the oldest running call of that tool, or stands alone when none is open. */
export function withToolResult(tools: ToolEvent[], result: ToolOutcome): ToolEvent[] {
  const settled = {
    text: result.text,
    error: result.error,
    status: result.error ? ("error" as const) : ("done" as const)
  };
  const open = tools.findIndex((tool) => tool.name === result.name && tool.status === "running");
  if (open < 0) return [...tools, { id: nextId(tools), name: result.name, ...settled }];
  return tools.map((tool, index) => (index === open ? { ...tool, ...settled } : tool));
}
