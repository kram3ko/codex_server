<script lang="ts">
  import { Check, ChevronRight, CircleAlert, Loader2 } from "lucide-svelte";

  import type { ToolEvent } from "./toolEvent";

  let { event }: { event: ToolEvent } = $props();
  let open = $state(false);

  const COMMAND_PREVIEW_CHARS = 80;

  // The command of a shell call says more than the tool's name.
  const summary = $derived.by(() => {
    const args = event.args as Record<string, unknown> | undefined;
    const command = typeof args?.command === "string" ? args.command : "";
    return command.length > COMMAND_PREVIEW_CHARS ? `${command.slice(0, COMMAND_PREVIEW_CHARS)}…` : command;
  });
  const expandable = $derived(Boolean(event.args || event.text || event.error));
</script>

<div class="text-sm">
  <button
    class="flex w-full items-center gap-2 py-1 text-left text-[var(--color-text-muted)] transition enabled:hover:text-[var(--color-text)]"
    type="button"
    disabled={!expandable}
    onclick={() => (open = !open)}
  >
    {#if event.status === "running"}
      <Loader2 size={13} class="shrink-0 animate-spin text-[var(--color-accent)]" />
    {:else if event.status === "error"}
      <CircleAlert size={13} class="shrink-0 text-[var(--color-danger)]" />
    {:else}
      <Check size={13} class="shrink-0 text-[var(--color-accent)]" />
    {/if}
    <span class="shrink-0 font-medium text-[var(--color-text)]">{event.name}</span>
    {#if summary}
      <code class="truncate text-xs">{summary}</code>
    {/if}
    {#if expandable}
      <ChevronRight size={13} class="ml-auto shrink-0 transition-transform {open ? 'rotate-90' : ''}" />
    {/if}
  </button>
  {#if open}
    <div class="mb-2 space-y-2">
      {#if event.args}
        <pre class="overflow-x-auto rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-code-bg)] p-3 text-xs text-[var(--color-code-text)]">{JSON.stringify(event.args, null, 2)}</pre>
      {/if}
      {#if event.text}
        <pre class="max-h-72 overflow-auto whitespace-pre-wrap rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-code-bg)] p-3 text-xs text-[var(--color-code-text)]">{event.text}</pre>
      {/if}
      {#if event.error}
        <p class="text-[var(--color-danger)]">
          {#if event.error.code}<code class="mr-1.5 text-xs">{event.error.code}</code>{/if}{event.error.message}
        </p>
      {/if}
    </div>
  {/if}
</div>
