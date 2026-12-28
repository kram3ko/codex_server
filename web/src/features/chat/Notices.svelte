<script lang="ts">
  import { Minimize2, Shuffle, TriangleAlert } from "lucide-svelte";

  import { NOTICE_COMPACTED, NOTICE_REROUTED, noticeLabel, type Notice } from "./notices";

  let { notices }: { notices: Notice[] } = $props();
</script>

{#if notices.length}
  <ul class="flex flex-col gap-1" aria-label="Codex notices">
    {#each notices as notice, index (index)}
      <li class={["notice", { warn: notice.kind !== NOTICE_COMPACTED }]}>
        {#if notice.kind === NOTICE_COMPACTED}
          <Minimize2 size={13} class="shrink-0" />
        {:else if notice.kind === NOTICE_REROUTED}
          <Shuffle size={13} class="shrink-0" />
        {:else}
          <TriangleAlert size={13} class="shrink-0" />
        {/if}
        <span>{noticeLabel(notice)}</span>
      </li>
    {/each}
  </ul>
{/if}

<style>
  .notice {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    width: fit-content;
    max-width: 100%;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid var(--color-border);
    color: var(--color-text-muted);
    font-size: 12px;
  }
  .notice.warn {
    border-color: color-mix(in srgb, #d97706 45%, transparent);
    color: #b45309;
  }
  .notice span {
    overflow-wrap: anywhere;
  }
</style>
