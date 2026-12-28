<script lang="ts">
  import { tick } from "svelte";
  import type { Snippet } from "svelte";
  import { DropdownMenu } from "bits-ui";
  import {
    Archive,
    ArchiveRestore,
    ChevronRight,
    Ellipsis,
    Link2,
    Loader2,
    PanelLeftClose,
    PanelLeftOpen,
    Pencil,
    Pin,
    PinOff,
    SquarePen,
    Send,
    Trash2,
    X
  } from "lucide-svelte";

  import type { Chat, ChatSearchHit } from "../../gen/codex/v1/chat_pb";
  import { formatTime } from "../../shared/lib/time";
  import { groupChats } from "./chatGroups";
  import { chatTitle, isTelegramChat } from "./chatSource";
  import ConfirmDialog from "../../shared/ui/ConfirmDialog.svelte";
  import ChatSearch from "./ChatSearch.svelte";
  import Usage from "./Usage.svelte";

  let {
    navigation,
    account,
    chats,
    selectedId,
    busyChats,
    drawer,
    open,
    onclose,
    onselect,
    oncreate,
    onrename,
    ondelete,
    archived,
    onpin,
    onarchive,
    onloadarchived,
    search
  }: {
    navigation: Snippet<[boolean?]>;
    account: Snippet<[boolean?]>;
    chats: Chat[];
    selectedId: bigint | null;
    busyChats: ReadonlySet<bigint>;
    /** On a narrow screen the sidebar slides over the chat instead of sitting beside it. */
    drawer: boolean;
    open: boolean;
    onclose: () => void;
    onselect: (chat: Chat) => void;
    oncreate: (title: string) => void;
    onrename: (chat: Chat, title: string) => void;
    ondelete: (chat: Chat) => void;
    archived: Chat[];
    onpin: (chat: Chat, pinned: boolean) => void;
    onarchive: (chat: Chat, archived: boolean) => void;
    onloadarchived: () => void;
    search: (query: string) => Promise<ChatSearchHit[]>;
  } = $props();

  const COLLAPSED_KEY = "chatSidebarCollapsed";
  const RAIL_INITIAL_CHARS = 2;

  const groups = $derived(groupChats(chats, new Date()));

  let collapsedChoice = $state(localStorage.getItem(COLLAPSED_KEY) === "1");
  const collapsed = $derived(collapsedChoice && !drawer);

  function setCollapsed(next: boolean) {
    collapsedChoice = next;
    localStorage.setItem(COLLAPSED_KEY, next ? "1" : "0");
  }

  function expandAndCreate() {
    setCollapsed(false);
    void startCreate();
  }

  function chatInitial(chat: Chat): string {
    const letters = [...(chat.title ?? "").trim()].slice(0, RAIL_INITIAL_CHARS).join("");
    return letters || "#";
  }

  let creating = $state(false);
  let createDraft = $state("");
  let createInput = $state<HTMLInputElement | null>(null);

  let editingId = $state<bigint | null>(null);
  let editDraft = $state("");
  let editInput = $state<HTMLInputElement | null>(null);

  async function startCreate() {
    creating = true;
    createDraft = "";
    await tick();
    createInput?.focus();
  }

  function cancelCreate() {
    creating = false;
    createDraft = "";
  }

  function commitCreate(e?: Event) {
    e?.preventDefault();
    // Idempotent: onsubmit + onblur fire back-to-back when the input unmounts;
    // without this guard each Enter would create two chats.
    if (!creating) return;
    const draft = createDraft.trim();
    cancelCreate();
    oncreate(draft);
  }

  async function startEdit(chat: Chat) {
    editingId = chat.id;
    editDraft = chat.title ?? "";
    await tick();
    editInput?.focus();
    editInput?.select();
  }

  function cancelEdit() {
    editingId = null;
    editDraft = "";
  }

  function commitEdit(chat: Chat, e?: Event) {
    e?.preventDefault();
    // Same idempotency reason as commitCreate — submit + blur duplicate.
    if (editingId !== chat.id) return;
    const next = editDraft.trim();
    cancelEdit();
    if (next && next !== (chat.title ?? "")) onrename(chat, next);
  }

  let deleting = $state<Chat | null>(null);
  let searching = $state(false);
  let showArchived = $state(false);

  function toggleArchived() {
    showArchived = !showArchived;
    if (showArchived) onloadarchived();
  }

  const titleOf = chatTitle;
</script>

<aside
  class={["sidebar glass-sidebar flex min-h-0 shrink-0 flex-col border-r border-[var(--color-border)]", collapsed ? 'w-14' : 'w-64', { drawer, open }]}
>
  <header class="flex h-12 shrink-0 items-center gap-2 px-3 {collapsed ? 'justify-center' : 'justify-between'}">
    {#if !collapsed}
      <span class="px-1 text-[15px] font-semibold tracking-tight">Codex</span>
    {/if}
    {#if drawer}
      <button class="icon-btn" title="Close" type="button" onclick={onclose}><X size={18} /></button>
    {:else if collapsed}
      <button class="icon-btn" title="Expand sidebar" type="button" onclick={() => setCollapsed(false)}><PanelLeftOpen size={18} /></button>
    {:else}
      <button class="icon-btn" title="Collapse sidebar" type="button" onclick={() => setCollapsed(true)}><PanelLeftClose size={18} /></button>
    {/if}
  </header>

  <div class="flex shrink-0 flex-col gap-0.5 px-2 pb-2">
    <button
      class={["nav-row", { compact: collapsed }]}
      title="New chat"
      type="button"
      onclick={collapsed ? expandAndCreate : startCreate}
    >
      <SquarePen size={16} />
      {#if !collapsed}<span>New chat</span>{/if}
    </button>
    {@render navigation(collapsed)}
  </div>

  {#if !collapsed}
    <ChatSearch {search} {onselect} onactive={(active) => (searching = active)} />
  {/if}

  {#if collapsed}
    <div class="flex min-h-0 flex-1 flex-col items-center gap-1 overflow-y-auto border-t border-[var(--color-border)] px-2 py-2">
      {#each chats as chat (chat.id.toString())}
        <button
          class={["rail-chat grid size-9 shrink-0 place-items-center rounded-[var(--radius-control)] text-[13px] font-semibold", { selected: selectedId === chat.id }]}
          title={titleOf(chat)}
          type="button"
          onclick={() => onselect(chat)}
        >
          {#if busyChats.has(chat.id)}
            <Loader2 size={15} class="animate-spin" />
          {:else}
            {chatInitial(chat)}
          {/if}
        </button>
      {/each}
    </div>
  {:else if !searching}
    <div class="min-h-0 flex-1 overflow-y-auto border-t border-[var(--color-border)] px-2 pb-2">
      {#if creating}
        <form class="mb-1" onsubmit={commitCreate}>
          <input
            bind:this={createInput}
            bind:value={createDraft}
            class="row-input"
            placeholder="Chat name (empty = auto)"
            onkeydown={(e) => e.key === "Escape" && cancelCreate()}
            onblur={() => commitCreate()}
          />
        </form>
      {/if}

      {#if chats.length === 0 && !creating}
        <p class="px-2 py-6 text-center text-sm text-[var(--color-text-muted)]">No chats yet</p>
      {:else}
        {#each groups as group (group.label)}
        <div class="px-2 pb-1 pt-3 text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--color-text-muted)]">{group.label}</div>
        {#each group.chats as chat (chat.id.toString())}
          {#if editingId === chat.id}
            <form class="mb-0.5" onsubmit={(e) => commitEdit(chat, e)}>
              <input
                bind:this={editInput}
                bind:value={editDraft}
                class="row-input"
                onkeydown={(e) => e.key === "Escape" && cancelEdit()}
                onblur={() => commitEdit(chat)}
              />
            </form>
          {:else}
            <div class={["chat-row group", { selected: selectedId === chat.id }]}>
              <button
                class="flex h-9 min-w-0 flex-1 items-center gap-2 pl-2.5 text-left"
                title={formatTime(chat.lastMsgAt)}
                type="button"
                onclick={() => onselect(chat)}
                ondblclick={() => startEdit(chat)}
              >
                {#if busyChats.has(chat.id)}
                  <Loader2 size={14} class="shrink-0 animate-spin text-[var(--color-accent)]" />
                {/if}
                {#if isTelegramChat(chat)}
                  <Send size={13} class="shrink-0 text-[var(--color-text-muted)]" aria-label="Telegram" />
                {/if}
                <span class="truncate text-sm">{titleOf(chat)}</span>
                {#if chat.project}
                  <span class="project-tag" title={["Works in " + chat.project, ...chat.relatedProjects.map((name) => "linked " + name)].join(" · ")}>{chat.project}{#if chat.relatedProjects.length}<Link2 size={10} class="ml-1 inline" />{chat.relatedProjects.length}{/if}</span>
                {/if}
              </button>
              <DropdownMenu.Root>
                <DropdownMenu.Trigger class="row-menu icon-btn" title="Chat actions">
                  <Ellipsis size={16} />
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content class="popover" align="start" sideOffset={4}>
                    <DropdownMenu.Item class="popover-item" onSelect={() => startEdit(chat)}>
                      <Pencil size={14} /> Rename
                    </DropdownMenu.Item>
                    {#if chat.pinnedAt}
                      <DropdownMenu.Item class="popover-item" onSelect={() => onpin(chat, false)}>
                        <PinOff size={14} /> Unpin
                      </DropdownMenu.Item>
                    {:else}
                      <DropdownMenu.Item class="popover-item" onSelect={() => onpin(chat, true)}>
                        <Pin size={14} /> Pin
                      </DropdownMenu.Item>
                    {/if}
                    {#if !isTelegramChat(chat)}
                      <DropdownMenu.Item class="popover-item" onSelect={() => onarchive(chat, true)}>
                        <Archive size={14} /> Archive
                      </DropdownMenu.Item>
                      <DropdownMenu.Item class="popover-item danger" onSelect={() => (deleting = chat)}>
                        <Trash2 size={14} /> Delete
                      </DropdownMenu.Item>
                    {/if}
                  </DropdownMenu.Content>
                </DropdownMenu.Portal>
              </DropdownMenu.Root>
            </div>
          {/if}
        {/each}
        {/each}
      {/if}

      <button class="archive-toggle mt-3 flex w-full items-center gap-1.5 px-2 py-1 text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--color-text-muted)]" type="button" aria-expanded={showArchived} onclick={toggleArchived}>
        <ChevronRight size={12} class="transition-transform {showArchived ? 'rotate-90' : ''}" />
        Archived
      </button>
      {#if showArchived}
        {#if archived.length === 0}
          <p class="px-2 py-2 text-xs text-[var(--color-text-muted)]">Nothing archived</p>
        {/if}
        {#each archived as chat (chat.id.toString())}
          <div class={["chat-row group", { selected: selectedId === chat.id }]}>
            <button class="flex h-9 min-w-0 flex-1 items-center gap-2 pl-2.5 text-left text-[var(--color-text-muted)]" title={formatTime(chat.lastMsgAt)} type="button" onclick={() => onselect(chat)}>
              <span class="truncate text-sm">{titleOf(chat)}</span>
            </button>
            <button class="row-menu icon-btn" title="Restore from the archive" type="button" onclick={() => onarchive(chat, false)}>
              <ArchiveRestore size={15} />
            </button>
            <button class="row-menu icon-btn" title="Delete" type="button" onclick={() => (deleting = chat)}>
              <Trash2 size={15} />
            </button>
          </div>
        {/each}
      {/if}
    </div>
  {/if}

  <div class="shrink-0 border-t border-[var(--color-border)]">
    <div class={{ hidden: collapsed }}>
      <Usage />
    </div>
    {@render account(collapsed)}
  </div>
</aside>

<ConfirmDialog
  bind:open={() => deleting !== null, (next) => { if (!next) deleting = null; }}
  title="Delete chat"
  description={deleting ? `"${titleOf(deleting)}" and its messages will be gone for good.` : ""}
  confirmLabel="Delete"
  onconfirm={() => {
    if (deleting) ondelete(deleting);
    deleting = null;
  }}
/>

<style>
  .sidebar {
    transition: width 160ms ease;
  }
  .sidebar.drawer {
    position: fixed;
    inset: 0 auto 0 0;
    z-index: 40;
    width: min(19rem, 86vw);
    transform: translateX(-100%);
    transition: transform 200ms ease;
    box-shadow: var(--shadow-popover);
  }
  .sidebar.drawer.open {
    transform: translateX(0);
  }

  .sidebar :global(.nav-row) {
    display: flex;
    align-items: center;
    gap: 0.625rem;
    width: 100%;
    height: 2.25rem;
    padding: 0 0.625rem;
    border-radius: var(--radius-control);
    font-size: 0.875rem;
    color: var(--color-text);
    transition: background-color 120ms;
  }
  .sidebar :global(.nav-row.compact) {
    justify-content: center;
    padding: 0;
  }
  .sidebar :global(.nav-row:hover) {
    background: var(--color-surface-2);
  }
  .sidebar :global(.nav-row.current) {
    background: var(--color-surface-2);
    font-weight: 500;
  }
  .sidebar :global(.nav-row svg) {
    flex-shrink: 0;
    color: var(--color-text-muted);
  }

  .project-tag {
    flex-shrink: 0;
    max-width: 6.5rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    padding: 0 0.375rem;
    border-radius: 0.375rem;
    background: var(--color-accent-soft);
    color: var(--color-text-muted);
    font-size: 0.6875rem;
    line-height: 1.125rem;
  }
  .chat-row {
    display: flex;
    align-items: center;
    margin-bottom: 1px;
    padding-right: 0.25rem;
    border-radius: var(--radius-control);
    color: var(--color-text);
    transition: background-color 120ms;
  }
  .chat-row:hover,
  .chat-row:focus-within {
    background: var(--color-surface-2);
  }
  .chat-row.selected {
    background: var(--color-accent-soft);
  }
  .chat-row :global(.row-menu) {
    width: 1.75rem;
    height: 1.75rem;
    opacity: 0;
  }
  .chat-row:hover :global(.row-menu),
  .chat-row:focus-within :global(.row-menu),
  .chat-row :global(.row-menu[data-state="open"]) {
    opacity: 1;
  }
  @media (hover: none) {
    .chat-row :global(.row-menu) {
      opacity: 1;
    }
  }

  .row-input {
    width: 100%;
    height: 2.25rem;
    padding: 0 0.625rem;
    border: 1px solid var(--color-accent);
    border-radius: var(--radius-control);
    background: var(--color-surface);
    color: var(--color-text);
    font-size: 0.875rem;
    outline: none;
  }
  .row-input::placeholder {
    color: var(--color-text-muted);
  }

  .rail-chat {
    color: var(--color-text-muted);
    transition: background-color 120ms, color 120ms;
  }
  .rail-chat:hover {
    background: var(--color-surface-2);
    color: var(--color-text);
  }
  .rail-chat.selected {
    background: var(--color-accent-soft);
    color: var(--color-accent);
  }
</style>
