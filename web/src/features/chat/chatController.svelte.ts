import type { Chat, ChatEvent } from "../../gen/codex/v1/chat_pb";
import type { Message as ChatMessage } from "../../gen/codex/v1/message_pb";
import { chatClient, uploadsClient } from "../../shared/lib/clients";
import { SpeechPlayer } from "./speechPlayer";
import { randomUuid } from "../../shared/lib/ids";
import { ChatActivity } from "./chatActivity.svelte";
import { isTelegramChat } from "./chatSource";
import { MessageQueue } from "./messageQueue.svelte";
import { ChatDirectory } from "./chatDirectory.svelte";
import { ChatHistory } from "./chatHistory.svelte";
import { ComposerDrafts, restoreMessage, type OutgoingMessage, type ReviewTargetInit } from "./drafts";
import { LiveReply } from "./liveReply.svelte";
import {
  ChatView,
  clientIdOf,
  isEmptyAssistantMessage,
  suffixAfterPrefix,
  turnErrorText,
  unshownTail,
  withSteered,
  withStoredId,
  withStoredReply,
  type LiveDraft,
  type ScrollIntent,
  type ScrollTarget
} from "./liveTurn";
import { LocalMessages, withText } from "./localMessages";
import { turnSignal } from "./turnSignal.svelte";
import { readTurn, tailRequest, type TurnPosition } from "./turnStream";

const IDLE_TIMEOUT_MS = 300_000;
const INFO_VISIBLE_MS = 3000;
const NO_CHAT_YET = 0n;
const IMAGE_MIME_PREFIX = "image/";

function messageOf(exc: unknown, fallback: string): string {
  return exc instanceof Error ? exc.message : fallback;
}

/** State and behaviour of the chat screen; the component only renders it. */
export function createChatController() {
  let selected = $state<Chat | null>(null);
  let loading = $state(false);
  let busy = $state(false);
  let error = $state("");
  let info = $state("");
  let scrollIntent = $state<ScrollIntent>({ seq: 0, target: "bottom" });

  const directory = new ChatDirectory();
  const activity = new ChatActivity(chatClient);
  const speech = new SpeechPlayer(chatClient);
  const composerDrafts = new ComposerDrafts((value) => {
    const reactive = $state(value);
    return reactive;
  });
  const view = new ChatView();
  const history = new ChatHistory();
  const live = new LiveReply();
  const local = new LocalMessages();
  // A turn left streaming in a chat the user switched away from, by chat id.
  const liveDrafts = new Map<bigint, LiveDraft>();
  const queue = new MessageQueue();
  // The server-started turn already picked up, so it is not resumed twice.
  let followedTurn: bigint | null = null;
  let pendingHistory: Promise<void> | null = null;
  let infoTimer: ReturnType<typeof setTimeout> | null = null;

  const composerDraft = $derived(composerDrafts.of(selected?.id ?? null));

  const displayMessages = $derived.by((): ChatMessage[] => {
    const streaming = live.clientId;
    const visible = history.messages.filter(
      (m) => clientIdOf(m) === streaming || !isEmptyAssistantMessage(m)
    );
    if (!streaming) return visible;
    return visible.map((m) => (clientIdOf(m) === streaming ? withText(m, live.typer.displayed) : m));
  });

  function flashInfo(message: string): void {
    info = message;
    if (infoTimer) clearTimeout(infoTimer);
    infoTimer = setTimeout(() => {
      info = "";
      infoTimer = null;
    }, INFO_VISIBLE_MS);
  }

  function requestScroll(target: ScrollTarget): void {
    scrollIntent = { seq: scrollIntent.seq + 1, target };
  }

  function checkpoint(chatId: bigint, clientId: string, at: TurnPosition, flush = false): void {
    liveDrafts.set(chatId, live.snapshot(clientId, history.messages, at, flush));
  }

  function checkpointOpenChat(): void {
    if (!selected || !live.clientId) return;
    const saved = liveDrafts.get(selected.id);
    const at = { lastEventId: saved?.lastEventId ?? "", serverTurnId: saved?.serverTurnId ?? null };
    checkpoint(selected.id, live.clientId, at, true);
  }

  // Shared by both streams (send and resume).
  function commitDone(persisted: ChatMessage | undefined, finalText: string, clientId: string) {
    if (persisted && selected && persisted.chatId !== selected.id) {
      history.dropClient(clientId);
      error = "Received a reply for a different chat";
      return;
    }
    const text = suffixAfterPrefix(live.prefix, persisted?.text || finalText, live.typer.displayed);
    history.messages = persisted
      ? withStoredReply(history.messages, clientId, withText(persisted, text))
      : history.messages.map((m) => (clientIdOf(m) === clientId ? withText(m, text) : m));
    if (persisted && changedEarly.delete(persisted.id)) messageUpdated(persisted.chatId, persisted.id);
  }

  async function loadChats(silent = false) {
    if (!silent) loading = true;
    error = "";
    try {
      const chats = await activity.sync(directory.load());
      if (!chats) return;
      directory.chats = chats;
      if (!selected && directory.first) await selectChat(directory.first);
    } catch (exc) {
      error = messageOf(exc, "Failed to load chats");
    } finally {
      loading = false;
    }
  }

  async function createChat(title: string) {
    error = "";
    try {
      await selectChat(await directory.create(title));
    } catch (exc) {
      error = messageOf(exc, "Failed to create chat");
    }
  }

  async function renameChat(chat: Chat, title: string) {
    error = "";
    try {
      const renamed = await directory.rename(chat, title);
      if (selected?.id === chat.id) selected = renamed;
    } catch (exc) {
      error = messageOf(exc, "Failed to rename chat");
    }
  }

  async function deleteChat(chat: Chat) {
    error = "";
    try {
      await directory.remove(chat);
      composerDrafts.discard(chat.id);
      if (selected?.id === chat.id) {
        selected = null;
        liveDrafts.delete(chat.id);
        await selectChat(directory.first);
      }
    } catch (exc) {
      error = messageOf(exc, "Failed to delete chat");
    }
  }

  async function setPinned(chat: Chat, pinned: boolean) {
    error = "";
    try {
      const updated = await directory.setPinned(chat, pinned);
      if (selected?.id === chat.id) selected = updated;
    } catch (exc) {
      error = messageOf(exc, "Failed to pin chat");
    }
  }

  async function setProject(chat: Chat, project: string | null, related: string[]) {
    error = "";
    try {
      const updated = await directory.setProject(chat, project, related);
      if (selected?.id === chat.id) selected = updated;
    } catch (exc) {
      error = messageOf(exc, "Failed to change the project");
    }
  }

  async function setArchived(chat: Chat, archived: boolean) {
    error = "";
    try {
      const updated = await directory.setArchived(chat, archived);
      if (selected?.id === chat.id) selected = updated;
    } catch (exc) {
      error = messageOf(exc, "Failed to archive chat");
    }
  }

  async function loadArchived() {
    try {
      await directory.loadArchived();
    } catch (exc) {
      error = messageOf(exc, "Failed to load archived chats");
    }
  }

  async function branchFrom(message: ChatMessage) {
    if (!selected || busy) return;
    error = "";
    try {
      const branch = await chatClient.forkChat({ chatId: selected.id, messageId: message.id });
      directory.adopt(branch);
      await selectChat(branch);
      flashInfo("A branch of the chat up to that message — the original stays as it was.");
    } catch (exc) {
      error = messageOf(exc, "Failed to branch the chat");
    }
  }

  // The message comes back into the composer with what was attached, so it
  // can be changed and sent again; files on disk are not rolled back.
  async function revertTo(message: ChatMessage) {
    const chat = selected;
    if (!chat || busy) return;
    error = "";
    try {
      const reverted = await chatClient.revertChat({ chatId: chat.id, messageId: message.id });
      await selectChat(chat);
      const draft = composerDrafts.of(chat.id);
      draft.text = reverted.text;
      draft.audioUploadIds = [...reverted.audioUploadIds];
      draft.pending = await Promise.all(
        reverted.uploadIds.map(async (uploadId) => {
          const presigned = await uploadsClient.getPresigned({
            target: { case: "uploadId", value: uploadId }
          });
          return {
            key: `reverted-${uploadId}`,
            name: presigned.upload?.filename ?? "",
            previewUrl: presigned.upload?.mime.startsWith(IMAGE_MIME_PREFIX) ? presigned.url : "",
            uploadId,
            status: "ready" as const
          };
        })
      );
      flashInfo("Back to before that message — edit it and send again. Files on disk are unchanged.");
    } catch (exc) {
      error = messageOf(exc, "Failed to go back");
    }
  }

  async function openChat(chat: Chat) {
    const signal = view.renew();
    history.loadingOlder = false;
    history.hasMoreOlder = false;
    selected = chat;
    followedTurn = activity.turnOf(chat.id) ?? null;
    // A Telegram chat is answered in Telegram: its turns are not streamed
    // here, and the reply shows up once it is saved.
    if (isTelegramChat(chat)) {
      await showTelegramReply(chat);
      return;
    }
    void refreshQueue(chat.id);
    const draft = liveDrafts.get(chat.id);
    if (draft) {
      history.messages = [...draft.messages];
      live.restore(draft);
      busy = true;
      requestScroll("stream");
      activity.started(chat.id);
      void resumeTurn(chat, signal, draft);
      return;
    }
    live.clientId = null;
    try {
      if (!(await history.loadLatest(chat.id, signal))) return;
      requestScroll("bottom");
      void resumeTurn(chat, signal);
    } catch (exc) {
      if (!signal.aborted) error = messageOf(exc, "Failed to load messages");
    }
  }

  // A resumed turn is replayed through a placeholder and the typewriter so it
  // looks like the original send. The stored message carries the client id of
  // that send, so the swap on `done` goes by the id given to the placeholder here.
  async function resumeTurn(chat: Chat, signal: AbortSignal, draft?: LiveDraft) {
    const clientId = draft?.clientId ?? `resume-${chat.id}-${Date.now()}`;
    const turnId = draft?.serverTurnId ?? activity.turnOf(chat.id) ?? null;
    const at: TurnPosition = {
      lastEventId: draft?.lastEventId ?? "",
      serverTurnId: draft?.serverTurnId ?? null
    };
    let shown = draft !== undefined;

    function show() {
      if (shown || signal.aborted) return;
      shown = true;
      history.append(local.placeholder(chat.id, clientId));
      live.begin(clientId);
      busy = true;
      activity.started(chat.id);
      requestScroll("stream");
    }

    // Only while the live state is still this resume's: a send started later
    // must not be wiped by a resume that ended after it.
    function release() {
      if (live.clientId !== clientId) return;
      live.clear();
      busy = false;
    }

    function finish() {
      liveDrafts.delete(chat.id);
      activity.shown(chat.id, at.serverTurnId ?? turnId);
      release();
      followServerTurn();
    }

    async function handle(event: ChatEvent): Promise<boolean> {
      const kind = event.kind;
      if (kind.case === "done") {
        await view.afterDrain(signal, live.typer.drained(), () => {
          commitDone(kind.value.message, kind.value.finalText, clientId);
          requestScroll("bottom");
          finish();
        });
        return true;
      }
      if (kind.case === "error") {
        history.dropClient(clientId);
        finish();
        return true;
      }
      if (kind.case === undefined) return false;
      show();
      live.apply(event);
      checkpoint(chat.id, clientId, at);
      return false;
    }

    try {
      const stream = chatClient.tailTurn(tailRequest(chat.id, at), { signal });
      if (await readTurn(stream, signal, at, handle)) return;
    } catch {
      // A dropped tail may have missed the terminal event.
    }
    if (signal.aborted) return;
    history.dropClient(clientId);
    release();
    void loadChats(true);
  }

  async function loadOlderMessages() {
    if (!selected) return;
    const { signal } = view;
    try {
      await history.loadOlder(selected.id, signal);
    } catch (exc) {
      if (!signal.aborted) error = messageOf(exc, "Failed to load messages");
    }
  }

  /** Switches chat without interrupting the stream left behind: it resumes on return. */
  async function selectChat(chat: Chat | null) {
    // A reply heard aloud belongs to its chat; reopening the same chat keeps it.
    if (chat?.id !== selected?.id) speech.stop();
    checkpointOpenChat();
    history.messages = [];
    error = "";
    busy = false;
    live.clear();
    if (!chat) {
      view.renew();
      selected = null;
      queue.clear();
      pendingHistory = null;
      history.loadingOlder = history.hasMoreOlder = false;
      return;
    }
    const pending = openChat(chat);
    pendingHistory = pending;
    await pending;
    if (pendingHistory === pending) pendingHistory = null;
  }

  // The reply keeps streaming inside the same Codex turn, but on screen the
  // text shown so far closes as its own message above what the user added.
  function insertSteered(chatId: bigint, text: string) {
    live.answered();
    const added = local.steered(chatId, text);
    const shown = live.closeShownText();
    const shownSoFar = shown.trim() ? local.partial(chatId, shown) : null;
    history.messages = withSteered(history.messages, live.clientId, added, shownSoFar);
    checkpointOpenChat();
    requestScroll("stream");
  }

  // While a turn runs, plain text is added to it. Files cannot join a turn,
  // and text Codex does not take while still busy waits in the queue; the
  // running reply is never stopped for it. A refused steer with nothing
  // running means the turn ended meanwhile: a new one simply starts.
  /** True when nothing is left to send as a new turn. */
  async function settledWithRunningTurn(
    chat: Chat,
    message: OutgoingMessage,
    signal: AbortSignal
  ): Promise<boolean> {
    if (message.imageIds.length > 0 || message.audioIds.length > 0) {
      await queueMessage(message);
      return true;
    }
    const steer = await chatClient.steerTurn({ chatId: chat.id, text: message.text }).catch(() => null);
    if (signal.aborted) return true;
    if (steer?.accepted) {
      insertSteered(chat.id, message.text);
      return true;
    }
    if (steer?.queued) {
      flashInfo("Codex is busy — message queued");
      if (selected?.id === chat.id) await refreshQueue(chat.id);
      return true;
    }
    flashInfo("Turn finished — message sent as new turn");
    return false;
  }

  async function send(message: OutgoingMessage) {
    const previous = view.signal;
    if (pendingHistory) await pendingHistory;
    if (previous.aborted) return;
    const uploadIds = [...message.imageIds, ...message.audioIds];
    if (busy && message.review) {
      error = "Wait for the reply to finish before starting a review";
      return;
    }
    if (
      busy &&
      selected &&
      (await settledWithRunningTurn(selected, message, previous))
    ) {
      return;
    }
    const signal = view.renew();
    history.loadingOlder = false;
    busy = true;
    const chatAtSend = selected;
    if (chatAtSend) activity.started(chatAtSend.id);
    error = "";
    const clientId = randomUuid();
    const chatId = selected?.id ?? NO_CHAT_YET;
    live.begin(clientId);
    const sent = local.outgoing(chatId, message);
    history.append(sent, local.placeholder(chatId, clientId));
    requestScroll("stream");
    const at: TurnPosition = { lastEventId: "", serverTurnId: null };

    function abandon() {
      history.dropClient(clientId);
      if (chatAtSend) liveDrafts.delete(chatAtSend.id);
      live.clear();
    }

    async function handle(event: ChatEvent): Promise<boolean> {
      live.apply(event);
      const kind = event.kind;
      if (kind.case === "turnStarted" && kind.value.userMessageId > 0n) {
        history.messages = withStoredId(history.messages, sent.id, kind.value.userMessageId);
      }
      if (kind.case === "turnStarted" && message.audioIds.length > 0) speech.listen(kind.value.turnId);
      if (kind.case === "error") {
        error = turnErrorText(kind.value.code, kind.value.detail);
        abandon();
        return true;
      }
      if (kind.case !== "done") {
        if (kind.case !== undefined && chatAtSend) checkpoint(chatAtSend.id, clientId, at);
        return false;
      }
      const done = kind.value;
      if (done.steeredFallback || done.queued) {
        // The text went into the running turn, or waits behind it.
        abandon();
        flashInfo(done.queued ? "Codex is busy — message queued" : "Message added to running turn");
        if (done.queued && chatAtSend && selected?.id === chatAtSend.id) void refreshQueue(chatAtSend.id);
        void loadChats(true);
        return false;
      }
      live.typer.push(unshownTail(live.prefix, done.finalText, live.typer.displayed));
      await view.afterDrain(signal, live.typer.drained(), () => {
        commitDone(done.message, done.finalText, clientId);
        requestScroll("bottom");
        if (chatAtSend) liveDrafts.delete(chatAtSend.id);
        live.clear();
        void loadChats(true);
        turnSignal.doneCount += 1;
        // The stored request carries the review's name in place of the placeholder.
        if (message.review && selected) void selectChat(selected);
      });
      return true;
    }

    const tail = () =>
      readTurn(
        chatClient.tailTurn(tailRequest(selected?.id ?? NO_CHAT_YET, at)),
        signal,
        at,
        handle
      );

    // The stream ended with neither `done` nor `error`: the turn may have
    // finished in the database while its last event never arrived. Reloading
    // from there beats a screen stuck in "streaming" next to a ready reply.
    async function recoverSilentEof() {
      abandon();
      busy = false;
      if (selected) await selectChat(selected);
    }

    try {
      const ended = await readTurn(
        chatClient.runTurn({
          chatId: selected?.id,
          text: message.text,
          uploadIds,
          clientId,
          review: message.review
        }),
        signal,
        at,
        handle
      );
      if (!ended && !signal.aborted && selected && !(await tail()) && !signal.aborted) {
        await recoverSilentEof();
      }
    } catch (exc) {
      // A drop mid-turn: pick the stream up again, by turn id when it is known.
      if (!signal.aborted && selected) {
        try {
          if (!(await tail()) && !signal.aborted) await recoverSilentEof();
        } catch (tailExc) {
          if (!signal.aborted) {
            error = messageOf(tailExc, "Stream lost");
            abandon();
          }
        }
      } else if (!signal.aborted) {
        error = messageOf(exc, "Turn failed");
        abandon();
      }
    } finally {
      if (!signal.aborted) {
        busy = false;
        if (chatAtSend) activity.shown(chatAtSend.id, at.serverTurnId);
        followServerTurn();
      }
    }
  }

  function turnChanged(chatId: bigint) {
    if (selected?.id !== chatId) return;
    if (isTelegramChat(selected)) {
      void showTelegramReply(selected);
      return;
    }
    void refreshQueue(chatId);
    followServerTurn();
  }

  // Messages the server changed before the reply they belong to was on
  // screen, such as a spoken reply ready while the text is still typing.
  const changedEarly = new Set<bigint>();

  function messageUpdated(chatId: bigint, messageId: bigint) {
    if (selected?.id !== chatId) return;
    if (!history.shows(messageId)) {
      changedEarly.add(messageId);
      return;
    }
    const { signal } = view;
    history.reload(chatId, messageId, signal).catch((exc: unknown) => {
      if (!signal.aborted) error = messageOf(exc, "Failed to load messages");
    });
  }

  // A turn the server started by itself (a queued message, another tab) is
  // shown like one resumed after a reload.
  function followServerTurn() {
    const chat = selected;
    if (!chat || busy) return;
    const turn = activity.turnOf(chat.id);
    if (turn === undefined || turn === followedTurn) return;
    followedTurn = turn;
    void showServerTurn(chat);
  }

  async function showServerTurn(chat: Chat) {
    const { signal } = view;
    try {
      if (!(await history.loadLatest(chat.id, signal)) || busy) return;
      requestScroll("bottom");
      await resumeTurn(chat, signal);
    } catch (exc) {
      if (!signal.aborted) error = messageOf(exc, "Failed to load messages");
    }
  }

  async function showTelegramReply(chat: Chat) {
    const { signal } = view;
    try {
      if (await history.loadLatest(chat.id, signal)) requestScroll("bottom");
    } catch (exc) {
      if (!signal.aborted) error = messageOf(exc, "Failed to load messages");
    }
  }

  async function refreshQueue(chatId: bigint) {
    try {
      await queue.load(chatId);
    } catch (exc) {
      error = messageOf(exc, "Failed to load queued messages");
    }
  }

  /** Lines the message up behind the running reply instead of adding to it. */
  async function queueMessage(message: OutgoingMessage) {
    const chat = selected;
    if (!chat) return send(message);
    error = "";
    try {
      await queue.add(chat.id, message.text, [...message.imageIds, ...message.audioIds]);
    } catch (exc) {
      error = messageOf(exc, "Failed to queue the message");
      restoreMessage(composerDrafts.of(chat.id), message);
      return;
    }
    if (selected?.id === chat.id) await refreshQueue(chat.id);
  }

  async function removeQueued(id: bigint) {
    if (!selected) return;
    try {
      await queue.remove(selected.id, id);
    } catch (exc) {
      error = messageOf(exc, "Failed to remove the queued message");
    }
  }

  async function sendQueued() {
    if (!selected) return;
    error = "";
    try {
      if (!(await queue.sendNext(selected.id))) flashInfo("Nothing was sent — the chat is busy");
    } catch (exc) {
      error = messageOf(exc, "Failed to send the queued message");
    }
  }

  async function interrupt() {
    if (!selected) return;
    speech.stop();
    const signal = view.renew();
    history.loadingOlder = false;
    // What has been typed out so far stays as the reply instead of a hole.
    const shown = live.typer.displayed;
    const clientId = live.clientId;
    if (clientId && shown) {
      history.messages = history.messages.map((m) =>
        clientIdOf(m) === clientId ? withText(m, shown) : m
      );
    } else if (clientId) {
      history.dropClient(clientId);
    }
    live.clear();
    await chatClient.interruptTurn({ chatId: selected.id });
    if (signal.aborted) return;
    busy = false;
    activity.shown(selected.id, null);
  }

  function start() {
    void loadChats();
    void activity.follow(() => void loadChats(true), turnChanged, messageUpdated);
  }

  function dispose() {
    if (infoTimer) clearTimeout(infoTimer);
    view.dispose();
    activity.stop();
    speech.stop();
  }

  return {
    get chats() {
      return directory.chats;
    },
    get selected() {
      return selected;
    },
    get messages() {
      return displayMessages;
    },
    get streamingClientId() {
      return live.clientId;
    },
    get tools() {
      return live.tools;
    },
    get attachments() {
      return live.attachments;
    },
    get progress() {
      return live.progress;
    },
    get loading() {
      return loading;
    },
    get busy() {
      return busy;
    },
    get error() {
      return error;
    },
    get info() {
      return info;
    },
    get draftStartedAt() {
      return live.startedAt;
    },
    get lastActivityAt() {
      return live.lastActivityAt;
    },
    get loadingOlder() {
      return history.loadingOlder;
    },
    get hasMoreOlder() {
      return history.hasMoreOlder;
    },
    get scrollIntent() {
      return scrollIntent;
    },
    get composerDraft() {
      return composerDraft;
    },
    get queued() {
      return queue.items;
    },
    get archived() {
      return directory.archived;
    },
    searchChats: (query: string) => directory.search(query),
    busyChats: activity.busy,
    idleTimeoutMs: IDLE_TIMEOUT_MS,
    start,
    dispose,
    loadChats,
    selectChat,
    createChat,
    renameChat,
    deleteChat,
    setPinned,
    setProject,
    setArchived,
    loadArchived,
    branchFrom,
    revertTo,
    loadOlderMessages,
    send,
    startReview: (review: ReviewTargetInit) => send({ text: "", imageIds: [], audioIds: [], review }),
    interrupt,
    queueMessage,
    removeQueued,
    sendQueued
  };
}

export type ChatController = ReturnType<typeof createChatController>;
