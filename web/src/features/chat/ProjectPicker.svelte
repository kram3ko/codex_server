<script lang="ts">
  import { Popover } from "bits-ui";
  import { Check, CornerDownRight, FolderGit2, Link2, Minus, Plus, X } from "lucide-svelte";

  import type { Chat } from "../../gen/codex/v1/chat_pb";
  import { chatClient } from "../../shared/lib/clients";
  import { rankProjects } from "./projectSearch";

  const HOME = "Codex Server";

  let {
    chat,
    onpick
  }: { chat: Chat; onpick: (chat: Chat, project: string | null, related: string[]) => void } = $props();

  let open = $state(false);
  let projects = $state<string[] | null>(null);
  let query = $state("");
  let error = $state("");

  const shown = $derived(
    rankProjects(projects ?? [], query, [...(chat.project ? [chat.project] : []), ...chat.relatedProjects])
  );

  // The folders are read through Codex, so they are fetched when first opened.
  async function load() {
    query = "";
    if (projects) return;
    error = "";
    try {
      projects = [...(await chatClient.listProjects({})).projects];
    } catch (exc) {
      error = exc instanceof Error ? exc.message : "Projects are unavailable";
    }
  }

  function pick(project: string | null) {
    if ((chat.project ?? null) === project) return;
    onpick(chat, project, chat.relatedProjects.filter((name) => name !== project));
  }

  function link(name: string) {
    onpick(chat, chat.project ?? null, [...chat.relatedProjects, name]);
  }

  function unlink(name: string) {
    onpick(chat, chat.project ?? null, chat.relatedProjects.filter((other) => other !== name));
  }
</script>

<Popover.Root bind:open onOpenChange={(next) => next && void load()}>
  <Popover.Trigger class="project-trigger" title="Where Codex works in this chat">
    <FolderGit2 size={15} class="shrink-0" />
    <span class="truncate">{chat.project ?? HOME}</span>
    {#if chat.relatedProjects.length}
      <span class="linked-count" title={chat.relatedProjects.join(", ")}><Link2 size={11} />{chat.relatedProjects.length}</span>
    {/if}
  </Popover.Trigger>
  <Popover.Portal>
    <Popover.Content class="popover projects" align="end" sideOffset={4}>
      <div class="place">
        <div class="flex min-w-0 items-center gap-1.5 text-sm font-medium">
          <FolderGit2 size={14} class="shrink-0 text-[var(--color-accent)]" />
          <span class="truncate">{chat.project ?? HOME}</span>
          <span class="ml-auto shrink-0 text-xs font-normal text-[var(--color-text-muted)]">works here</span>
        </div>
        {#each chat.relatedProjects as name (name)}
          <div class="flex min-w-0 items-center gap-1.5 pl-2 text-sm">
            <CornerDownRight size={13} class="shrink-0 text-[var(--color-text-muted)]" />
            <Link2 size={12} class="shrink-0 text-[var(--color-accent)]" />
            <span class="truncate">{name}</span>
            <button class="icon-btn ml-auto size-6 shrink-0" type="button" title="Unlink {name}" onclick={() => unlink(name)}><X size={12} /></button>
          </div>
        {:else}
          <p class="pl-2 text-xs text-[var(--color-text-muted)]">Link other projects with + so Codex knows them too.</p>
        {/each}
      </div>
      <input class="project-search" placeholder="Find a project" bind:value={query} />
      {#if error}
        <p class="px-2 py-1.5 text-sm text-[var(--color-danger)]">{error}</p>
      {/if}
      <ul>
        <li>
          <button class="popover-item w-full" type="button" onclick={() => pick(null)}>
            <Check size={14} class={chat.project ? "invisible shrink-0" : "shrink-0"} />
            <span class="truncate">{HOME}</span>
          </button>
        </li>
        {#each shown as name (name)}
          <li class="flex items-center gap-1">
            <button class="popover-item min-w-0 flex-1" type="button" title="Work in {name}" onclick={() => pick(name)}>
              <Check size={14} class={chat.project === name ? "shrink-0" : "invisible shrink-0"} />
              <span class="truncate">{name}</span>
            </button>
            {#if chat.project !== name}
              {#if chat.relatedProjects.includes(name)}
                <button class="link-pill linked" type="button" title="Unlink {name}" onclick={() => unlink(name)}>
                  <Link2 size={12} class="when-idle" /><Minus size={12} class="when-hover" />
                  <span class="when-idle">linked</span><span class="when-hover">unlink</span>
                </button>
              {:else}
                <button class="link-pill" type="button" title="Link {name} so Codex knows it too" onclick={() => link(name)}>
                  <Plus size={12} /><span>link</span>
                </button>
              {/if}
            {/if}
          </li>
        {/each}
      </ul>
      {#if !projects && !error}
        <p class="px-2 py-1.5 text-sm text-[var(--color-text-muted)]">Loading…</p>
      {/if}
    </Popover.Content>
  </Popover.Portal>
</Popover.Root>

<style>
  :global(.project-trigger) {
    display: inline-flex;
    align-items: center;
    gap: 0.375rem;
    max-width: 13rem;
    height: 2rem;
    padding: 0 0.5rem;
    border-radius: 0.5rem;
    font-size: 0.8125rem;
    color: var(--color-text-muted);
  }
  :global(.project-trigger:hover) {
    color: var(--color-text);
    background: var(--color-surface);
  }
  :global(.popover.projects) {
    width: min(20rem, calc(100vw - 16px));
    max-height: min(28rem, 75dvh);
    overflow-y: auto;
  }
  .linked-count {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    gap: 0.125rem;
    padding: 0 0.3rem;
    border-radius: 999px;
    background: var(--color-accent-soft);
    color: var(--color-accent);
    font-size: 0.6875rem;
    line-height: 1.125rem;
  }
  .place {
    display: grid;
    gap: 0.25rem;
    margin-bottom: 0.375rem;
    padding: 0.5rem;
    border-radius: 0.5rem;
    border: 1px solid var(--color-border);
  }
  .project-search {
    width: 100%;
    margin-bottom: 0.25rem;
    padding: 0.375rem 0.5rem;
    border-radius: 0.375rem;
    border: 1px solid var(--color-border);
    background: transparent;
    font-size: 0.875rem;
  }
  .link-pill {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    gap: 0.25rem;
    height: 1.5rem;
    padding: 0 0.5rem;
    border-radius: 999px;
    border: 1px solid var(--color-border);
    color: var(--color-text-muted);
    font-size: 0.75rem;
  }
  .link-pill:hover {
    color: var(--color-text);
  }
  .link-pill.linked {
    border-color: transparent;
    background: var(--color-accent-soft);
    color: var(--color-accent);
  }
  .link-pill.linked:hover {
    background: transparent;
    border-color: var(--color-danger);
    color: var(--color-danger);
  }
  .link-pill :global(.when-hover),
  .link-pill .when-hover {
    display: none;
  }
  .link-pill.linked:hover :global(.when-idle),
  .link-pill.linked:hover .when-idle {
    display: none;
  }
  .link-pill.linked:hover :global(.when-hover),
  .link-pill.linked:hover .when-hover {
    display: inline;
  }
</style>
