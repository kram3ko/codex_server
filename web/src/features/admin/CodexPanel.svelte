<script lang="ts">
  import { onMount } from "svelte";
  import { Minimize2, RefreshCw, Save } from "lucide-svelte";

  import type { Chat } from "../../gen/codex/v1/chat_pb";
  import { chatClient } from "../../shared/lib/clients";
  import { callCodex } from "../../shared/lib/codex";
  import CodexAccounts from "./CodexAccounts.svelte";
  import { settingsApi, type RuntimeLimits } from "./settingsApi";

  type Diagnostics = {
    process: { residentMemoryBytes: number | null };
    gauges: { name: string; value: number }[];
  };
  type McpServer = {
    name: string;
    authStatus: string;
    tools: Record<string, unknown>;
    toolsError: string | null;
  };
  type MemoryStatus = { v2ConsolidatedThreads: number; v2Ready: boolean };

  const CHAT_LIST_LIMIT = 100;
  const BYTES_PER_MB = 1024 * 1024;

  let limits = $state<RuntimeLimits | null>(null);
  let chats = $state<Chat[]>([]);
  let diagnostics = $state<Diagnostics | null>(null);
  let servers = $state<McpServer[]>([]);
  let memory = $state<MemoryStatus | null>(null);
  let loading = $state(true);
  let busy = $state(false);
  let error = $state("");
  let notice = $state("");

  function messageOf(exc: unknown): string {
    return exc instanceof Error ? exc.message : "Request failed";
  }

  async function load() {
    loading = true;
    error = "";
    try {
      const [savedLimits, chatList, process, mcp, memoryStatus] = await Promise.all([
        settingsApi<RuntimeLimits>("/limits"),
        chatClient.listChats({ pagination: { limit: CHAT_LIST_LIMIT } }),
        callCodex<Diagnostics>("server/diagnostics"),
        callCodex<{ data: McpServer[] }>("mcpServerStatus/list"),
        callCodex<MemoryStatus>("memory/status")
      ]);
      limits = savedLimits;
      chats = chatList.chats;
      diagnostics = process;
      servers = mcp.data;
      memory = memoryStatus;
    } catch (exc) {
      error = messageOf(exc);
    } finally {
      loading = false;
    }
  }

  async function act(done: string, action: () => Promise<unknown>) {
    if (busy) return;
    busy = true;
    error = "";
    notice = "";
    try {
      await action();
      notice = done;
    } catch (exc) {
      error = messageOf(exc);
    } finally {
      busy = false;
    }
  }

  function saveCompaction(event: SubmitEvent) {
    event.preventDefault();
    const current = limits;
    if (!current) return;
    void act("Saved. Applies from the next turn.", async () => {
      limits = await settingsApi<RuntimeLimits>("/limits", "PUT", current);
    });
  }

  function compact(chat: Chat) {
    void act(`Compaction started for “${titleOf(chat)}”.`, () =>
      callCodex("thread/compact/start", {}, chat.id)
    );
  }

  function titleOf(chat: Chat): string {
    return chat.title || `Chat #${chat.id}`;
  }

  onMount(() => void load());
</script>

<section class="codex">
  <div class="toolbar">
    <p class="hint">How Codex keeps long chats within the model's context, and how it is doing.</p>
    <button class="icon" title="Reload" disabled={busy || loading} onclick={load}><RefreshCw size={16} /></button>
  </div>
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  {#if notice}<p class="notice" role="status">{notice}</p>{/if}
  <div class="accounts-block"><CodexAccounts /></div>
  {#if loading}
    <p class="empty">Loading…</p>
  {:else}
    {#if limits}
      <form onsubmit={saveCompaction}>
        <fieldset>
          <legend>Automatic compaction</legend>
          <label>Compact at, tokens
            <input type="number" min="0" step="1000" required bind:value={limits.compaction.token_limit} />
            <small>Context size that triggers compaction. 0 keeps Codex's own limit.</small>
          </label>
          <label>Compact after a reply at, %
            <input type="number" min="0" max="100" required bind:value={limits.compaction.after_reply_percent} />
            <small>Share of the context in use once a reply ends. 0 turns it off.</small>
          </label>
          <label class="check">
            <input type="checkbox" bind:checked={limits.compaction.background} />
            Compact in the background during a turn
          </label>
          <label>Background compaction at, %
            <input type="number" min="1" max="100" required disabled={!limits.compaction.background} bind:value={limits.compaction.background_percent} />
            <small>Share of the context that starts it.</small>
          </label>
        </fieldset>
        <footer><button class="primary" type="submit" disabled={busy}><Save size={16} />Save</button></footer>
      </form>
    {/if}

    <h2>Compact a chat now</h2>
    <p class="hint">Shortens the chat's history inside Codex; the messages on screen stay. A chat with a turn running is left alone.</p>
    {#if chats.length}
      <ul class="rows">
        {#each chats as chat (chat.id.toString())}
          <li>
            <span class="truncate">{titleOf(chat)}</span>
            <button type="button" disabled={busy || chat.activeTurnId !== undefined} onclick={() => compact(chat)}>
              <Minimize2 size={15} />Compact
            </button>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="empty">No chats yet.</p>
    {/if}

    <h2>Maintenance</h2>
    <div class="actions">
      <button type="button" disabled={busy} onclick={() => act("History files are being compressed in the background.", () => callCodex("rollout/compress"))}>
        Compress history files
      </button>
      <button type="button" disabled={busy} onclick={() => act("MCP servers reloaded.", async () => { await callCodex("config/mcpServer/reload"); await load(); })}>
        Reload MCP servers
      </button>
    </div>

    <h2>Status</h2>
    <dl>
      {#if diagnostics}
        {#if diagnostics.process.residentMemoryBytes !== null}
          <div><dt>Codex memory</dt><dd>{Math.round(diagnostics.process.residentMemoryBytes / BYTES_PER_MB)} MB</dd></div>
        {/if}
        {#each diagnostics.gauges as gauge (gauge.name)}
          <div><dt>{gauge.name}</dt><dd>{gauge.value}</dd></div>
        {/each}
      {/if}
      {#if memory}
        <div><dt>Memory ready</dt><dd>{memory.v2Ready ? "yes" : "no"} · {memory.v2ConsolidatedThreads} threads</dd></div>
      {/if}
    </dl>

    <h2>MCP servers</h2>
    <ul class="rows">
      {#each servers as server (server.name)}
        <li>
          <span class="truncate">{server.name}</span>
          <span class={["state", { bad: server.toolsError !== null }]}>
            {server.toolsError ?? `${Object.keys(server.tools).length} tools · ${server.authStatus}`}
          </span>
        </li>
      {/each}
    </ul>
  {/if}
</section>

<style>
  .codex { max-width: 640px; }
  .accounts-block { margin-bottom: 28px; }
  .toolbar, footer, .actions { display: flex; align-items: center; gap: 10px; }
  .toolbar { justify-content: space-between; margin-bottom: 20px; }
  .hint { font-size: 13px; color: var(--color-text-muted); }
  h2 { margin: 28px 0 8px; font-size: 12px; font-weight: 500; color: var(--color-text-muted); text-transform: uppercase; letter-spacing: 0.04em; }
  form { display: flex; flex-direction: column; gap: 16px; }
  fieldset { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; border: 1px solid var(--color-border); border-radius: 8px; padding: 16px; }
  legend { padding: 0 6px; font-size: 12px; font-weight: 500; color: var(--color-text-muted); text-transform: uppercase; letter-spacing: 0.04em; }
  label { display: flex; flex-direction: column; gap: 7px; font-size: 13px; }
  label.check { flex-direction: row; align-items: center; gap: 8px; }
  input[type="number"] { width: 100%; min-width: 0; border: 1px solid var(--color-border); border-radius: 6px; background: var(--color-surface); color: var(--color-text); padding: 9px 10px; font-size: 13px; }
  input:disabled { opacity: 0.5; }
  small { font-size: 11px; color: var(--color-text-muted); }
  button { display: inline-flex; align-items: center; justify-content: center; gap: 7px; min-height: 34px; padding: 6px 10px; border-radius: 6px; font-size: 13px; }
  button:hover:not(:disabled) { background: var(--color-accent-soft); }
  button:disabled { opacity: 0.5; cursor: default; }
  .icon { width: 34px; padding: 0; flex-shrink: 0; }
  .primary { background: var(--color-accent-soft); color: var(--color-accent); }
  .actions button, .rows button { border: 1px solid var(--color-border); }
  .error, .notice { margin: 12px 0; font-size: 13px; }
  .error { color: var(--color-danger); }
  .notice { color: var(--color-accent); }
  .empty { padding: 24px; text-align: center; color: var(--color-text-muted); font-size: 13px; }
  footer { justify-content: flex-end; }
  .rows { display: flex; flex-direction: column; margin-top: 10px; border: 1px solid var(--color-border); border-radius: 8px; }
  .rows li { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 12px; font-size: 13px; }
  .rows li + li { border-top: 1px solid var(--color-border); }
  .state { flex-shrink: 0; font-size: 12px; color: var(--color-text-muted); }
  .state.bad { color: var(--color-danger); }
  dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; }
  dl div { border: 1px solid var(--color-border); border-radius: 8px; padding: 10px 12px; }
  dt { font-size: 11px; color: var(--color-text-muted); }
  dd { margin-top: 2px; font-size: 15px; font-variant-numeric: tabular-nums; }
</style>
