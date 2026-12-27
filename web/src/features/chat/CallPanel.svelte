<script lang="ts">
  import { Mic, MicOff, PhoneOff, X } from "lucide-svelte";

  import type { VoiceCall } from "./voiceCall.svelte";

  let { call, onclose }: { call: VoiceCall; onclose: () => void } = $props();

  const STATUS_LABEL = { connecting: "Connecting…", live: "On call", ended: "Call ended" } as const;
</script>

<section class="call glass-bubble" aria-live="polite">
  <header class="flex items-center gap-2 text-xs font-medium uppercase tracking-[0.06em] text-[var(--color-text-muted)]">
    <span class={["size-2 rounded-full", call.status === "live" ? "bg-[var(--color-accent)] animate-pulse" : "bg-[var(--color-text-muted)]"]}></span>
    {STATUS_LABEL[call.status]}
    {#if call.agentWorking}
      <span class="normal-case tracking-normal text-[var(--color-accent)]">· Codex is working on it…</span>
    {/if}
  </header>

  {#if call.error}
    <p class="text-sm text-[var(--color-danger)]">{call.error}</p>
  {/if}
  {#if call.lines.length > 0}
    <ul class="flex flex-col gap-1 text-sm">
      {#each call.lines as line, index (index)}
        <li class={[line.done ? "" : "opacity-70"]}>
          <span class="font-medium text-[var(--color-text-muted)]">{line.speaker === "you" ? "You" : "Codex"}:</span>
          {line.text}
        </li>
      {/each}
    </ul>
  {:else if call.status === "live"}
    <p class="text-sm text-[var(--color-text-muted)]">Speak — Codex is listening.</p>
  {/if}

  <div class="flex items-center justify-end gap-2">
    {#if call.status === "ended"}
      <button class="control" type="button" onclick={onclose}><X size={16} /> Close</button>
    {:else}
      <button class="control" type="button" aria-pressed={call.muted} onclick={() => call.toggleMute()}>
        {#if call.muted}<MicOff size={16} /> Unmute{:else}<Mic size={16} /> Mute{/if}
      </button>
      <button class="control hang-up" type="button" onclick={() => call.hangUp()}><PhoneOff size={16} /> Hang up</button>
    {/if}
  </div>
</section>

<style>
  .call {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin: 0 auto 8px;
    width: min(100% - 24px, 760px);
    padding: 12px 16px;
    border-radius: 1rem;
    border: 1px solid color-mix(in srgb, var(--color-accent) 35%, var(--color-border));
  }
  .control {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    height: 32px;
    padding: 0 12px;
    border-radius: var(--radius-control);
    border: 1px solid var(--color-border);
    font-size: 0.875rem;
  }
  .control:hover {
    background: var(--color-surface-2);
  }
  .hang-up {
    border-color: transparent;
    background: var(--color-danger);
    color: white;
  }
  .hang-up:hover {
    background: color-mix(in srgb, var(--color-danger) 85%, black);
  }
</style>
