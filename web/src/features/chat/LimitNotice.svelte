<script lang="ts">
  import { onDestroy } from "svelte";
  import { ChevronDown, ChevronUp, Hourglass, Loader2, RotateCcw } from "lucide-svelte";

  import { chatClient } from "../../shared/lib/clients";
  import { codexLimit, takeUsage } from "./codexLimit.svelte";
  import { creditsLabel, limitClock, limitLeft } from "./limitTime";

  // Only an admin may spend the account's credits.
  let { canReset = false }: { canReset?: boolean } = $props();

  const TICK_MS = 15_000;
  const OUTCOME_TEXT: Record<string, string> = {
    nothingToReset: "Codex found no spent limit to reset.",
    noCredit: "No reset credits are left."
  };

  let now = $state(new Date());
  let folded = $state(false);
  const timer = setInterval(() => (now = new Date()), TICK_MS);
  onDestroy(() => clearInterval(timer));

  const until = $derived(codexLimit.until && codexLimit.until > now ? codexLimit.until : null);

  let resetting = $state(false);
  let resetNote = $state("");

  async function resetNow() {
    resetting = true;
    resetNote = "";
    try {
      const answer = await chatClient.useLimitResetCredit({});
      if (answer.usage) takeUsage(answer.usage);
      resetNote = OUTCOME_TEXT[answer.outcome] ?? "";
    } catch (exc) {
      resetNote = exc instanceof Error ? exc.message : "Could not reset the limit.";
    } finally {
      resetting = false;
    }
  }
</script>

{#if until}
  {#if folded}
    <button class="limit-strip" type="button" title="Show details" onclick={() => (folded = false)}>
      <Hourglass size={13} />
      <span>Codex limit reached · back at {limitClock(until, now)} · in {limitLeft(until, now)}</span>
      <ChevronDown size={13} />
    </button>
  {:else}
    <div class="limit-veil" role="status">
      <div class="limit-card">
        <button class="icon-btn fold" type="button" title="Fold" onclick={() => (folded = true)}><ChevronUp size={15} /></button>
        <div class="hourglass"><Hourglass size={22} /></div>
        <h2>Codex limit reached</h2>
        <p class="when">Back at <b>{limitClock(until, now)}</b> · in {limitLeft(until, now)}</p>
        <p class="hint">Messages you send now wait in the queue and go out on their own when it resets.</p>
        {#if canReset && codexLimit.resetCredits > 0}
          <button class="reset" type="button" disabled={resetting} onclick={resetNow}>
            {#if resetting}<Loader2 size={14} class="animate-spin" />{:else}<RotateCcw size={14} />{/if}
            Reset now · {creditsLabel(codexLimit.resetCredits)}
          </button>
        {/if}
        {#if resetNote}<p class="hint">{resetNote}</p>{/if}
      </div>
    </div>
  {/if}
{/if}

<style>
  .limit-veil {
    position: absolute;
    inset: 0;
    z-index: 5;
    display: grid;
    place-items: center;
    padding: 1rem;
    background: color-mix(in srgb, var(--color-bg) 55%, transparent);
    backdrop-filter: blur(6px);
    animation: appear 0.25s ease-out;
  }
  .limit-card {
    position: relative;
    width: min(24rem, 100%);
    padding: 1.5rem 1.5rem 1.25rem;
    border-radius: 1rem;
    border: 1px solid color-mix(in srgb, var(--color-danger) 35%, var(--color-border));
    background: var(--color-surface);
    box-shadow: 0 18px 50px -20px color-mix(in srgb, var(--color-danger) 45%, transparent);
    text-align: center;
  }
  .fold {
    position: absolute;
    top: 0.5rem;
    right: 0.5rem;
  }
  .hourglass {
    display: inline-grid;
    place-items: center;
    width: 3rem;
    height: 3rem;
    margin-bottom: 0.75rem;
    border-radius: 999px;
    color: var(--color-danger);
    background: color-mix(in srgb, var(--color-danger) 12%, transparent);
    animation: turn 3s ease-in-out infinite;
  }
  .reset {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    margin-top: 0.9rem;
    padding: 0.45rem 0.9rem;
    border-radius: 999px;
    border: 1px solid color-mix(in srgb, var(--color-accent) 45%, transparent);
    color: var(--color-accent);
    font-size: 0.85rem;
    font-weight: 500;
    transition: background 0.15s;
  }
  .reset:hover:not(:disabled) {
    background: color-mix(in srgb, var(--color-accent) 12%, transparent);
  }
  .reset:disabled {
    opacity: 0.6;
  }
  h2 {
    font-size: 1.05rem;
    font-weight: 600;
  }
  .when {
    margin-top: 0.375rem;
    font-size: 0.9375rem;
  }
  .hint {
    margin-top: 0.75rem;
    font-size: 0.8125rem;
    color: var(--color-text-muted);
  }
  .limit-strip {
    position: absolute;
    top: 0.5rem;
    left: 50%;
    z-index: 5;
    display: inline-flex;
    align-items: center;
    gap: 0.375rem;
    max-width: calc(100% - 1rem);
    padding: 0.3rem 0.75rem;
    border-radius: 999px;
    transform: translateX(-50%);
    border: 1px solid color-mix(in srgb, var(--color-danger) 35%, var(--color-border));
    background: var(--color-surface);
    color: var(--color-danger);
    font-size: 0.75rem;
    white-space: nowrap;
  }
  .limit-strip span {
    overflow: hidden;
    text-overflow: ellipsis;
  }
  @keyframes appear {
    from {
      opacity: 0;
    }
  }
  @keyframes turn {
    0%,
    40% {
      transform: rotate(0deg);
    }
    60%,
    100% {
      transform: rotate(180deg);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .limit-veil,
    .hourglass {
      animation: none;
    }
  }
</style>
