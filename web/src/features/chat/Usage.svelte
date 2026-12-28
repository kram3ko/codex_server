<script lang="ts">
  import { RefreshCw } from "lucide-svelte";
  import { onDestroy, onMount } from "svelte";

  import type { CodexUsage, UsageWindow } from "../../gen/codex/v1/chat_pb";
  import { chatClient } from "../../shared/lib/clients";
  import ModelPicker from "./ModelPicker.svelte";
  import { codexLimit } from "./codexLimit.svelte";
  import { limitClock } from "./limitTime";

  let usage = $state<CodexUsage | null>(null);
  let loading = $state(false);
  let pulseKey = $state(0);
  let loadedAt = $state<Date | null>(null);
  let abort: AbortController | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let destroyed = false;

  // Server-pushed event-driven stream: bootstrap frame з cache (instant),
  // далі pub/sub push на кожен `thread/tokenUsage/updated` від sidecar.
  // Auto-reconnect з exponential backoff (1s → 30s cap) — стрім може
  // обірватися (JWT expired, HMR cycle, server restart); без reconnect-у
  // UI завмер би до full page reload.
  async function consumeStream(attempt = 0) {
    if (destroyed) return;
    abort?.abort();
    abort = new AbortController();
    loading = true;
    try {
      for await (const snapshot of chatClient.streamCodexUsage(
        {},
        { signal: abort.signal }
      )) {
        take(snapshot);
        loadedAt = new Date();
        pulseKey += 1;
        loading = false;
        attempt = 0; // первий валідний frame → reset backoff
      }
    } catch (exc) {
      if ((exc as { name?: string })?.name === "AbortError") return;
    }
    loading = false;
    if (destroyed) return;
    // Backoff з ±20% jitter — без нього N вкладок після server-restart
    // reconnect-нуться одночасно і дадуть spike навантаження.
    const base = Math.min(30_000, 1_000 * 2 ** attempt);
    const delay = base * (0.8 + Math.random() * 0.4);
    reconnectTimer = setTimeout(() => consumeStream(attempt + 1), delay);
  }

  let limitEnds: ReturnType<typeof setTimeout> | null = null;

  // The limit lifts on its own time even if no new snapshot comes.
  function take(snapshot: CodexUsage) {
    usage = snapshot;
    const until = snapshot.limitedUntil ? new Date(Number(snapshot.limitedUntil.seconds) * 1000) : null;
    if (limitEnds) clearTimeout(limitEnds);
    limitEnds = null;
    codexLimit.until = until && until.getTime() > Date.now() ? until : null;
    if (codexLimit.until) {
      limitEnds = setTimeout(() => (codexLimit.until = null), codexLimit.until.getTime() - Date.now());
    }
  }

  onMount(() => void consumeStream());
  onDestroy(() => {
    destroyed = true;
    if (reconnectTimer) clearTimeout(reconnectTimer);
    if (limitEnds) clearTimeout(limitEnds);
    abort?.abort();
  });

  // Server-side force-refresh: fetch у sidecar + publish у pub/sub. Stream
  // нашого вікна теж отримає snapshot через канал, але unary response повертає
  // його одразу — швидший visual feedback ніж round-trip через pub/sub.
  async function refresh() {
    loading = true;
    try {
      const snapshot = await chatClient.refreshCodexUsage({});
      take(snapshot);
      loadedAt = new Date();
      pulseKey += 1;
    } finally {
      loading = false;
    }
  }

  function formatReset(w: UsageWindow): string {
    if (!w.resetsAt) return "—";
    return formatLocal(new Date(Number(w.resetsAt.seconds) * 1000), true);
  }

  const USAGE_WARN_PERCENT = 60;
  const USAGE_CRITICAL_PERCENT = 85;
  const USAGE_WARN_COLOR = "#d99a1c";

  function barColor(percent: number): string {
    if (percent < USAGE_WARN_PERCENT) return "var(--color-accent)";
    if (percent < USAGE_CRITICAL_PERCENT) return USAGE_WARN_COLOR;
    return "var(--color-danger)";
  }

  function labelFor(minutes: number): string {
    if (minutes <= 60 * 6) return "5h";
    if (minutes <= 60 * 24 * 8) return "weekly";
    if (minutes >= 60) {
      const h = Math.round(minutes / 60);
      return h % 24 === 0 ? `${h / 24}d` : `${h}h`;
    }
    return `${minutes}m`;
  }

  const windows = $derived(
    usage ? [usage.primary, usage.secondary].filter((w): w is UsageWindow => !!w) : []
  );

  const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  function formatLocal(d: Date, withWeekday = false): string {
    const pad = (n: number) => String(n).padStart(2, "0");
    const base = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    return withWeekday ? `${WEEKDAYS[d.getDay()]} ${base}` : base;
  }
</script>

<div class="usage-panel relative overflow-hidden px-3.5 py-2">
  <div class="mb-2 border-b border-[var(--color-border)] pb-2">
    <ModelPicker />
  </div>
  <div class="mb-2.5 flex items-center justify-between">
    <div class="flex items-center gap-1.5">
            <span class="text-[11px] font-semibold uppercase tracking-[0.08em] text-[var(--usage-text)]">
        {usage?.planType || "Codex"}
      </span>
    </div>
    <button
      class="usage-button grid size-7 place-items-center rounded-md transition active:scale-90"
      title="Refresh usage"
      type="button"
      onclick={refresh}
    >
      <RefreshCw size={13} class={loading ? "animate-spin" : ""} />
    </button>
  </div>

  {#if codexLimit.until}
    <p class="limit-line">Limit reached · back at {limitClock(codexLimit.until, new Date())}</p>
  {/if}
  {#if windows.length}
    {#key pulseKey}
      <div class="space-y-2">
        {#each windows as w (w.windowMinutes)}
          <div class="space-y-1">
            <div class="flex items-baseline justify-between text-[11.5px]">
              <span class="font-medium text-[var(--usage-text)]">{labelFor(w.windowMinutes)}</span>
              <span class="flex items-baseline gap-1.5 tabular-nums">
                <span class="font-semibold text-[var(--usage-text)]">{w.usedPercent.toFixed(0)}%</span>
                <span class="text-[10.5px] text-[var(--usage-muted)]">· reset {formatReset(w)}</span>
              </span>
            </div>
            <div class="usage-track relative h-1.5 overflow-hidden rounded-full">
              <div
                class="h-full rounded-full bar-fill"
                style="width: {Math.min(100, w.usedPercent)}%; background: {barColor(w.usedPercent)};"
              ></div>
            </div>
          </div>
        {/each}
      </div>
    {/key}
  {:else if loading}
    <div class="space-y-2">
      <div class="usage-track h-1.5 animate-pulse rounded-full"></div>
      <div class="usage-track h-1.5 animate-pulse rounded-full"></div>
    </div>
  {:else}
    <div class="text-[11px] text-[var(--usage-muted)]">No data</div>
  {/if}

  {#if loadedAt}
    <div class="mt-2.5 text-[10px] text-[var(--usage-muted)]">
      updated {formatLocal(loadedAt)}
    </div>
  {/if}
</div>

<style>
  .limit-line {
    margin-bottom: 0.5rem;
    padding: 0.25rem 0.5rem;
    border-radius: 0.375rem;
    background: color-mix(in srgb, var(--color-danger) 12%, transparent);
    color: var(--color-danger);
    font-size: 11.5px;
    font-weight: 500;
  }
  .usage-panel {
    --usage-text: var(--color-text);
    --usage-muted: var(--color-text-muted);
    color: var(--usage-text);
  }

  .usage-button {
    color: var(--usage-muted);
  }
  .usage-button:hover {
    color: var(--color-text);
    background: var(--color-surface-2);
  }

  .usage-track {
    background: var(--color-border);
  }

  .bar-fill {
    transition: width 0.6s cubic-bezier(0.22, 1, 0.36, 1), background 0.4s ease;
  }
</style>
