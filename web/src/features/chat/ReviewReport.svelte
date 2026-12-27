<script lang="ts">
  import { FileCode2 } from "lucide-svelte";

  import { renderMarkdown } from "./markdown";
  import type { ReviewReport } from "./reviewReport";

  let { report }: { report: ReviewReport } = $props();

  // P0 and P1 must be fixed, P2 should be, P3 is a nicety.
  const URGENT_UP_TO = 1;
  const SHOULD_UP_TO = 2;

  function tone(priority: number): string {
    if (priority <= URGENT_UP_TO) return "urgent";
    if (priority <= SHOULD_UP_TO) return "should";
    return "nicety";
  }
</script>

<div class="flex flex-col gap-3">
  {#if report.summary}
    <div class="markdown text-base">{@html renderMarkdown(report.summary)}</div>
  {/if}
  <div class="text-xs font-medium uppercase tracking-[0.06em] text-[var(--color-text-muted)]">
    Findings · {report.findings.length}
  </div>
  {#each report.findings as finding, index (index)}
    <section class={["finding", tone(finding.priority)]}>
      <header class="flex items-start gap-2">
        <span class="badge">P{finding.priority}</span>
        <span class="min-w-0 flex-1 font-medium">{finding.title}</span>
      </header>
      <div class="flex items-center gap-1.5 text-xs text-[var(--color-text-muted)]">
        <FileCode2 size={13} class="shrink-0" />
        <code class="truncate">{finding.location}</code>
      </div>
      {#if finding.body}
        <div class="markdown text-sm">{@html renderMarkdown(finding.body)}</div>
      {/if}
    </section>
  {/each}
</div>

<style>
  .finding {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 10px 12px;
    border: 1px solid var(--color-border);
    border-left-width: 3px;
    border-radius: var(--radius-control);
    background: color-mix(in srgb, var(--color-surface-2) 70%, transparent);
  }
  .badge {
    flex-shrink: 0;
    padding: 1px 6px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    color: var(--tone);
    background: color-mix(in srgb, var(--tone) 14%, transparent);
  }
  .urgent {
    --tone: var(--color-danger);
    border-left-color: var(--color-danger);
  }
  .should {
    --tone: var(--color-warning);
    border-left-color: var(--tone);
  }
  .nicety {
    --tone: var(--color-text-muted);
    border-left-color: var(--color-border);
  }
</style>
