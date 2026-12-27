<script lang="ts">
  import { Check, ChevronRight, CircleAlert, Loader2 } from "lucide-svelte";

  import type { ToolEvent } from "./toolEvent";
  import ToolCall from "./ToolCall.svelte";

  // What the agent did during a turn, folded to one line that names the step
  // in progress, so a long run never pushes the reply off the screen.
  let { tools }: { tools: ToolEvent[] } = $props();

  const failed = $derived(tools.filter((tool) => tool.status === "error").length);
  const current = $derived(tools.find((tool) => tool.status === "running"));
  const currentCommand = $derived.by(() => {
    const args = current?.args as Record<string, unknown> | undefined;
    return typeof args?.command === "string" ? args.command : "";
  });
</script>

{#if tools.length}
  <details class="activity group w-full text-sm">
    <summary class="flex cursor-pointer list-none items-center gap-2 rounded-[var(--radius-control)] py-1 text-[var(--color-text-muted)] transition hover:text-[var(--color-text)]">
      {#if current}
        <Loader2 size={14} class="shrink-0 animate-spin text-[var(--color-accent)]" />
        <span class="shrink-0">{current.name}</span>
        {#if currentCommand}<code class="min-w-0 truncate text-xs">{currentCommand}</code>{/if}
        <span class="shrink-0 tabular-nums">· {tools.length}</span>
      {:else if failed}
        <CircleAlert size={14} class="text-[var(--color-danger)]" />
        <span>{tools.length} {tools.length === 1 ? "action" : "actions"}, {failed} failed</span>
      {:else}
        <Check size={14} class="text-[var(--color-accent)]" />
        <span>{tools.length} {tools.length === 1 ? "action" : "actions"}</span>
      {/if}
      <ChevronRight size={14} class="shrink-0 transition-transform group-open:rotate-90" />
    </summary>
    <ul class="mt-1 border-l border-[var(--color-border)] pl-3">
      {#each tools as tool (tool.id)}
        <li><ToolCall event={tool} /></li>
      {/each}
    </ul>
  </details>
{/if}
