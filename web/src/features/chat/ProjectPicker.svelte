<script lang="ts">
  import { Popover } from "bits-ui";
  import { Check, FolderGit2, Plus } from "lucide-svelte";

  import type { Chat } from "../../gen/codex/v1/chat_pb";
  import { chatClient } from "../../shared/lib/clients";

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
    (projects ?? []).filter((name) => name.toLowerCase().includes(query.trim().toLowerCase()))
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

  const label = $derived(
    [chat.project ?? HOME, ...chat.relatedProjects].join(" + ")
  );

  function pick(project: string | null) {
    if ((chat.project ?? null) === project) return;
    onpick(chat, project, chat.relatedProjects.filter((name) => name !== project));
  }

  function toggle(name: string) {
    const related = chat.relatedProjects.includes(name)
      ? chat.relatedProjects.filter((other) => other !== name)
      : [...chat.relatedProjects, name];
    onpick(chat, chat.project ?? null, related);
  }
</script>

<Popover.Root bind:open onOpenChange={(next) => next && void load()}>
  <Popover.Trigger class="project-trigger" title="The project Codex works in">
    <FolderGit2 size={15} class="shrink-0" />
    <span class="truncate">{label}</span>
  </Popover.Trigger>
  <Popover.Portal>
    <Popover.Content class="popover projects" align="end" sideOffset={4}>
      <p class="px-2 py-1 text-xs text-[var(--color-text-muted)]">Codex works in the checked project and also knows the ones marked +</p>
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
            <button class="popover-item min-w-0 flex-1" type="button" onclick={() => pick(name)}>
              <Check size={14} class={chat.project === name ? "shrink-0" : "invisible shrink-0"} />
              <span class="truncate">{name}</span>
            </button>
            {#if chat.project !== name}
              <button
                class={["icon-btn size-7 shrink-0", { "also-on": chat.relatedProjects.includes(name) }]}
                type="button"
                title={chat.relatedProjects.includes(name) ? `Codex also knows ${name}` : `Let Codex also know ${name}`}
                aria-pressed={chat.relatedProjects.includes(name)}
                onclick={() => toggle(name)}
              ><Plus size={13} /></button>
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
    max-width: 11rem;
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
    width: min(18rem, calc(100vw - 16px));
    max-height: min(24rem, 70dvh);
    overflow-y: auto;
  }
  .also-on {
    color: var(--color-accent);
    background: var(--color-accent-soft);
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
</style>
