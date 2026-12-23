<script lang="ts">
  import { AlertTriangle } from "lucide-svelte";
  import { onDestroy, onMount, tick } from "svelte";
  import type { Snippet } from "svelte";
  import { SvelteSet } from "svelte/reactivity";

  import ChatList from "./ChatList.svelte";
  import Composer from "./Composer.svelte";
  import {
    ChatView,
    clientIdOf,
    isEmptyAssistantMessage,
    suffixAfterPrefix,
    type LiveDraft,
    type ScrollIntent,
    type ScrollTarget
  } from "./liveTurn";
  import MessageList from "./MessageList.svelte";
  import type { ToolEvent } from "./toolEvent";
  import { createTypewriter } from "./typewriter.svelte";
  import { turnSignal } from "./turnSignal.svelte";
  import { create } from "@bufbuild/protobuf";
  import { TimestampSchema } from "@bufbuild/protobuf/wkt";

  import type { Attachment as ChatAttachment, Chat, ChatEvent } from "../../gen/codex/v1/chat_pb";
  import type { Message as ChatMessage } from "../../gen/codex/v1/message_pb";
  import { MessageSchema } from "../../gen/codex/v1/message_pb";
  import Spinner from "../../shared/components/Spinner.svelte";
  import { chatClient, messageClient } from "../../shared/lib/clients";
  import { randomUuid } from "../../shared/lib/ids";

  let { navigation, content, onopenchat }: { navigation: Snippet<[boolean?]>; content?: Snippet; onopenchat: () => boolean } = $props();

  function nowTimestamp() {
    const ms = Date.now();
    return create(TimestampSchema, {
      seconds: BigInt(Math.floor(ms / 1000)),
      nanos: (ms % 1000) * 1_000_000
    });
  }

  let chats = $state<Chat[]>([]);
  let selected = $state<Chat | null>(null);
  let messages = $state<ChatMessage[]>([]);
  let streamingClientId = $state<string | null>(null);
  let tools = $state<ToolEvent[]>([]);
  let attachments = $state<ChatAttachment[]>([]);
  let loading = $state(false);
  let busy = $state(false);
  /** Chat IDs with a server-side STARTING/RUNNING turn (sidebar spinner source). */
  const busyChats = new SvelteSet<bigint>();

  /** Rebuild busyChats from the authoritative ListChats snapshot. */
  function syncBusyFromServer(list: Chat[]) {
    busyChats.clear();
    for (const c of list) if (c.activeTurnId) busyChats.add(c.id);
  }
  let error = $state("");
  let info = $state("");
  let draftStartedAt = $state<number | undefined>(undefined);
  let lastActivityAt = $state<number | undefined>(undefined);
  const view = new ChatView();
  let pendingHistory: Promise<void> | null = null;
  let streamedPrefix = "";
  let scrollIntent = $state<ScrollIntent>({ seq: 0, target: "bottom" });
  const liveDrafts = new Map<bigint, LiveDraft>();
  // Negative monotonic id для placeholder-рядків (resume/send). DB ids
  // позитивні autoincrement — від'ємні гарантовано не колізують.
  let placeholderSeq = -1n;

  const IDLE_TIMEOUT_MS = 300_000;

  let infoTimer: ReturnType<typeof setTimeout> | null = null;
  function flashInfo(message: string): void {
    info = message;
    if (infoTimer) clearTimeout(infoTimer);
    infoTimer = setTimeout(() => { info = ""; infoTimer = null; }, 3000);
  }

  onDestroy(() => {
    if (infoTimer) clearTimeout(infoTimer);
    view.dispose();
    activityAbort?.abort();
  });

  const typer = createTypewriter();

  function requestScroll(target: ScrollTarget): void {
    scrollIntent = { seq: scrollIntent.seq + 1, target };
  }

  // Per-token checkpoint: stores the live `messages`/`tools`/`attachments`
  // arrays by reference (вони реассайняться, не мутуються in-place, тож це
  // стабільний snapshot без копіювання). `displayMessages` накладає
  // typer.displayed на streaming-рядок, тож текст у draft несе typewriter, а
  // не запечений у повідомлення snapshot.
  function saveLiveDraft(
    chatId: bigint,
    clientId: string,
    lastEventId: string,
    serverTurnId: bigint | null,
    flush = true
  ) {
    if (flush) typer.flush();
    liveDrafts.set(chatId, {
      clientId,
      messages,
      text: flush ? typer.displayed : typer.fullText,
      streamedPrefix,
      lastEventId,
      serverTurnId,
      tools,
      attachments,
      draftStartedAt,
      lastActivityAt
    });
  }

  function dropLiveDraft(chat: Chat | null) {
    if (chat) liveDrafts.delete(chat.id);
  }

  function saveCurrentLiveDraft() {
    if (!selected || !streamingClientId) return;
    const existing = liveDrafts.get(selected.id);
    saveLiveDraft(
      selected.id,
      streamingClientId,
      existing?.lastEventId ?? "",
      existing?.serverTurnId ?? null
    );
  }

  function restoreLiveDraft(draft: LiveDraft) {
    messages = [...draft.messages];
    streamingClientId = draft.clientId;
    streamedPrefix = draft.streamedPrefix;
    tools = [...draft.tools];
    attachments = [...draft.attachments];
    draftStartedAt = draft.draftStartedAt;
    lastActivityAt = draft.lastActivityAt;
    busy = true;
    typer.reset();
    if (draft.text) {
      typer.push(draft.text);
      typer.flush();
    }
    requestScroll("stream");
  }

  // Спільний commit для `done` обох loop-ів (send + resume): swap placeholder
  // на persisted, видалити placeholder коли фінальний текст порожній, або
  // append якщо placeholder уже зник.
  function commitDone(
    persisted: ChatMessage | undefined,
    finalText: string,
    clientId: string
  ) {
    if (persisted && selected && persisted.chatId !== selected.id) {
      messages = messages.filter((m) => clientIdOf(m) !== clientId);
      error = "Received a reply for a different chat";
      return;
    }
    const doneText = suffixAfterPrefix(streamedPrefix, persisted?.text || finalText, typer.displayed);
    if (!persisted) {
      messages = messages.map((m) =>
        clientIdOf(m) === clientId ? create(MessageSchema, { ...m, text: doneText }) : m
      );
      return;
    }
    const rendered = create(MessageSchema, { ...persisted, text: doneText });
    const hasPlaceholder = messages.some((m) => clientIdOf(m) === clientId);
    if (hasPlaceholder) {
      messages = doneText
        ? messages.map((m) => (clientIdOf(m) === clientId ? rendered : m))
        : messages.filter((m) => clientIdOf(m) !== clientId);
    } else if (doneText && !messages.some((m) => m.id === persisted.id)) {
      messages = [...messages, rendered];
    }
  }

  const displayMessages = $derived.by((): ChatMessage[] => {
    const visible = messages.filter(
      (m) => clientIdOf(m) === streamingClientId || !isEmptyAssistantMessage(m)
    );
    if (!streamingClientId) return visible;
    return visible.map((m) =>
      clientIdOf(m) === streamingClientId
        ? create(MessageSchema, { ...m, text: typer.displayed })
        : m
    );
  });

  async function loadChats(silent = false) {
    if (!silent) loading = true;
    error = "";
    try {
      const response = await chatClient.listChats({ pagination: { limit: 100 } });
      chats = [...response.chats];
      syncBusyFromServer(chats);
      if (!selected && chats[0]) {
        await selectChat(chats[0]);
      }
    } catch (exc) {
      error = exc instanceof Error ? exc.message : "Failed to load chats";
    } finally {
      loading = false;
    }
  }

  async function createChat(title: string) {
    error = "";
    try {
      const chat = await chatClient.createChat({ title });
      chats = [chat, ...chats];
      await selectChat(chat);
    } catch (exc) {
      error = exc instanceof Error ? exc.message : "Failed to create chat";
    }
  }

  async function renameChat(chat: Chat, title: string) {
    error = "";
    try {
      const updated = await chatClient.renameChat({ chatId: chat.id, title });
      chats = chats.map((c) => (c.id === chat.id ? updated : c));
      if (selected?.id === chat.id) selected = updated;
    } catch (exc) {
      error = exc instanceof Error ? exc.message : "Failed to rename chat";
    }
  }

  async function deleteChat(chat: Chat) {
    error = "";
    try {
      await chatClient.deleteChat({ chatId: chat.id });
      chats = chats.filter((c) => c.id !== chat.id);
      if (selected?.id === chat.id) {
        selected = null;
        liveDrafts.delete(chat.id);
        await selectChat(chats[0] ?? null);
      }
    } catch (exc) {
      error = exc instanceof Error ? exc.message : "Failed to delete chat";
    }
  }

  const PAGE_SIZE = 10;
  let loadingOlder = $state(false);
  let hasMoreOlder = $state(false);

  async function loadChatMessages(chat: Chat) {
    const signal = view.renew();
    loadingOlder = false;
    hasMoreOlder = false;
    selected = chat;
    const draft = liveDrafts.get(chat.id);
    if (draft) {
      restoreLiveDraft(draft);
      busyChats.add(chat.id);
      void resumeActiveTurn(chat, signal, draft);
      return;
    }
    streamingClientId = null;
    try {
      const response = await messageClient.listMessages({
        chatId: chat.id,
        pagination: { limit: PAGE_SIZE }
      }, { signal });
      if (signal.aborted) return;
      messages = response.messages.filter((m) => m.chatId === chat.id);
      hasMoreOlder = response.messages.length >= PAGE_SIZE;
      requestScroll("bottom");
      void resumeActiveTurn(chat, signal);
    } catch (exc) {
      if (!signal.aborted) error = exc instanceof Error ? exc.message : "Failed to load messages";
    }
  }

  async function resumeActiveTurn(chat: Chat, signal: AbortSignal, draft?: LiveDraft) {
    // Замало знати "є activeturn чи нема" — потрібний повний live replay
    // через placeholder + typewriter, щоб відновлений стрім виглядав як
    // оригінальний send(). На `done` swap-аємо placeholder на persisted
    // (client_id у persisted інший — від оригінального send-а — тому swap
    // по локальному `resume-`-id який ми присвоїли placeholder-ові).
    const clientId = draft?.clientId ?? `resume-${chat.id}-${Date.now()}`;
    let placeholderAdded = draft !== undefined;
    let lastResumeEventId = draft?.lastEventId ?? "";
    let resumeServerTurnId = draft?.serverTurnId ?? null;
    let toolsLocal: ToolEvent[] = draft ? [...draft.tools] : [];
    let attachmentsLocal: ChatAttachment[] = draft ? [...draft.attachments] : [];

    function ensurePlaceholder() {
      if (placeholderAdded || signal.aborted) return;
      placeholderAdded = true;
      const placeholder = create(MessageSchema, {
        id: placeholderSeq--,
        chatId: chat.id,
        role: 2,
        text: "",
        meta: { client_id: clientId },
        createdAt: nowTimestamp(),
      });
      messages = [...messages, placeholder];
      streamingClientId = clientId;
      typer.reset();
      draftStartedAt = Date.now();
      lastActivityAt = Date.now();
      busy = true;
      busyChats.add(chat.id);
      requestScroll("stream");
    }

    const checkpoint = () =>
      saveLiveDraft(chat.id, clientId, lastResumeEventId, resumeServerTurnId, false);

    try {
      for await (const event of chatClient.tailTurn(
        {
          chatId: chat.id,
          afterId: lastResumeEventId || "0",
          ...(resumeServerTurnId !== null
            ? { turnId: resumeServerTurnId }
            : {})
        },
        { signal }
      )) {
        if (signal.aborted) return;
        if (event.eventId) lastResumeEventId = event.eventId;
        lastActivityAt = Date.now();
        switch (event.kind.case) {
          case "turnStarted":
            ensurePlaceholder();
            resumeServerTurnId = event.kind.value.turnId;
            checkpoint();
            break;
          case "token":
            ensurePlaceholder();
            typer.push(event.kind.value.delta);
            checkpoint();
            break;
          case "toolCall":
            ensurePlaceholder();
            toolsLocal = [
              ...toolsLocal,
              {
                id: `${Date.now()}:${toolsLocal.length}`,
                name: event.kind.value.name,
                args: event.kind.value.args,
                status: "running",
              },
            ];
            tools = toolsLocal;
            checkpoint();
            break;
          case "toolResult": {
            ensurePlaceholder();
            const result = event.kind.value;
            const idx = toolsLocal.findIndex(
              (t) => t.name === result.name && t.status === "running"
            );
            if (idx >= 0) {
              toolsLocal = toolsLocal.map((t, i) =>
                i === idx
                  ? {
                      ...t,
                      text: result.text,
                      error: result.error,
                      status: result.error ? "error" : "done",
                    }
                  : t
              );
            } else {
              toolsLocal = [
                ...toolsLocal,
                {
                  id: `${Date.now()}:${toolsLocal.length}`,
                  name: result.name,
                  text: result.text,
                  error: result.error,
                  status: result.error ? "error" : "done",
                },
              ];
            }
            tools = toolsLocal;
            attachmentsLocal = [...attachmentsLocal, ...result.attachments];
            attachments = attachmentsLocal;
            checkpoint();
            break;
          }
          case "done": {
            const done = event.kind.value;
            await view.afterDrain(signal, typer.drained(), () => {
              commitDone(done.message, done.finalText, clientId);
              requestScroll("bottom");
              liveDrafts.delete(chat.id);
              busyChats.delete(chat.id);
              cleanupResumeState(clientId);
            });
            return;
          }
          case "error":
            liveDrafts.delete(chat.id);
            messages = messages.filter((m) => clientIdOf(m) !== clientId);
            busyChats.delete(chat.id);
            cleanupResumeState(clientId);
            return;
        }
        await tick();
      }
    } catch {
      if (signal.aborted) return;
      messages = messages.filter((m) => clientIdOf(m) !== clientId);
      cleanupResumeState(clientId);
    }
  }

  function cleanupResumeState(clientId: string) {
    // Чистимо global state ТІЛЬКИ якщо він усе ще наш — інакше aborted
    // resume міг би перетерти живий send() що почався пізніше.
    if (streamingClientId !== clientId) return;
    streamingClientId = null;
    draftStartedAt = undefined;
    lastActivityAt = undefined;
    typer.reset();
    tools = [];
    attachments = [];
    busy = false;
  }

  async function loadOlderMessages() {
    if (loadingOlder || !hasMoreOlder || !selected || messages.length === 0) return;
    const oldest = messages[0];
    if (!oldest) return;
    const { signal } = view;
    const chatId = selected.id;
    loadingOlder = true;
    try {
      const response = await messageClient.listMessages({
        chatId,
        pagination: { limit: PAGE_SIZE },
        beforeId: oldest.id
      }, { signal });
      if (signal.aborted) return;
      messages = [...response.messages.filter((m) => m.chatId === chatId), ...messages];
      hasMoreOlder = response.messages.length >= PAGE_SIZE;
    } catch (exc) {
      if (!signal.aborted) error = exc instanceof Error ? exc.message : "Failed to load messages";
    } finally {
      if (!signal.aborted) loadingOlder = false;
    }
  }

  /** Switch chat without interrupting the previous stream — `tailTurn` resumes on return. */
  async function selectChat(chat: Chat | null) {
    saveCurrentLiveDraft();
    messages = [];
    error = "";
    busy = false;
    streamingClientId = null;
    draftStartedAt = undefined;
    lastActivityAt = undefined;
    typer.reset();
    tools = [];
    attachments = [];
    streamedPrefix = "";
    if (!chat) {
      view.renew();
      selected = null;
      pendingHistory = null;
      loadingOlder = hasMoreOlder = false;
      return;
    }
    const pending = loadChatMessages(chat);
    pendingHistory = pending;
    await pending;
    if (pendingHistory === pending) pendingHistory = null;
  }

  async function send(text: string, imageIds: bigint[] = [], audioIds: bigint[] = []) {
    const previous = view.signal;
    if (pendingHistory) await pendingHistory;
    if (previous.aborted) return;
    const uploadIds = [...imageIds, ...audioIds];
    // Busy + no uploads → пробуємо steer running turn. Reject = turn закінчився
    // між нашим busy=true і RPC; просто відкриваємо новий turn без interrupt.
    // Uploads + busy → юзер свідомо хоче новий turn (steer API не приймає
    // attachments), тож interrupt'имо явно.
    if (busy && selected && uploadIds.length === 0) {
      const resp = await chatClient
        .steerTurn({ chatId: selected.id, text })
        .catch(() => null);
      if (previous.aborted) return;
      if (resp?.accepted) {
        const userMessage = create(MessageSchema, {
          id: BigInt(Date.now()),
          chatId: selected.id,
          role: 1,
          text,
          meta: { steered: true },
          createdAt: nowTimestamp()
        });
        // Split already-visible assistant text before the steered user message.
        // The same Codex turn keeps streaming after steer, but visually it is a
        // new assistant segment responding to the additional user context.
        typer.flush();
        const partialText = typer.displayed;
        const partialAssistant = partialText.trim()
          ? create(MessageSchema, {
              id: placeholderSeq--,
              chatId: selected.id,
              role: 2,
              text: partialText,
              meta: { partial: true },
              createdAt: nowTimestamp()
            })
          : null;
        if (partialAssistant) {
          streamedPrefix += partialText;
          typer.reset();
        }
        lastActivityAt = Date.now();
        const streamIdx = streamingClientId
          ? messages.findIndex((m) => clientIdOf(m) === streamingClientId)
          : -1;
        const streaming = streamIdx >= 0 ? messages[streamIdx] : undefined;
        if (streaming) {
          const before = messages.slice(0, streamIdx);
          const after = messages.slice(streamIdx + 1);
          messages = partialAssistant
            ? [...before, partialAssistant, userMessage, streaming, ...after]
            : [...before, userMessage, streaming, ...after];
        } else {
          messages = [...messages, userMessage];
        }
        saveCurrentLiveDraft();
        requestScroll("stream");
        return;
      }
      flashInfo("Turn finished — message sent as new turn");
    } else if (busy && selected) {
      await chatClient.interruptTurn({ chatId: selected.id }).catch(() => undefined);
      if (previous.aborted) return;
    }
    const signal = view.renew();
    loadingOlder = false;
    busy = true;
    const chatAtSend = selected;
    if (chatAtSend) busyChats.add(chatAtSend.id);
    error = "";
    tools = [];
    attachments = [];
    streamedPrefix = "";
    typer.reset();
    draftStartedAt = Date.now();
    lastActivityAt = Date.now();
    const userMetaJson: { upload_ids?: number[]; audio_upload_ids?: number[] } = {};
    if (imageIds.length) userMetaJson.upload_ids = imageIds.map((id) => Number(id));
    if (audioIds.length) userMetaJson.audio_upload_ids = audioIds.map((id) => Number(id));
    const userMessage = create(MessageSchema, {
      id: BigInt(Date.now()),
      chatId: selected?.id ?? 0n,
      role: 1,
      text,
      meta: Object.keys(userMetaJson).length ? userMetaJson : undefined,
      createdAt: nowTimestamp()
    });
    const clientId = randomUuid();
    streamingClientId = clientId;
    const streamingPlaceholder = create(MessageSchema, {
      id: placeholderSeq--,
      chatId: selected?.id ?? 0n,
      role: 2,
      text: "",
      meta: { client_id: clientId },
      createdAt: nowTimestamp()
    });
    messages = [...messages, userMessage, streamingPlaceholder];
    requestScroll("stream");
    let lastEventId = "";
    let serverTurnId: bigint | null = null;

    const checkpoint = () => {
      if (chatAtSend) saveLiveDraft(chatAtSend.id, clientId, lastEventId, serverTurnId, false);
    };

    async function processStream(stream: AsyncIterable<ChatEvent>): Promise<boolean> {
      let terminalSeen = false;
      for await (const event of stream) {
        if (signal.aborted) {
          break;
        }
        if (event.eventId) lastEventId = event.eventId;
        lastActivityAt = Date.now();
        switch (event.kind.case) {
          case "turnStarted":
            serverTurnId = event.kind.value.turnId;
            checkpoint();
            break;
          case "token":
            typer.push(event.kind.value.delta);
            checkpoint();
            break;
          case "toolCall":
            tools = [
              ...tools,
              {
                id: `${Date.now()}:${tools.length}`,
                name: event.kind.value.name,
                args: event.kind.value.args,
                status: "running"
              }
            ];
            checkpoint();
            break;
          case "toolResult": {
            const result = event.kind.value;
            const idx = tools.findIndex((tool) => tool.name === result.name && tool.status === "running");
            if (idx >= 0) {
              tools = tools.map((tool, i) =>
                i === idx
                  ? {
                      ...tool,
                      text: result.text,
                      error: result.error,
                      status: result.error ? "error" : "done"
                    }
                  : tool
              );
            } else {
              tools = [
                ...tools,
                {
                  id: `${Date.now()}:${tools.length}`,
                  name: result.name,
                  text: result.text,
                  error: result.error,
                  status: result.error ? "error" : "done"
                }
              ];
            }
            attachments = [...attachments, ...result.attachments];
            checkpoint();
            break;
          }
          case "done": {
            const done = event.kind.value;
            if (done.steeredFallback) {
              // Текст пішов у running turn — наш placeholder зайвий, реальна відповідь прийде там.
              messages = messages.filter((m) => clientIdOf(m) !== clientId);
              dropLiveDraft(chatAtSend);
              streamingClientId = null;
              draftStartedAt = undefined;
              lastActivityAt = undefined;
              typer.reset();
              streamedPrefix = "";
              tools = [];
              attachments = [];
              flashInfo("Message added to running turn");
              void loadChats(true);
              break;
            }
            if (done.finalText) {
              const finalText = streamedPrefix && done.finalText.startsWith(streamedPrefix)
                ? done.finalText.slice(streamedPrefix.length)
                : done.finalText;
              const already = typer.displayed;
              if (finalText.length > already.length && finalText.startsWith(already)) {
                typer.push(finalText.slice(already.length));
              }
            }
            await view.afterDrain(signal, typer.drained(), () => {
              commitDone(done.message, done.finalText, clientId);
              requestScroll("bottom");
              streamingClientId = null;
              dropLiveDraft(chatAtSend);
              draftStartedAt = undefined;
              lastActivityAt = undefined;
              typer.reset();
              streamedPrefix = "";
              tools = [];
              attachments = [];
              void loadChats(true);
              turnSignal.doneCount += 1;
            });
            terminalSeen = true;
            break;
          }
          case "error":
            {
              const code = event.kind.value.code;
              const detail = event.kind.value.detail;
              if (code === "turn_timeout" && detail === "stale-turn-notifications") {
                error = "Codex завис — thread скинуто, історію (20 останніх повідомлень) буде відновлено на наступному turn'і. Повтори запит.";
              } else if (code === "turn_busy") {
                error = "Інший turn у цьому чаті вже активний — почекай завершення.";
              } else {
                error = detail || code;
              }
            }
            // Drop streaming placeholder on error.
            messages = messages.filter((m) => clientIdOf(m) !== clientId);
            dropLiveDraft(chatAtSend);
            streamingClientId = null;
            streamedPrefix = "";
            lastActivityAt = undefined;
            draftStartedAt = undefined;
            terminalSeen = true;
            break;
        }
        await tick();
      }
      return terminalSeen;
    }

    // Stream EOF без `done`/`error` — backend turn міг штатно завершитися у БД,
    // але terminal event до клієнта не дойшов (TTL Redis-стріму, transport
    // drop without RST, etc). Reload з БД + reset streaming state, інакше UI
    // зависає у "streaming" попри готовий assistant message.
    async function recoverSilentEof() {
      messages = messages.filter((m) => clientIdOf(m) !== clientId);
      dropLiveDraft(chatAtSend);
      streamingClientId = null;
      streamedPrefix = "";
      lastActivityAt = undefined;
      draftStartedAt = undefined;
      typer.reset();
      tools = [];
      attachments = [];
      busy = false;
      if (selected) await selectChat(selected);
    }

    try {
      const ok = await processStream(chatClient.runTurn({
        chatId: selected?.id,
        text,
        uploadIds,
        clientId
      }));
      if (!ok && !signal.aborted && selected) {
        const tailOk = await processStream(chatClient.tailTurn({
          chatId: selected.id,
          afterId: lastEventId || "0",
          ...(serverTurnId !== null ? { turnId: serverTurnId } : {})
        }));
        if (!tailOk && !signal.aborted) {
          await recoverSilentEof();
        }
      }
    } catch (exc) {
      // Mid-turn disconnect → reconnect by `serverTurnId` якщо ми його встигли
      // отримати; інакше fallback на chat-based lookup.
      if (!signal.aborted && selected) {
        try {
          const tailOk = await processStream(chatClient.tailTurn({
            chatId: selected.id,
            afterId: lastEventId || "0",
            ...(serverTurnId !== null ? { turnId: serverTurnId } : {})
          }));
          if (!tailOk && !signal.aborted) {
            await recoverSilentEof();
          }
        } catch (tailExc) {
          if (!signal.aborted) {
            error = tailExc instanceof Error ? tailExc.message : "Stream lost";
            messages = messages.filter((m) => clientIdOf(m) !== clientId);
            dropLiveDraft(chatAtSend);
            streamingClientId = null;
            streamedPrefix = "";
            lastActivityAt = undefined;
            draftStartedAt = undefined;
          }
        }
      } else if (!signal.aborted) {
        error = exc instanceof Error ? exc.message : "Turn failed";
        messages = messages.filter((m) => clientIdOf(m) !== clientId);
        dropLiveDraft(chatAtSend);
        streamingClientId = null;
        streamedPrefix = "";
        lastActivityAt = undefined;
        draftStartedAt = undefined;
      }
    } finally {
      if (!signal.aborted) {
        busy = false;
        if (chatAtSend) busyChats.delete(chatAtSend.id);
      }
    }
  }

  async function interrupt() {
    if (!selected) {
      return;
    }
    const signal = view.renew();
    loadingOlder = false;
    // Snapshot partial streamed text into committed message so user sees the
    // partial reply instead of empty hole. Same client_id key keeps DOM stable.
    const snapshot = typer.displayed;
    if (streamingClientId && snapshot) {
      const cid = streamingClientId;
      messages = messages.map((m) =>
        clientIdOf(m) === cid ? create(MessageSchema, { ...m, text: snapshot }) : m
      );
    } else if (streamingClientId) {
      const cid = streamingClientId;
      messages = messages.filter((m) => clientIdOf(m) !== cid);
    }
    streamingClientId = null;
    typer.reset();
    streamedPrefix = "";
    draftStartedAt = undefined;
    lastActivityAt = undefined;
    await chatClient.interruptTurn({ chatId: selected.id });
    if (signal.aborted) return;
    busy = false;
    busyChats.delete(selected.id);
  }

  let activityAbort: AbortController | null = null;
  const ACTIVITY_BACKOFF_INITIAL_MS = 1_000;
  const ACTIVITY_BACKOFF_MAX_MS = 30_000;

  /** Open the per-user activity stream; on drop, exp-backoff + snapshot resync. */
  async function subscribeChatActivity() {
    activityAbort?.abort();
    const ctrl = new AbortController();
    activityAbort = ctrl;
    let backoff = ACTIVITY_BACKOFF_INITIAL_MS;
    while (!ctrl.signal.aborted) {
      try {
        for await (const ev of chatClient.streamChatActivity({}, { signal: ctrl.signal })) {
          backoff = ACTIVITY_BACKOFF_INITIAL_MS;
          if (ev.kind.case === "turnStarted") busyChats.add(ev.chatId);
          else if (ev.kind.case === "turnEnded") busyChats.delete(ev.chatId);
        }
        return;
      } catch {
        if (ctrl.signal.aborted) return;
        void loadChats(true);
        await new Promise((r) => setTimeout(r, backoff));
        backoff = Math.min(backoff * 2, ACTIVITY_BACKOFF_MAX_MS);
      }
    }
  }

  onMount(() => {
    void loadChats();
    void subscribeChatActivity();
  });
</script>

<main class="flex h-dvh min-h-0">
  <ChatList {navigation} chats={chats} selectedId={selected?.id ?? null} loading={loading} busyChats={busyChats} onrefresh={loadChats} onselect={(chat) => { if (onopenchat()) void selectChat(chat); }} oncreate={(title) => { if (onopenchat()) void createChat(title); }} onrename={renameChat} ondelete={deleteChat} />

  <section class="flex min-w-0 flex-1 flex-col overflow-auto">
    {#if content}
      {@render content()}
    {:else}
    {#if error}
      <div class="flex items-center gap-2 border-b border-[#e7c9c1] bg-[#fff5f2] px-4 py-2 text-sm text-[#a33a2b]">
        <AlertTriangle size={16} />
        {error}
      </div>
    {/if}
    {#if info}
      <div class="border-b border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-1.5 text-xs text-[var(--color-text-muted)]">
        {info}
      </div>
    {/if}

    {#if loading && !selected}
      <div class="grid flex-1 place-items-center">
        <Spinner />
      </div>
    {:else}
      <MessageList chatId={selected?.id ?? null} messages={displayMessages} {scrollIntent} streamingClientId={streamingClientId} {tools} {attachments} {draftStartedAt} {lastActivityAt} idleTimeoutMs={IDLE_TIMEOUT_MS} {loadingOlder} {hasMoreOlder} onloadolder={loadOlderMessages} />
      <Composer {busy} onsend={send} oninterrupt={interrupt} />
    {/if}
    {/if}
  </section>
</main>
