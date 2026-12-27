<script lang="ts">
  import { Popover } from "bits-ui";
  import { AudioLines, Check, Play } from "lucide-svelte";

  import type { CallVoices } from "../../gen/codex/v1/call_pb";
  import { callClient } from "../../shared/lib/clients";

  let open = $state(false);
  let choice = $state<CallVoices | null>(null);
  let error = $state("");
  const sample = new Audio();

  // The list comes from the ChatGPT account, so it is fetched when first opened.
  async function load() {
    if (choice) return;
    error = "";
    try {
      choice = await callClient.listCallVoices({});
    } catch (exc) {
      error = exc instanceof Error ? exc.message : "Voices are unavailable";
    }
  }

  async function pick(voice: string) {
    if (!choice || choice.selected === voice) return;
    const previous = choice.selected;
    choice.selected = voice;
    try {
      await callClient.setCallVoice({ voice });
    } catch (exc) {
      choice.selected = previous;
      error = exc instanceof Error ? exc.message : "The voice was not saved";
    }
  }

  function listen(url: string) {
    sample.src = url;
    void sample.play();
  }
</script>

<Popover.Root bind:open onOpenChange={(next) => next && void load()}>
  <Popover.Trigger class="icon-btn" title="Call voice"><AudioLines size={16} /></Popover.Trigger>
  <Popover.Portal>
    <Popover.Content class="popover voices" align="end" sideOffset={4}>
      <p class="px-2 py-1.5 text-xs text-[var(--color-text-muted)]">Codex's voice in your calls</p>
      {#if error}
        <p class="px-2 py-1.5 text-sm text-[var(--color-danger)]">{error}</p>
      {/if}
      {#if choice}
        <ul>
          {#each choice.voices as option (option.voice)}
            <li class="flex items-center gap-1">
              <button class="popover-item min-w-0 flex-1" type="button" aria-pressed={choice.selected === option.voice} onclick={() => void pick(option.voice)}>
                <Check size={14} class={choice.selected === option.voice ? "shrink-0" : "invisible shrink-0"} />
                <span class="truncate">
                  {option.name}
                  {#if option.description || option.accent}
                    <span class="text-xs text-[var(--color-text-muted)]">· {[option.description, option.accent].filter(Boolean).join(" · ")}</span>
                  {/if}
                </span>
              </button>
              {#if option.previewUrl}
                <button class="icon-btn size-7 shrink-0" type="button" title="Listen to {option.name}" onclick={() => option.previewUrl && listen(option.previewUrl)}><Play size={13} /></button>
              {/if}
            </li>
          {/each}
        </ul>
      {:else if !error}
        <p class="px-2 py-1.5 text-sm text-[var(--color-text-muted)]">Loading…</p>
      {/if}
    </Popover.Content>
  </Popover.Portal>
</Popover.Root>

<style>
  :global(.popover.voices) {
    width: min(22rem, calc(100vw - 16px));
    max-height: min(26rem, 70dvh);
    overflow-y: auto;
  }
</style>
