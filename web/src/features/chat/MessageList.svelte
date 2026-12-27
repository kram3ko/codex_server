<script lang="ts">
  import { ArrowDown, Sparkles } from "lucide-svelte";
  import { tick } from "svelte";

  import type { Attachment as ChatAttachment } from "../../gen/codex/v1/chat_pb";
  import type { Message as ChatMessage } from "../../gen/codex/v1/message_pb";
  import Activity from "./Activity.svelte";
  import Attachment from "./Attachment.svelte";
  import { hasProgress, type LiveProgress } from "./liveProgress";
  import LiveProgressView from "./LiveProgress.svelte";
  import { clientIdOf, ROLE_USER, type ScrollIntent, type ScrollTarget } from "./liveTurn";
  import Message from "./Message.svelte";
  import QuestionCard from "./QuestionCard.svelte";
  import { isReviewRequest } from "./reviewReport";
  import type { ToolEvent } from "./toolEvent";

  const JUMP_BUTTON_DISTANCE_PX = 240;
  // Rows not stored yet carry negative ids.
  const NO_ID = 0n;

  let {
    chatId,
    messages,
    scrollIntent,
    streamingClientId,
    tools,
    attachments,
    progress,
    draftStartedAt,
    lastActivityAt,
    idleTimeoutMs,
    loading = false,
    loadingOlder = false,
    hasMoreOlder = false,
    onloadolder,
    onbranch,
    onrevert,
    onanswer
  }: {
    /** The first page of the chat is still on its way. */
    loading?: boolean;
    chatId: bigint | null;
    messages: ChatMessage[];
    scrollIntent: ScrollIntent;
    streamingClientId: string | null;
    tools: ToolEvent[];
    attachments: ChatAttachment[];
    progress: LiveProgress;
    draftStartedAt?: number;
    lastActivityAt?: number;
    idleTimeoutMs?: number;
    loadingOlder?: boolean;
    hasMoreOlder?: boolean;
    onloadolder?: () => void;
    /** Absent while a turn runs: a chat is cut only between turns. */
    onbranch?: (message: ChatMessage) => void;
    onrevert?: (message: ChatMessage) => void;
    /** Sends the user's answer to what the agent asked. */
    onanswer?: (text: string) => void;
  } = $props();

  function messageKey(message: ChatMessage): string {
    return clientIdOf(message) ?? message.id.toString();
  }

  let container = $state<HTMLDivElement | null>(null);
  let topSentinel = $state<HTMLDivElement | null>(null);
  let stickToBottom = $state(true);
  let farFromBottom = $state(false);

  const currentToolName = $derived(tools.find((t) => t.status === "running")?.name);

  let lastScrollTop = 0;
  let lastMessagesLen = 0;
  let lastFirstMessageId: bigint | null = null;
  let lastChatId: bigint | null = null;
  let lastScrollIntentSeq = 0;
  // Запит на scroll від батька, що його застосує єдиний layout-ефект нижче
  // (інакше append-stick і intent планували б два конкурентні tick().then і
  // другий затирав би перший).
  let pendingScrollTarget: ScrollTarget | null = null;
  // Snapshot перед load-older — після того як прийшли нові, відновлюємо
  // scrollTop = newScrollHeight - prevScrollHeight + prevScrollTop. Гарантоване
  // збереження viewport на тому ж повідомленні (надійніше browser anchor).
  let scrollAnchor: { scrollHeight: number; scrollTop: number } | null = null;

  function onscroll() {
    if (!container) return;
    const { scrollTop, scrollHeight, clientHeight } = container;
    farFromBottom = scrollHeight - scrollTop - clientHeight > JUMP_BUTTON_DISTANCE_PX;
    if (scrollTop < lastScrollTop) {
      stickToBottom = false;
    } else if (scrollHeight - scrollTop - clientHeight < 50) {
      stickToBottom = true;
    }
    lastScrollTop = scrollTop;
  }

  function scrollToBottom() {
    if (!container) return;
    container.scrollTop = container.scrollHeight;
  }

  function jumpToLatest() {
    stickToBottom = true;
    scrollToBottom();
  }

  function scrollToStream() {
    if (!container) return;
    const streaming = container?.querySelector<HTMLElement>('[data-streaming="true"]');
    if (streaming) {
      const containerRect = container.getBoundingClientRect();
      const streamingRect = streaming.getBoundingClientRect();
      container.scrollTop += streamingRect.bottom - containerRect.bottom;
      return;
    }
    scrollToBottom();
  }

  $effect(() => {
    if (chatId === lastChatId) return;
    lastChatId = chatId;
    stickToBottom = true;
    lastScrollTop = 0;
    lastMessagesLen = 0;
    lastFirstMessageId = null;
    scrollAnchor = null;
  });

  $effect(() => {
    const intent = scrollIntent;
    if (intent.seq === lastScrollIntentSeq) return;
    lastScrollIntentSeq = intent.seq;
    stickToBottom = true;
    scrollAnchor = null;
    pendingScrollTarget = intent.target;
  });

  // IntersectionObserver на top-sentinel — спрацьовує один раз коли він
  // в'їжджає у viewport, замість шумного `scrollTop<100` на кожен onscroll.
  $effect(() => {
    if (!container || !topSentinel) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (!entries[0]?.isIntersecting) return;
        if (!hasMoreOlder || loadingOlder || !container) return;
        scrollAnchor = {
          scrollHeight: container.scrollHeight,
          scrollTop: container.scrollTop
        };
        onloadolder?.();
      },
      { root: container, rootMargin: "100px 0px 0px 0px" }
    );
    io.observe(topSentinel);
    return () => io.disconnect();
  });

  // Append (новий send / done) → стик-вниз. Prepend (load-older) → НЕ стикаємо.
  $effect(() => {
    const firstId = messages[0]?.id ?? null;
    const prepended = lastFirstMessageId !== null && firstId !== lastFirstMessageId;
    if (messages.length > lastMessagesLen && !prepended) {
      stickToBottom = true;
    }
    lastMessagesLen = messages.length;
    lastFirstMessageId = firstId;
  });

  // Єдина точка фактичного скролу: load-older → delta-correction; інакше при
  // stickToBottom — до streaming-рядка (pending intent "stream") або до низу.
  // Один tick().then гарантує, що intent-target не затреться append-snap-ом.
  $effect(() => {
    void messages;
    void tools;
    void attachments;
    void progress;
    void scrollIntent;
    if (scrollAnchor && container) {
      const anchor = scrollAnchor;
      scrollAnchor = null;
      tick().then(() => {
        if (!container) return;
        container.scrollTop = container.scrollHeight - anchor.scrollHeight + anchor.scrollTop;
      });
      return;
    }
    if (!stickToBottom) return;
    const target = pendingScrollTarget;
    pendingScrollTarget = null;
    tick().then(() => {
      if (!container) return;
      if (target === "stream") scrollToStream();
      else scrollToBottom();
      lastScrollTop = container.scrollTop;
    });
  });
</script>

<div class="relative min-h-0 flex-1">
{#if messages.length === 0 && !loading}
  <div class="pointer-events-none absolute inset-0 grid place-items-center px-6">
    <div class="text-center">
      <div class="mx-auto mb-4 grid size-12 place-items-center rounded-2xl bg-[var(--color-accent)] text-[var(--color-on-accent)]"><Sparkles size={22} /></div>
      <h2 class="text-2xl font-semibold tracking-tight">What are we working on?</h2>
      <p class="mt-2 text-sm text-[var(--color-text-muted)]">Ask a question, attach a file or record a voice message.</p>
    </div>
  </div>
{/if}
<div bind:this={container} {onscroll} class="h-full overflow-y-auto px-4 py-6 md:px-6">
  <div class="mx-auto flex max-w-reading flex-col gap-3">
    <div bind:this={topSentinel} aria-hidden="true"></div>
    {#if loadingOlder}
      <div class="grid place-items-center text-xs text-[var(--color-text-muted)]">Loading earlier messages…</div>
    {/if}
    {#each messages as message, index (messageKey(message))}
      {const streaming = $derived(clientIdOf(message) === streamingClientId)}
      {const isUser = $derived(message.role === ROLE_USER)}
      {const stored = $derived(message.id > NO_ID)}
      {const answersReview = $derived(!isUser && isReviewRequest(messages[index - 1]?.meta))}
      <article
        data-streaming={streaming ? "true" : undefined}
        class="msg-in flex min-w-0 flex-col gap-2 {isUser ? 'items-end' : 'items-stretch'}"
      >
        {#if streaming && hasProgress(progress)}
          <LiveProgressView {progress} />
        {/if}
        {#if streaming && tools.length}
          <Activity {tools} />
        {/if}
        <Message
          {message}
          {streaming}
          startedAt={streaming ? draftStartedAt : undefined}
          lastActivityAt={streaming ? lastActivityAt : undefined}
          idleTimeoutMs={streaming ? idleTimeoutMs : undefined}
          currentToolName={streaming ? currentToolName : undefined}
          onbranch={stored && onbranch ? () => onbranch(message) : undefined}
          onrevert={stored && isUser && onrevert ? () => onrevert(message) : undefined}
          {answersReview}
        />
        {#if streaming && attachments.length}
          <div class="grid grid-cols-1 gap-2 md:grid-cols-2">
            {#each attachments as attachment (`${attachment.kind}:${attachment.source}`)}
              <Attachment {attachment} />
            {/each}
          </div>
        {/if}
        {#if streaming && progress.questions.length && onanswer}
          <QuestionCard questions={progress.questions} {onanswer} />
        {/if}
      </article>
    {/each}
  </div>
</div>
  {#if farFromBottom}
    <button
      class="glass absolute bottom-3 left-1/2 grid size-9 -translate-x-1/2 place-items-center rounded-full shadow-[var(--shadow-popover)]"
      title="Jump to the latest message"
      type="button"
      onclick={jumpToLatest}
    >
      <ArrowDown size={16} />
    </button>
  {/if}
</div>
