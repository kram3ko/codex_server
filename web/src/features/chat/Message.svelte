<script lang="ts">
  import { Check, Copy, GitBranch, Undo2 } from "lucide-svelte";

  import Activity from "./Activity.svelte";
  import ReviewReportView from "./ReviewReport.svelte";
  import { parseReview } from "./reviewReport";
  import { codeCopy } from "./codeCopy";
  import HistoricalAudio from "./HistoricalAudio.svelte";
  import HistoricalFile from "./HistoricalFile.svelte";
  import HistoricalImage from "./HistoricalImage.svelte";
  import Notices from "./Notices.svelte";
  import { noticesFrom } from "./notices";
  import type { ToolEvent } from "./toolEvent";
  import { renderMarkdown } from "./markdown";
  import type { Message as ChatMessage } from "../../gen/codex/v1/message_pb";
  import { formatTime } from "../../shared/lib/time";

  let {
    message,
    streaming = false,
    startedAt,
    lastActivityAt,
    idleTimeoutMs,
    currentToolName,
    onbranch,
    onrevert,
    answersReview = false
  }: {
    message: ChatMessage;
    streaming?: boolean;
    startedAt?: number;
    lastActivityAt?: number;
    idleTimeoutMs?: number;
    currentToolName?: string;
    /** Start a new chat holding the messages up to this one. */
    onbranch?: () => void;
    /** Take the chat back to before this message and put it into the composer. */
    onrevert?: () => void;
    /** The reply to a review request: its findings are shown as cards. */
    answersReview?: boolean;
  } = $props();

  const report = $derived(answersReview && !streaming ? parseReview(message.text) : null);

  const isUser = $derived(message.role === 1);
  const empty = $derived(streaming && !message.text);

  // protobuf-es v2 — google.protobuf.Struct рендериться як plain JsonObject, не клас.
  const metaJson = $derived(message.meta as Record<string, unknown> | undefined);
  const isSteered = $derived(metaJson?.steered === true);
  const isPartial = $derived(metaJson?.partial === true);
  const isInterruptedEmpty = $derived(isPartial && !message.text);
  const quotedText = $derived(
    typeof metaJson?.quoted_text === "string" ? metaJson.quoted_text : null
  );
  const uploadIds = $derived.by((): number[] => idsFromMeta(metaJson?.upload_ids));
  const audioUploadIds = $derived.by((): number[] =>
    idsFromMeta(metaJson?.audio_upload_ids)
  );
  const fileUploadIds = $derived.by((): number[] =>
    idsFromMeta(metaJson?.file_upload_ids)
  );
  const historicalCalls = $derived.by((): ToolEvent[] => {
    const raw = metaJson?.calls;
    if (!Array.isArray(raw)) return [];
    return raw.map((entry, idx) => {
      const obj = (entry ?? {}) as Record<string, unknown>;
      return {
        id: `hist-${message.id}-${idx}`,
        name: typeof obj.name === "string" ? obj.name : "tool",
        args: obj.args,
        status: "done"
      };
    });
  });

  const notices = $derived(noticesFrom(metaJson?.notices));

  function idsFromMeta(value: unknown): number[] {
    if (!Array.isArray(value)) return [];
    return value.map((v) => Number(v)).filter((n) => Number.isFinite(n));
  }

  let now = $state(Date.now());
  $effect(() => {
    if (!streaming) return;
    now = Date.now();
    const id = setInterval(() => { now = Date.now(); }, 250);
    return () => clearInterval(id);
  });

  const elapsed = $derived(
    streaming && startedAt ? Math.max(0, Math.floor((now - startedAt) / 1000)) : 0
  );
  const idleS = $derived(
    streaming && lastActivityAt ? Math.max(0, Math.floor((now - lastActivityAt) / 1000)) : 0
  );
  const idleMaxS = $derived(idleTimeoutMs ? Math.floor(idleTimeoutMs / 1000) : 0);
  const idleWarn = $derived(idleMaxS > 0 && idleS >= idleMaxS - 60);

  function fmtMSS(s: number) {
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${m}:${r.toString().padStart(2, "0")}`;
  }

  function fmtElapsed(s: number) {
    return s < 60 ? `${s}s` : fmtMSS(s);
  }

  let copied = $state(false);
  let copyTimer: ReturnType<typeof setTimeout> | null = null;
  async function copyText() {
    if (!message.text) return;
    await navigator.clipboard.writeText(message.text);
    copied = true;
    if (copyTimer) clearTimeout(copyTimer);
    copyTimer = setTimeout(() => (copied = false), 1500);
  }
</script>

{#snippet actions()}
  <span>{message.createdAt ? formatTime(message.createdAt) : ""}</span>
  <button type="button" class="icon-btn size-7" title={copied ? "Copied" : "Copy message"} onclick={copyText}>
    {#if copied}
      <Check size={14} class="text-[var(--color-accent)]" />
    {:else}
      <Copy size={14} />
    {/if}
  </button>
  {#if onrevert}
    <button type="button" class="icon-btn size-7" title="Edit and resend from here" onclick={onrevert}>
      <Undo2 size={14} />
    </button>
  {/if}
  {#if onbranch}
    <button type="button" class="icon-btn size-7" title="Branch into a new chat from here" onclick={onbranch}>
      <GitBranch size={14} />
    </button>
  {/if}
{/snippet}

{#if !isUser && historicalCalls.length}
  <Activity tools={historicalCalls} />
{/if}
{#if !isUser}
  <Notices {notices} />
{/if}

<div class="message flex min-w-0 flex-col {isUser ? 'max-w-bubble items-end' : 'w-full'}">
  <div class="min-w-0 max-w-full rounded-2xl {isUser ? 'glass-user px-4 py-2.5' : 'glass-bubble w-fit px-5 py-4'}">
  {#if !isUser && !streaming && message.text}
    <div class="-mr-2 -mt-1.5 mb-1 flex items-center justify-between gap-3 text-xs text-[var(--color-text-muted)]">
      {@render actions()}
    </div>
  {/if}
  {#if isSteered}
    <div class="mb-1 text-xs text-[var(--color-text-muted)]" title="Sent into the running response">Added to the running reply</div>
  {/if}

  {#if empty}
    <div class="flex items-center gap-1.5 py-2" aria-label="Codex is thinking">
      <span class="size-1.5 rounded-full bg-[var(--color-text-muted)] animate-thinking" style="animation-delay:0ms"></span>
      <span class="size-1.5 rounded-full bg-[var(--color-text-muted)] animate-thinking" style="animation-delay:160ms"></span>
      <span class="size-1.5 rounded-full bg-[var(--color-text-muted)] animate-thinking" style="animation-delay:320ms"></span>
    </div>
  {:else if isInterruptedEmpty}
    <div class="text-sm italic text-[var(--color-text-muted)]">Stopped before any output.</div>
  {:else}
    {#if quotedText}
      <blockquote
        class="mb-2 whitespace-pre-wrap border-l-2 border-[var(--color-border)] pl-3 text-sm leading-snug text-[var(--color-text-muted)]"
        title="Replied-to Telegram message"
      >{quotedText}</blockquote>
    {/if}
    {#if report}
      <ReviewReportView {report} />
    {:else}
      <div class={["markdown text-base", { typing: streaming }]} {@attach codeCopy}>
        {@html renderMarkdown(message.text || "")}
      </div>
    {/if}

    {#if uploadIds.length}
      <div class="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
        {#each uploadIds as uploadId (uploadId)}
          <HistoricalImage {uploadId} />
        {/each}
      </div>
    {/if}

    {#if audioUploadIds.length}
      <div class="mt-3 space-y-2">
        {#each audioUploadIds as uploadId (uploadId)}
          <HistoricalAudio {uploadId} />
        {/each}
      </div>
    {/if}

    {#if fileUploadIds.length}
      <div class="mt-3 space-y-2">
        {#each fileUploadIds as uploadId (uploadId)}
          <HistoricalFile {uploadId} />
        {/each}
      </div>
    {/if}
  {/if}
  </div>

  {#if streaming}
    <div class="mt-2 flex items-center gap-2 text-xs tabular-nums text-[var(--color-text-muted)]">
      <span class="size-1.5 rounded-full bg-[var(--color-accent)] animate-pulse"></span>
      <span>{currentToolName ?? "Writing"}</span>
      {#if startedAt}<span title="Time since the turn started">{fmtElapsed(elapsed)}</span>{/if}
      {#if lastActivityAt && idleMaxS > 0}
        <span class={idleWarn ? "text-[var(--color-danger)]" : ""} title="Time since the last activity; the turn times out at {fmtMSS(idleMaxS)}">idle {fmtMSS(idleS)}/{fmtMSS(idleMaxS)}</span>
      {/if}
    </div>
  {:else if isUser && message.text}
    <div class="mt-1 flex items-center justify-end gap-1 text-xs text-[var(--color-text-muted)]">
      {@render actions()}
    </div>
  {/if}
</div>

<style>
  /* The caret sits at the end of the last line being typed, not under it. */
  .typing > :global(:last-child)::after {
    content: "";
    display: inline-block;
    width: 2px;
    height: 1em;
    margin-left: 2px;
    vertical-align: text-bottom;
    background: var(--color-text);
    animation: blink 1s steps(2) infinite;
  }
</style>
