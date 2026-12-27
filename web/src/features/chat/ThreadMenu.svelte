<script lang="ts">
  import { DropdownMenu } from "bits-ui";
  import { Minimize2, MoreHorizontal, ScanSearch, SquareTerminal, Trash2, X } from "lucide-svelte";

  import type { Chat } from "../../gen/codex/v1/chat_pb";
  import { callCodex } from "../../shared/lib/codex";
  import type { ReviewTargetInit } from "./drafts";
  import ReviewDialog from "./ReviewDialog.svelte";

  type Terminal = {
    processId: string;
    command: string;
    cpuPercent: number | null;
    rssKb: number | null;
  };

  const KB_PER_MB = 1024;
  const NOTICE_VISIBLE_MS = 4_000;

  // Codex-side actions on the chat. A chat gets its thread with the first
  // reply, so the actions on the thread itself wait for it; a review opens one.
  let {
    chat,
    busy,
    onreview
  }: { chat: Chat; busy: boolean; onreview: (review: ReviewTargetInit) => void } = $props();

  let reviewing = $state(false);

  let terminals = $state<Terminal[] | null>(null);
  let working = $state(false);
  let notice = $state("");
  let error = $state("");
  let noticeTimer: ReturnType<typeof setTimeout> | undefined;

  const hasThread = $derived(Boolean(chat.codexThreadId));

  $effect(() => {
    void chat.id;
    terminals = null;
    error = "";
  });

  function show(message: string) {
    notice = message;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => (notice = ""), NOTICE_VISIBLE_MS);
  }

  async function act(action: () => Promise<void>) {
    if (working) return;
    working = true;
    error = "";
    try {
      await action();
    } catch (exc) {
      error = exc instanceof Error ? exc.message : "Request failed";
    } finally {
      working = false;
    }
  }

  const compact = () =>
    act(async () => {
      await callCodex("thread/compact/start", {}, chat.id);
      show("Compacting the context — the messages on screen stay.");
    });

  const loadTerminals = () =>
    act(async () => {
      const page = await callCodex<{ data: Terminal[] }>("thread/backgroundTerminals/list", {}, chat.id);
      terminals = page.data;
    });

  const terminate = (processId: string) =>
    act(async () => {
      await callCodex("thread/backgroundTerminals/terminate", { processId }, chat.id);
      const page = await callCodex<{ data: Terminal[] }>("thread/backgroundTerminals/list", {}, chat.id);
      terminals = page.data;
    });

  const cleanAll = () =>
    act(async () => {
      await callCodex("thread/backgroundTerminals/clean", {}, chat.id);
      terminals = [];
      show("Background terminals stopped.");
    });
</script>

<DropdownMenu.Root>
  <DropdownMenu.Trigger class="icon-btn ml-auto" title="Thread actions" disabled={working}>
    <MoreHorizontal size={18} />
  </DropdownMenu.Trigger>
  <DropdownMenu.Portal>
    <DropdownMenu.Content class="popover" align="end" sideOffset={4}>
      <DropdownMenu.Item class="popover-item" disabled={busy} onSelect={() => (reviewing = true)}>
        <ScanSearch size={15} />Review code…
      </DropdownMenu.Item>
      {#if hasThread}
        <DropdownMenu.Item class="popover-item" disabled={busy} onSelect={compact}>
          <Minimize2 size={15} />Compact context
        </DropdownMenu.Item>
        <DropdownMenu.Item class="popover-item" onSelect={loadTerminals}>
          <SquareTerminal size={15} />Background terminals
        </DropdownMenu.Item>
      {/if}
    </DropdownMenu.Content>
  </DropdownMenu.Portal>
</DropdownMenu.Root>

<ReviewDialog bind:open={reviewing} onstart={onreview} />

{#if notice || error || terminals !== null}
  <div class="panel popover" role="status">
    {#if error}<p class="text-[var(--color-danger)]">{error}</p>{/if}
    {#if notice}<p class="text-[var(--color-text-muted)]">{notice}</p>{/if}
    {#if terminals !== null}
      <header class="flex items-center gap-2">
        <SquareTerminal size={14} />
        <span class="flex-1">Background terminals · {terminals.length}</span>
        {#if terminals.length}
          <button class="action" type="button" disabled={working} onclick={cleanAll}><Trash2 size={13} />Stop all</button>
        {/if}
        <button class="icon-btn size-6" title="Close" type="button" onclick={() => (terminals = null)}><X size={14} /></button>
      </header>
      {#if terminals.length}
        <ul>
          {#each terminals as terminal (terminal.processId)}
            <li class="flex items-center gap-2">
              <code class="min-w-0 flex-1 truncate">{terminal.command}</code>
              {#if terminal.rssKb !== null}<span class="meta">{Math.round(terminal.rssKb / KB_PER_MB)} MB</span>{/if}
              {#if terminal.cpuPercent !== null}<span class="meta">{terminal.cpuPercent.toFixed(0)}% CPU</span>{/if}
              <button class="icon-btn size-6" title="Stop" type="button" disabled={working} onclick={() => terminate(terminal.processId)}><X size={14} /></button>
            </li>
          {/each}
        </ul>
      {:else}
        <p class="text-[var(--color-text-muted)]">Nothing is running in the background.</p>
      {/if}
    {/if}
  </div>
{/if}

<style>
  .panel {
    position: absolute;
    top: calc(100% + 6px);
    right: 12px;
    z-index: 20;
    width: min(420px, calc(100vw - 24px));
    display: flex;
    flex-direction: column;
    gap: 6px;
    border-radius: 12px;
    padding: 10px 12px;
    font-size: 13px;
  }
  .action {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    border-radius: var(--radius-control);
    padding: 2px 8px;
    color: var(--color-danger);
  }
  .action:hover:not(:disabled) {
    background: color-mix(in srgb, var(--color-danger) 10%, transparent);
  }
  .meta {
    flex-shrink: 0;
    font-size: 11px;
    color: var(--color-text-muted);
  }
  code {
    font-size: 12px;
  }
</style>
