<script lang="ts">
  import { AlertTriangle, Menu, Phone } from "lucide-svelte";
  import { onDestroy, onMount } from "svelte";
  import type { Snippet } from "svelte";
  import { MediaQuery } from "svelte/reactivity";

  import Spinner from "../../shared/components/Spinner.svelte";
  import CallPanel from "./CallPanel.svelte";
  import { createChatController } from "./chatController.svelte";
  import ChatList from "./ChatList.svelte";
  import Composer from "./Composer.svelte";
  import MessageList from "./MessageList.svelte";
  import LimitNotice from "./LimitNotice.svelte";
  import { codexLimit } from "./codexLimit.svelte";
  import ProjectPicker from "./ProjectPicker.svelte";
  import QueuedMessages from "./QueuedMessages.svelte";
  import ThreadMenu from "./ThreadMenu.svelte";
  import { VoiceCall } from "./voiceCall.svelte";
  import VoicePicker from "./VoicePicker.svelte";

  let {
    navigation,
    account,
    title,
    content,
    canCall = false,
    isAdmin = false,
    onopenchat
  }: {
    navigation: Snippet<[boolean?]>;
    account: Snippet<[boolean?]>;
    /** Heading of the section shown instead of the chat. */
    title?: string;
    content?: Snippet;
    canCall?: boolean;
    isAdmin?: boolean;
    onopenchat: () => boolean;
  } = $props();

  const NARROW_SCREEN = "(max-width: 767px)";
  const VOICE_CHAT_TITLE = "Voice call";

  const chat = createChatController();
  const narrow = new MediaQuery(NARROW_SCREEN);
  let drawerOpen = $state(false);

  const heading = $derived(
    title ?? (chat.selected ? chat.selected.title || `Chat #${chat.selected.id}` : "Codex")
  );

  let call = $state<VoiceCall | null>(null);

  async function startCall() {
    // Opened with no chat (as the Telegram Mini App often is), the call gets one of its own.
    if (!chat.selected) await chat.createChat(VOICE_CHAT_TITLE);
    const target = chat.selected;
    if (!target) return;
    // What was said is saved in the chat as the call goes; show it once it ends.
    const started = new VoiceCall(target.id, () => {
      if (disposed) return;
      if (chat.selected?.id === target.id) void chat.selectChat(target);
      if (!started.error) call = null;
    });
    call = started;
    void started.start();
  }

  $effect(() => {
    if (call && chat.selected?.id !== call.chatId) call.hangUp();
  });

  let disposed = false;
  onMount(chat.start);
  onDestroy(() => {
    disposed = true;
    call?.hangUp();
    chat.dispose();
  });
</script>

<svelte:window onkeydown={(e) => e.key === "Escape" && (drawerOpen = false)} />

<main class="flex h-dvh min-h-0">
  {#if narrow.current && drawerOpen}
    <button class="fixed inset-0 z-30 bg-black/50" aria-label="Close menu" type="button" onclick={() => (drawerOpen = false)}></button>
  {/if}
  <ChatList
    {navigation}
    {account}
    chats={chat.chats}
    selectedId={content ? null : (chat.selected?.id ?? null)}
    busyChats={chat.busyChats}
    drawer={narrow.current}
    open={drawerOpen}
    onclose={() => (drawerOpen = false)}
    onselect={(target) => {
      if (!onopenchat()) return;
      drawerOpen = false;
      void chat.selectChat(target);
    }}
    oncreate={(name) => {
      if (!onopenchat()) return;
      drawerOpen = false;
      void chat.createChat(name);
    }}
    onrename={chat.renameChat}
    ondelete={chat.deleteChat}
    archived={chat.archived}
    onpin={chat.setPinned}
    onarchive={chat.setArchived}
    onloadarchived={chat.loadArchived}
    search={chat.searchChats}
  />

  <section class="flex min-w-0 flex-1 flex-col">
    <header class="glass-sidebar relative z-10 flex h-12 shrink-0 items-center gap-2 border-b border-[var(--color-border)] px-2 md:px-5">
      {#if narrow.current}
        <button class="icon-btn" title="Menu" type="button" onclick={() => (drawerOpen = true)}><Menu size={18} /></button>
      {/if}
      <h1 class="truncate text-sm font-medium">{heading}</h1>
      {#if !content && chat.busy}
        <span class="size-1.5 shrink-0 rounded-full bg-[var(--color-accent)] animate-pulse" title="Codex is replying"></span>
      {/if}
      <span class="flex-1"></span>
      {#if !content && isAdmin && chat.selected}
        <ProjectPicker chat={chat.selected} onpick={chat.setProject} />
      {/if}
      {#if !content && canCall && !call}
        <VoicePicker />
        <button class="icon-btn" title={chat.busy ? "Wait for the reply to finish" : "Voice call"} type="button" disabled={chat.busy} onclick={() => void startCall()}><Phone size={16} /></button>
      {/if}
      {#if !content && chat.selected}
        <ThreadMenu chat={chat.selected} busy={chat.busy} onreview={chat.startReview} />
      {/if}
    </header>
    {#if content}
      <div class="min-h-0 flex-1 overflow-auto">{@render content()}</div>
    {:else}
      {#if chat.error}
        <div class="flex items-center gap-2 border-b border-[var(--color-border)] bg-[color-mix(in_srgb,var(--color-danger)_10%,transparent)] px-4 py-2 text-sm text-[var(--color-danger)]">
          <AlertTriangle size={16} class="shrink-0" />
          {chat.error}
        </div>
      {/if}
      {#if chat.info}
        <div class="border-b border-[var(--color-border)] px-4 py-1.5 text-xs text-[var(--color-text-muted)]">
          {chat.info}
        </div>
      {/if}

      {#if chat.loading && !chat.selected}
        <div class="grid flex-1 place-items-center">
          <Spinner />
        </div>
      {:else}
        <div class="relative flex min-h-0 flex-1 flex-col">
          <MessageList loading={chat.loading} chatId={chat.selected?.id ?? null} messages={chat.messages} scrollIntent={chat.scrollIntent} streamingClientId={chat.streamingClientId} tools={chat.tools} attachments={chat.attachments} progress={chat.progress} draftStartedAt={chat.draftStartedAt} lastActivityAt={chat.lastActivityAt} idleTimeoutMs={chat.idleTimeoutMs} loadingOlder={chat.loadingOlder} hasMoreOlder={chat.hasMoreOlder} onloadolder={chat.loadOlderMessages} onbranch={chat.busy ? undefined : chat.branchFrom} onrevert={chat.busy ? undefined : chat.revertTo} onanswer={(text) => void chat.send({ text, imageIds: [], audioIds: [] })} />
          <LimitNotice canReset={isAdmin} />
        </div>
        {#if call}
          <CallPanel {call} onclose={() => (call = null)} />
        {/if}
        <QueuedMessages items={chat.queued} idle={!chat.busy} onremove={chat.removeQueued} onsend={chat.sendQueued} />
        <Composer busy={chat.busy} limited={codexLimit.until !== null} draft={chat.composerDraft} onsend={chat.send} onqueue={chat.queueMessage} oninterrupt={chat.interrupt} />
      {/if}
    {/if}
  </section>
</main>
