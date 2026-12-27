<script lang="ts">
  import { MessageCircleQuestion, SendHorizontal } from "lucide-svelte";

  import type { AgentQuestion } from "../../gen/codex/v1/chat_pb";
  import { answerText } from "./questionAnswer";

  // The agent waits for this answer; it goes in as a message of the running turn.
  let { questions, onanswer }: { questions: AgentQuestion[]; onanswer: (text: string) => void } = $props();

  // One chosen or typed answer per question, by position.
  let picked = $state<string[]>([]);
  let typed = $state<string[]>([]);

  $effect(() => {
    picked = questions.map((question) => question.options[0] ?? "");
    typed = questions.map(() => "");
  });

  const answers = $derived(questions.map((_, index) => typed[index]?.trim() || picked[index] || ""));
  const complete = $derived(answers.every((answer) => answer !== ""));

  function send(e?: Event) {
    e?.preventDefault();
    if (!complete) return;
    onanswer(answerText(questions, answers));
  }

  // A single question with options needs one tap.
  function choose(index: number, option: string) {
    picked[index] = option;
    typed[index] = "";
    if (questions.length === 1) send();
  }
</script>

<form class="card glass-bubble" onsubmit={send}>
  <header class="flex items-center gap-2 text-xs font-medium uppercase tracking-[0.06em] text-[var(--color-text-muted)]">
    <MessageCircleQuestion size={14} class="text-[var(--color-accent)]" />
    Codex is waiting for your answer
  </header>
  {#each questions as question, index (index)}
    <fieldset class="flex flex-col gap-2">
      <legend class="mb-1.5 text-sm font-medium">{question.title}</legend>
      {#if question.options.length}
        <div class="flex flex-wrap gap-1.5">
          {#each question.options as option (option)}
            <button
              class={["option", { chosen: picked[index] === option && !typed[index]?.trim() }]}
              type="button"
              onclick={() => choose(index, option)}
            >
              {option}
            </button>
          {/each}
        </div>
      {/if}
      <input class="row-input" placeholder={question.options.length ? "Or answer in your own words" : "Your answer"} bind:value={typed[index]} />
    </fieldset>
  {/each}
  <div class="flex justify-end">
    <button class="send" type="submit" disabled={!complete}><SendHorizontal size={14} />Answer</button>
  </div>
</form>

<style>
  .card {
    display: flex;
    flex-direction: column;
    gap: 12px;
    width: 100%;
    padding: 14px 16px;
    border-radius: 1rem;
    border: 1px solid color-mix(in srgb, var(--color-accent) 35%, var(--color-border));
  }
  .option {
    padding: 5px 12px;
    border-radius: 999px;
    border: 1px solid var(--color-border);
    font-size: 0.875rem;
    transition: background 120ms ease, border-color 120ms ease;
  }
  .option:hover {
    background: var(--color-surface-2);
  }
  .option.chosen {
    border-color: var(--color-accent);
    background: color-mix(in srgb, var(--color-accent) 12%, transparent);
  }
  .send {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    height: 32px;
    padding: 0 12px;
    border-radius: var(--radius-control);
    background: var(--color-accent);
    color: white;
    font-size: 0.875rem;
    font-weight: 500;
  }
  .send:disabled {
    opacity: 0.5;
  }
</style>
