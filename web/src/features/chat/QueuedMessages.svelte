<script lang="ts">
  import { ArrowUp, Clock, Paperclip, X } from "lucide-svelte";

  import type { QueuedMessage } from "../../gen/codex/v1/queue_pb";

  let {
    items,
    idle,
    onremove,
    onsend
  }: {
    items: QueuedMessage[];
    idle: boolean;
    onremove: (id: bigint) => Promise<void>;
    onsend: () => Promise<void>;
  } = $props();
</script>

{#if items.length}
  <div class="shrink-0 px-3 pb-2 md:px-6">
    <section class="glass-soft mx-auto max-w-reading rounded-xl px-3 py-2" aria-label="Queued messages">
      <header class="flex items-center gap-2 pb-1 text-xs text-[var(--color-text-muted)]">
        <Clock size={13} />
        <span class="flex-1">
          {idle ? "Waiting to be sent" : "Sent after this reply"} · {items.length}
        </span>
        {#if idle}
          <button class="send" type="button" onclick={onsend}><ArrowUp size={13} />Send next</button>
        {/if}
      </header>
      <ul>
        {#each items as item (item.id.toString())}
          <li class="flex items-center gap-2 py-1 text-sm">
            <span class="min-w-0 flex-1 truncate">{item.text || "Attached files"}</span>
            {#if item.uploadIds.length}
              <span class="flex shrink-0 items-center gap-1 text-xs text-[var(--color-text-muted)]">
                <Paperclip size={12} />{item.uploadIds.length}
              </span>
            {/if}
            <button class="icon-btn size-6 shrink-0" title="Remove from the queue" type="button" onclick={() => onremove(item.id)}>
              <X size={14} />
            </button>
          </li>
        {/each}
      </ul>
    </section>
  </div>
{/if}

<style>
  .send {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    border-radius: var(--radius-control);
    padding: 2px 8px;
    color: var(--color-accent);
  }
  .send:hover {
    background: var(--color-accent-soft);
  }
</style>
