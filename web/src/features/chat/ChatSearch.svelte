<script lang="ts">
  import { Search, X } from "lucide-svelte";

  import type { Chat, ChatSearchHit } from "../../gen/codex/v1/chat_pb";

  let {
    search,
    onselect,
    onactive
  }: {
    search: (query: string) => Promise<ChatSearchHit[]>;
    onselect: (chat: Chat) => void;
    /** True while a query is typed: the list below gives way to the results. */
    onactive: (active: boolean) => void;
  } = $props();

  const TYPING_PAUSE_MS = 250;

  let query = $state("");
  let hits = $state<ChatSearchHit[]>([]);
  let searching = $state(false);
  let failed = $state(false);
  let timer: ReturnType<typeof setTimeout> | null = null;
  // Only the newest query's answer is shown; slower earlier ones are dropped.
  let asked = 0;

  function typed() {
    const text = query.trim();
    onactive(text.length > 0);
    if (timer) clearTimeout(timer);
    if (!text) {
      hits = [];
      searching = false;
      return;
    }
    searching = true;
    timer = setTimeout(() => void run(text), TYPING_PAUSE_MS);
  }

  async function run(text: string) {
    const mine = ++asked;
    try {
      const found = await search(text);
      if (mine !== asked) return;
      hits = found;
      failed = false;
    } catch {
      if (mine === asked) failed = true;
    } finally {
      if (mine === asked) searching = false;
    }
  }

  function clear() {
    query = "";
    typed();
  }

  function pick(chat: Chat) {
    onselect(chat);
    clear();
  }

  $effect(() => () => {
    if (timer) clearTimeout(timer);
  });
</script>

<div class="relative px-2 pb-2">
  <Search size={14} class="pointer-events-none absolute left-4.5 top-2.5 text-[var(--color-text-muted)]" />
  <input
    bind:value={query}
    class="row-input pl-8"
    placeholder="Search chats"
    type="search"
    oninput={typed}
    onkeydown={(e) => e.key === "Escape" && clear()}
  />
  {#if query}
    <button class="icon-btn absolute right-3 top-1 size-7" title="Clear search" type="button" onclick={clear}>
      <X size={14} />
    </button>
  {/if}
</div>

{#if query.trim()}
  <div class="min-h-0 flex-1 overflow-y-auto border-t border-[var(--color-border)] px-2 py-2">
    {#if failed}
      <p class="px-2 py-4 text-center text-sm text-[var(--color-danger)]">Search failed</p>
    {:else if !hits.length}
      <p class="px-2 py-4 text-center text-sm text-[var(--color-text-muted)]">
        {searching ? "Searching…" : "Nothing found"}
      </p>
    {:else}
      {#each hits as hit (hit.chat?.id.toString())}
        {#if hit.chat}
          {const chat = $derived(hit.chat)}
          <button class="hit flex w-full flex-col gap-0.5 rounded-[var(--radius-control)] px-2.5 py-2 text-left" type="button" onclick={() => pick(chat)}>
            <span class="truncate text-sm">{chat.title || `Chat #${chat.id}`}{chat.archivedAt ? " · archived" : ""}</span>
            {#if hit.snippet}
              <span class="line-clamp-2 text-xs text-[var(--color-text-muted)]">{hit.snippet}</span>
            {/if}
          </button>
        {/if}
      {/each}
    {/if}
  </div>
{/if}

<style>
  .hit:hover {
    background: var(--color-surface-2);
  }
</style>
