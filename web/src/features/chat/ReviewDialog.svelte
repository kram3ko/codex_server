<script lang="ts">
  import { Dialog } from "bits-ui";

  import { ReviewKind } from "../../gen/codex/v1/chat_pb";
  import type { ReviewTargetInit } from "./drafts";

  let {
    open = $bindable(false),
    onstart
  }: {
    open: boolean;
    onstart: (review: ReviewTargetInit) => void;
  } = $props();

  const DEFAULT_BRANCH = "main";
  const CHOICES = [
    { kind: ReviewKind.UNCOMMITTED, label: "Uncommitted changes", hint: "Staged, unstaged and new files" },
    { kind: ReviewKind.BASE_BRANCH, label: "Against a branch", hint: "Everything the current branch adds" },
    { kind: ReviewKind.COMMIT, label: "A commit", hint: "What one commit changed" },
    { kind: ReviewKind.CUSTOM, label: "Custom", hint: "Say what to look at" }
  ] as const;

  let kind = $state<ReviewKind>(ReviewKind.UNCOMMITTED);
  let branch = $state(DEFAULT_BRANCH);
  let sha = $state("");
  let instructions = $state("");

  const ready = $derived(
    kind === ReviewKind.UNCOMMITTED ||
      (kind === ReviewKind.BASE_BRANCH && branch.trim() !== "") ||
      (kind === ReviewKind.COMMIT && sha.trim() !== "") ||
      (kind === ReviewKind.CUSTOM && instructions.trim() !== "")
  );

  function start(e: Event) {
    e.preventDefault();
    if (!ready) return;
    onstart({
      kind,
      branch: kind === ReviewKind.BASE_BRANCH ? branch.trim() : "",
      sha: kind === ReviewKind.COMMIT ? sha.trim() : "",
      instructions: kind === ReviewKind.CUSTOM ? instructions.trim() : ""
    });
    open = false;
  }
</script>

<Dialog.Root bind:open>
  <Dialog.Portal>
    <Dialog.Overlay class="fixed inset-0 z-50 bg-black/50" />
    <Dialog.Content
      class="fixed left-1/2 top-1/2 z-50 w-[min(28rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-[var(--radius-card)] border border-[var(--color-border)] bg-[var(--color-surface)] p-5 shadow-[var(--shadow-popover)]"
    >
      <Dialog.Title class="text-base font-semibold">Code review</Dialog.Title>
      <Dialog.Description class="mt-1.5 text-sm text-[var(--color-text-muted)]">
        Codex reads the changes in the workspace and reports what to fix, most urgent first.
      </Dialog.Description>
      <form class="mt-4 flex flex-col gap-2" onsubmit={start}>
        {#each CHOICES as choice (choice.kind)}
          <label class={["choice", { picked: kind === choice.kind }]}>
            <input type="radio" name="review-kind" value={choice.kind} bind:group={kind} />
            <span class="flex flex-col">
              <span class="text-sm font-medium">{choice.label}</span>
              <span class="text-xs text-[var(--color-text-muted)]">{choice.hint}</span>
            </span>
          </label>
        {/each}

        {#if kind === ReviewKind.BASE_BRANCH}
          <input class="row-input" placeholder="Base branch" bind:value={branch} />
        {:else if kind === ReviewKind.COMMIT}
          <input class="row-input" placeholder="Commit hash" bind:value={sha} />
        {:else if kind === ReviewKind.CUSTOM}
          <textarea class="row-input min-h-20 py-2" placeholder="What should the review focus on?" bind:value={instructions}></textarea>
        {/if}

        <div class="mt-3 flex justify-end gap-2">
          <Dialog.Close class="h-9 rounded-[var(--radius-control)] border border-[var(--color-border)] px-3.5 text-sm transition hover:bg-[var(--color-surface-2)]">
            Cancel
          </Dialog.Close>
          <button
            class="h-9 rounded-[var(--radius-control)] bg-[var(--color-accent)] px-3.5 text-sm font-medium text-white transition hover:brightness-110 disabled:opacity-50"
            type="submit"
            disabled={!ready}
          >
            Start review
          </button>
        </div>
      </form>
    </Dialog.Content>
  </Dialog.Portal>
</Dialog.Root>

<style>
  .choice {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 10px;
    border: 1px solid var(--color-border);
    border-radius: var(--radius-control);
    cursor: pointer;
  }
  .choice.picked {
    border-color: var(--color-accent);
    background: color-mix(in srgb, var(--color-accent) 8%, transparent);
  }
  .choice input {
    accent-color: var(--color-accent);
  }
</style>
