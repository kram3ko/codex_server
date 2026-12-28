<script lang="ts">
  import { Brain, CheckCircle2, ChevronRight, Circle, FileDiff, Loader2, SquareTerminal } from "lucide-svelte";

  import { PlanStepStatus } from "../../gen/codex/v1/chat_pb";
  import { changedFileCount, type LiveProgress } from "./liveProgress";
  import Notices from "./Notices.svelte";

  // The agent's thinking, plan, running command and file changes while it
  // works; the reply itself streams below.
  let { progress }: { progress: LiveProgress } = $props();

  const files = $derived(changedFileCount(progress.diff));
  const diffLines = $derived(progress.diff ? progress.diff.split("\n") : []);

  function lineClass(line: string): string {
    if (line.startsWith("+++") || line.startsWith("---")) return "meta";
    if (line.startsWith("+")) return "added";
    if (line.startsWith("-")) return "removed";
    if (line.startsWith("@@") || line.startsWith("diff --git")) return "meta";
    return "";
  }
</script>

<div class="flex w-full flex-col gap-1.5 text-sm">
  <Notices notices={progress.notices} />
  {#if progress.reasoning}
    <details class="group" open>
      <summary class="row"><Brain size={14} />Thinking<ChevronRight size={14} class="chevron" /></summary>
      <p class="body whitespace-pre-wrap italic">{progress.reasoning}</p>
    </details>
  {/if}

  {#if progress.plan.length}
    <section class="body" aria-label="Plan">
      {#if progress.planNote}<p class="mb-1 text-[var(--color-text-muted)]">{progress.planNote}</p>{/if}
      <ol class="flex flex-col gap-0.5">
        {#each progress.plan as step, index (index)}
          <li class={["flex items-start gap-2", { done: step.status === PlanStepStatus.COMPLETED }]}>
            {#if step.status === PlanStepStatus.COMPLETED}
              <CheckCircle2 size={14} class="mt-0.5 shrink-0 text-[var(--color-accent)]" />
            {:else if step.status === PlanStepStatus.IN_PROGRESS}
              <Loader2 size={14} class="mt-0.5 shrink-0 animate-spin text-[var(--color-accent)]" />
            {:else}
              <Circle size={14} class="mt-0.5 shrink-0 text-[var(--color-text-muted)]" />
            {/if}
            <span>{step.step}</span>
          </li>
        {/each}
      </ol>
    </section>
  {/if}

  {#if progress.output}
    <section aria-label="Command output">
      <div class="row"><SquareTerminal size={14} />Output</div>
      <pre class="code">{progress.output}</pre>
    </section>
  {/if}

  {#if progress.diff}
    <details class="group">
      <summary class="row">
        <FileDiff size={14} />{files} {files === 1 ? "file" : "files"} changed{progress.diffTruncated ? " (shortened)" : ""}
        <ChevronRight size={14} class="chevron" />
      </summary>
      <pre class="code">{#each diffLines as line, index (index)}<span class={lineClass(line)}>{line}{"\n"}</span>{/each}</pre>
    </details>
  {/if}
</div>

<style>
  .row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 2px 0;
    color: var(--color-text-muted);
    cursor: pointer;
    list-style: none;
  }
  summary.row:hover {
    color: var(--color-text);
  }
  .row :global(.chevron) {
    transition: transform 150ms;
  }
  details[open] > .row :global(.chevron) {
    transform: rotate(90deg);
  }
  .body {
    border-left: 1px solid var(--color-border);
    padding-left: 12px;
    color: var(--color-text-muted);
    max-height: 12rem;
    overflow: auto;
  }
  .done span {
    color: var(--color-text-muted);
    text-decoration: line-through;
  }
  .code {
    max-height: 14rem;
    overflow: auto;
    margin-top: 4px;
    border-radius: var(--radius-control);
    background: var(--color-surface-2);
    padding: 8px 10px;
    font-size: 12px;
    line-height: 1.45;
    white-space: pre-wrap;
    word-break: break-all;
  }
  .added {
    color: var(--color-accent);
  }
  .removed {
    color: var(--color-danger);
  }
  .meta {
    color: var(--color-text-muted);
  }
</style>
