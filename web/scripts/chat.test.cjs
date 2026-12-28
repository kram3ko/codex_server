const assert = require("node:assert/strict");
const { test } = require("node:test");

test("late chat snapshots cannot revive a finished turn or erase a new one", async () => {
  const { ChatActivity } = await import("../src/features/chat/chatActivity.svelte.ts");
  const activity = new ChatActivity({
    async *streamChatActivity() {
      yield { chatId: 23n, kind: { case: "turnEnded", value: { turnId: 10n } } };
      yield { chatId: 30n, kind: { case: "turnStarted", value: { turnId: 12n } } };
    }
  });
  const old = [{ id: 23n, activeTurnId: 10n }, { id: 30n }, { id: 42n, activeTurnId: 11n }];
  await activity.sync(Promise.resolve(old.slice(0, 1)));
  const response = Promise.withResolvers();
  const pending = activity.sync(response.promise);
  const events = activity.follow(
    assert.fail,
    (id) => {
      if (id === 30n) response.resolve(old);
    },
    assert.fail
  );
  await pending;
  activity.shown(30n, 9n);
  assert.equal(activity.busy.has(23n), false);
  assert.equal(activity.turnOf(30n), 12n);
  assert.equal(activity.busy.has(42n), true);
  activity.stop();
  await events;
});

test("a message changed later is told without touching the chat's turn", async () => {
  const { ChatActivity } = await import("../src/features/chat/chatActivity.svelte.ts");
  const activity = new ChatActivity({
    async *streamChatActivity() {
      yield { chatId: 7n, kind: { case: "turnStarted", value: { turnId: 3n } } };
      yield { chatId: 7n, kind: { case: "messageChanged", value: { messageId: 91n } } };
    }
  });
  const updated = [];
  await activity.follow(
    assert.fail,
    () => {},
    (chatId, messageId) => {
      updated.push([chatId, messageId]);
      activity.stop();
    }
  );
  assert.deepEqual(updated, [[7n, 91n]]);
  assert.equal(activity.turnOf(7n), 3n);
});

test("activity reconnects and refreshes once the new stream listens", { timeout: 4000 }, async () => {
  const { ChatActivity } = await import("../src/features/chat/chatActivity.svelte.ts");
  let connections = 0;
  let refreshes = 0;
  const activity = new ChatActivity({
    async *streamChatActivity() {
      if (++connections === 1) return;
      yield { chatId: 0n, kind: { case: "ready", value: {} } };
      yield { chatId: 23n, kind: { case: "turnEnded", value: { turnId: 10n } } };
    }
  });
  await activity.follow(() => refreshes++, () => activity.stop(), assert.fail);
  assert.equal(connections, 2);
  assert.equal(refreshes, 1);
});

test("switching chats while typing discards old completions, even on return", async () => {
  const { ChatView } = await import("../src/features/chat/liveTurn.ts");
  const view = new ChatView();
  const visible = [];
  const a = Promise.withResolvers();
  const b = Promise.withResolvers();
  const finishA = view.afterDrain(view.renew(), a.promise, () => visible.push("old A"));
  a.resolve(); // flush on switch, before the previous continuation can run
  const finishB = view.afterDrain(view.renew(), b.promise, () => visible.push("B"));
  await finishA;
  assert.deepEqual(visible, []);

  const returned = view.renew();
  b.resolve();
  await finishB;
  await view.afterDrain(returned, Promise.resolve(), () => visible.push("current A"));
  assert.deepEqual(visible, ["current A"]);
});

test("an upload that finishes after a chat switch stays in the chat it was started in", async () => {
  const { ComposerDrafts, addPending, settlePending, isSendable, takeMessage } =
    await import("../src/features/chat/drafts.ts");
  const drafts = new ComposerDrafts();
  const first = drafts.of(1n);
  first.text = "for the first chat";
  addPending(first, { key: "k", name: "a.pdf", previewUrl: "", status: "uploading" });
  assert.equal(isSendable(first), false);

  const second = drafts.of(2n);
  settlePending(first, "k", { uploadId: 7n });
  assert.deepEqual(second, { text: "", pending: [], audioUploadIds: [] });
  assert.equal(drafts.of(1n), first);

  assert.deepEqual(takeMessage(first, [9n]), {
    text: "for the first chat",
    imageIds: [7n],
    audioIds: [9n]
  });
  assert.equal(isSendable(first), false);
});

test("a failed upload is left out of the message, and a new chat has its own draft", async () => {
  const { ComposerDrafts, addPending, settlePending, takeMessage } =
    await import("../src/features/chat/drafts.ts");
  const drafts = new ComposerDrafts();
  const unsaved = drafts.of(null);
  addPending(unsaved, { key: "k", name: "a.png", previewUrl: "", status: "uploading" });
  settlePending(unsaved, "k", { error: "too large" });
  unsaved.text = " hello ";
  assert.notEqual(drafts.of(1n), unsaved);
  assert.deepEqual(takeMessage(unsaved), { text: "hello", imageIds: [], audioIds: [] });
});

test("a draft is still uploading until every file has settled", async () => {
  const { ComposerDrafts, addPending, settlePending, isUploading } =
    await import("../src/features/chat/drafts.ts");
  const draft = new ComposerDrafts().of(1n);
  addPending(draft, { key: "a", name: "a.pdf", previewUrl: "", status: "uploading" });
  addPending(draft, { key: "b", name: "b.pdf", previewUrl: "", status: "uploading" });
  settlePending(draft, "a", { uploadId: 1n });
  assert.equal(isUploading(draft), true);
  settlePending(draft, "b", { error: "too large" });
  assert.equal(isUploading(draft), false);
});

const ASSISTANT = 2;
const reply = (id, text, meta) => ({ id, role: ASSISTANT, text, meta });

test("a reply that carries only a file is not an empty reply", async () => {
  const { isEmptyAssistantMessage } = await import("../src/features/chat/liveTurn.ts");
  assert.equal(isEmptyAssistantMessage(reply(1n, " ", {})), true);
  assert.equal(isEmptyAssistantMessage(reply(1n, "", { upload_ids: [5] })), false);
});

test("the stored reply takes the place of its placeholder", async () => {
  const { withStoredReply } = await import("../src/features/chat/liveTurn.ts");
  const question = { id: 1n, role: 1, text: "hi", meta: {} };
  const placeholder = reply(-1n, "", { client_id: "c" });
  const stored = reply(7n, "hello", { client_id: "c" });
  const fileOnly = reply(7n, "", { client_id: "c", upload_ids: [5] });
  const nothing = reply(7n, "", { client_id: "c" });

  assert.deepEqual(withStoredReply([question, placeholder], "c", stored), [question, stored]);
  assert.deepEqual(withStoredReply([question, placeholder], "c", fileOnly), [question, fileOnly]);
  assert.deepEqual(withStoredReply([question, placeholder], "c", nothing), [question]);
  assert.deepEqual(withStoredReply([question], "c", stored), [question, stored]);
  assert.deepEqual(withStoredReply([question, stored], "other", stored), [question, stored]);
});

test("what is added to a running turn goes above the reply still streaming", async () => {
  const { withSteered } = await import("../src/features/chat/liveTurn.ts");
  const question = { id: 1n, role: 1, text: "hi", meta: {} };
  const streaming = reply(-1n, "", { client_id: "c" });
  const added = { id: 2n, role: 1, text: "and also", meta: { steered: true } };
  const shownSoFar = reply(-2n, "so far", { partial: true });

  assert.deepEqual(withSteered([question, streaming], "c", added, shownSoFar), [
    question,
    shownSoFar,
    added,
    streaming
  ]);
  assert.deepEqual(withSteered([question, streaming], "c", added, null), [
    question,
    added,
    streaming
  ]);
  assert.deepEqual(withSteered([question], null, added, shownSoFar), [question, added]);
});

test("only the part of the final text not yet typed out is added", async () => {
  const { unshownTail } = await import("../src/features/chat/liveTurn.ts");
  assert.equal(unshownTail("", "hello world", "hello"), " world");
  assert.equal(unshownTail("first. ", "first. second", "sec"), "ond");
  assert.equal(unshownTail("", "hello", "hello"), "");
  assert.equal(unshownTail("", "rewritten", "hello"), "");
  assert.equal(unshownTail("", "", "hello"), "");
});

test("a turn is read until its end, and its position is kept for picking it up again", async () => {
  const { readTurn, tailRequest } = await import("../src/features/chat/turnStream.ts");
  const event = (eventId, kind, value = {}) => ({ eventId, kind: { case: kind, value } });
  async function* stream(events) {
    yield* events;
  }
  const live = new AbortController().signal;
  const at = { lastEventId: "", serverTurnId: null };
  assert.deepEqual(tailRequest(3n, at), { chatId: 3n, afterId: "0" });

  const seen = [];
  const ended = await readTurn(
    stream([
      event("1-0", "turnStarted", { turnId: 42n }),
      event("2-0", "token", { delta: "a" }),
      event("3-0", "done"),
      event("4-0", "token", { delta: "late" })
    ]),
    live,
    at,
    (e) => {
      seen.push(e.kind.case);
      return e.kind.case === "done";
    }
  );
  assert.equal(ended, true);
  assert.deepEqual(seen, ["turnStarted", "token", "done"]);
  assert.deepEqual(tailRequest(3n, at), { chatId: 3n, afterId: "3-0", turnId: 42n });

  const cutShort = await readTurn(stream([event("5-0", "token", { delta: "b" })]), live, at, () => false);
  assert.equal(cutShort, false);
  assert.equal(at.lastEventId, "5-0");

  const left = new AbortController();
  left.abort();
  const unread = [];
  assert.equal(
    await readTurn(stream([event("6-0", "token")]), left.signal, at, (e) => unread.push(e) > 0),
    false
  );
  assert.deepEqual(unread, []);
  assert.equal(at.lastEventId, "5-0");
});

test("a tool result closes the oldest open call of that tool", async () => {
  const { withToolCall, withToolResult } = await import("../src/features/chat/toolEvent.ts");
  let tools = withToolCall(withToolCall([], "shell", { command: "ls" }), "shell", { command: "pwd" });
  tools = withToolResult(tools, { name: "shell", text: "ok" });
  assert.deepEqual(tools.map((tool) => tool.status), ["done", "running"]);
  tools = withToolResult(tools, { name: "shell", text: "", error: { message: "boom" } });
  assert.deepEqual(tools.map((tool) => tool.status), ["done", "error"]);
  tools = withToolResult(tools, { name: "show_image", text: "shown" });
  assert.deepEqual(tools.at(-1).name, "show_image");
  assert.equal(tools.length, 3);
});

test("a turn error is shown in words the user can act on", async () => {
  const { turnErrorText } = await import("../src/features/chat/liveTurn.ts");
  assert.match(turnErrorText("turn_busy", "anything"), /вже активний/);
  assert.match(turnErrorText("turn_timeout", "stale-turn-notifications"), /завис/);
  assert.equal(turnErrorText("turn_timeout", "slow"), "slow");
  assert.equal(turnErrorText("internal", undefined), "internal");
});

test("pinned chats lead, the rest are grouped by the local day of their last message", async () => {
  const { groupChats } = await import("../src/features/chat/chatGroups.ts");
  const now = new Date(2026, 11, 23, 15, 0);
  const at = (...parts) => ({ seconds: BigInt(Math.floor(new Date(...parts).getTime() / 1000)) });
  const chats = [
    { id: 1n, lastMsgAt: at(2026, 11, 23, 0, 5) },
    { id: 2n, lastMsgAt: at(2026, 11, 22, 23, 59) },
    { id: 3n, lastMsgAt: at(2026, 11, 17, 9, 0) },
    { id: 4n, createdAt: at(2026, 10, 1, 9, 0) },
    { id: 5n },
    { id: 6n, lastMsgAt: at(2026, 11, 23, 9, 0), pinnedAt: at(2026, 11, 1, 9, 0) }
  ];
  assert.deepEqual(
    groupChats(chats, now).map((group) => [group.label, group.chats.map((chat) => chat.id)]),
    [
      ["Pinned", [6n]],
      ["Today", [1n]],
      ["Yesterday", [2n]],
      ["Previous 7 days", [3n]],
      ["Earlier", [4n, 5n]]
    ]
  );
});

test("live progress keeps a command's output tail and starts over for the next command", async () => {
  const { NO_PROGRESS, OUTPUT_TAIL_CHARS, withProgress, hasProgress, changedFileCount } =
    await import("../src/features/chat/liveProgress.ts");
  let progress = withProgress(NO_PROGRESS, { case: "reasoning", value: { delta: "Comparing" } });
  const out = (delta, commandId = "exec-1") => ({ case: "output", value: { delta, commandId } });
  progress = withProgress(progress, out("x".repeat(OUTPUT_TAIL_CHARS)));
  progress = withProgress(progress, out("end"));
  assert.equal(progress.output.length, OUTPUT_TAIL_CHARS);
  assert.ok(progress.output.endsWith("end"));
  assert.equal(progress.reasoning, "Comparing");

  progress = withProgress(progress, { case: "toolCall", value: { name: "shell" } });
  assert.ok(progress.output.endsWith("end"));
  progress = withProgress(progress, out("next\n", "exec-2"));
  assert.equal(progress.output, "next\n");
  assert.equal(withProgress(progress, { case: "token", value: { delta: "hi" } }), progress);
  assert.equal(hasProgress(NO_PROGRESS), false);

  const diff = "diff --git a/x b/x\n+one\ndiff --git a/y b/y\n-two\n";
  progress = withProgress(progress, { case: "diff", value: { diff, truncated: false } });
  assert.equal(changedFileCount(progress.diff), 2);
});

test("a review reply splits into a summary and findings, anything else stays as written", async () => {
  const { parseReview, isReviewRequest } = await import("../src/features/chat/reviewReport.ts");
  const text = [
    "The patch leaks a password.",
    "",
    "Full review comments:",
    "",
    "- [P1] Remove the hardcoded password — /tmp/rv/m.py:7-7",
    "  The module stores a plaintext password.",
    "  Rotate it.",
    "",
    "- [P2] Handle empty inputs in avg — /tmp/rv/m.py:5-5",
    "  `avg([])` divides by zero."
  ].join("\n");
  assert.deepEqual(parseReview(text), {
    summary: "The patch leaks a password.",
    findings: [
      {
        priority: 1,
        title: "Remove the hardcoded password",
        location: "/tmp/rv/m.py:7-7",
        body: "The module stores a plaintext password.\nRotate it."
      },
      { priority: 2, title: "Handle empty inputs in avg", location: "/tmp/rv/m.py:5-5", body: "`avg([])` divides by zero." }
    ]
  });
  assert.equal(parseReview("Looks good, nothing to fix."), null);
  assert.equal(isReviewRequest({ review: { kind: "commit" } }), true);
  assert.equal(isReviewRequest({ upload_ids: [1] }), false);
  assert.equal(isReviewRequest(undefined), false);
});

test("a question from the agent waits until answered, and answers read back in order", async () => {
  const { NO_PROGRESS, withProgress, hasProgress } = await import("../src/features/chat/liveProgress.ts");
  const { answerText } = await import("../src/features/chat/questionAnswer.ts");
  const questions = [{ title: "Red or blue?", options: ["Red", "Blue"] }];
  const progress = withProgress(NO_PROGRESS, { case: "question", value: { questions } });
  assert.deepEqual(progress.questions, questions);
  assert.equal(hasProgress(progress), false);

  assert.equal(answerText(questions, ["Blue"]), "Blue");
  const two = [...questions, { title: "Which size?", options: [] }];
  assert.equal(answerText(two, ["Blue", "Large"]), "Red or blue?\nBlue\n\nWhich size?\nLarge");
});

test("call subtitles grow a speaker's line, settle it whole, and keep the last few", async () => {
  const { addPiece, SHOWN_LINES } = await import("../src/features/chat/callTranscript.ts");
  let lines = addPiece([], "you", "Run ", false);
  lines = addPiece(lines, "you", "the", false);
  assert.deepEqual(lines, [{ speaker: "you", text: "Run the", done: false }]);
  lines = addPiece(lines, "you", "Run the tests", true);
  lines = addPiece(lines, "codex", " Sure", false);
  assert.deepEqual(lines, [
    { speaker: "you", text: "Run the tests", done: true },
    { speaker: "codex", text: " Sure", done: false },
  ]);
  for (let i = 0; i < SHOWN_LINES + 2; i += 1) lines = addPiece(lines, "codex", `line ${i}`, true);
  assert.equal(lines.length, SHOWN_LINES);
  assert.equal(lines.at(-1).text, `line ${SHOWN_LINES + 1}`);
});

test("a speaker's line settles in place even when the other side spoke meanwhile", async () => {
  const { addPiece } = await import("../src/features/chat/callTranscript.ts");
  let lines = addPiece([], "you", "Hello", false);
  lines = addPiece(lines, "codex", "Hi", true);
  lines = addPiece(lines, "you", "Hello Codex", true);
  assert.deepEqual(lines.map((line) => line.text), ["Hello Codex", "Hi"]);
});

test("a project search puts the closest names first and forgives separators and gaps", async () => {
  const { rankProjects } = await import("../src/features/chat/projectSearch.ts");
  const names = ["CashFlow", "call_center_panel_backend", "call_center_panel_frontend", "checker-frontend", "checker-backend"];

  assert.deepEqual(rankProjects(names, "checker front", []), ["checker-frontend"]);
  assert.deepEqual(rankProjects(names, "фронт", []).slice(0, 2).sort(), ["call_center_panel_frontend", "checker-frontend"]);
  assert.equal(rankProjects(names, "cashflow", [])[0], "CashFlow");
  assert.equal(rankProjects(names, "cpb", [])[0], "call_center_panel_backend");
  assert.deepEqual(rankProjects(names, "zzz", []), []);
});

test("with no search the chat's own projects come first", async () => {
  const { rankProjects } = await import("../src/features/chat/projectSearch.ts");

  assert.deepEqual(rankProjects(["a", "b", "c"], "  ", ["c", "b"]), ["c", "b", "a"]);
});

test("a message that could not be queued goes back to its own draft with its attachments", async () => {
  const { ComposerDrafts, restoreMessage } = await import("../src/features/chat/drafts.ts");
  const drafts = new ComposerDrafts();
  const own = drafts.of(1n);
  const other = drafts.of(2n);
  other.text = "typed in the other chat";

  restoreMessage(own, { text: "check this", imageIds: [7n], audioIds: [9n] });

  assert.equal(own.text, "check this");
  assert.deepEqual(own.pending.map((item) => [item.uploadId, item.status]), [[7n, "ready"]]);
  assert.deepEqual(own.audioUploadIds, [9n]);
  assert.equal(other.text, "typed in the other chat");
});

test("a sent message takes its stored id so it can be edited or branched at once", async () => {
  const { withStoredId } = await import("../src/features/chat/liveTurn.ts");
  const rows = [{ id: 5n, text: "old" }, { id: -1n, text: "just sent" }];

  assert.deepEqual(withStoredId(rows, -1n, 12n).map((m) => m.id), [5n, 12n]);
});

test("the limit notice says when Codex is back and how long is left", async () => {
  const { limitClock, limitLeft } = await import("../src/features/chat/limitTime.ts");
  const now = new Date(2026, 11, 28, 21, 11, 30);

  assert.equal(limitClock(new Date(2026, 11, 28, 22, 23), now), "22:23");
  assert.equal(limitClock(new Date(2026, 11, 29, 9, 5), now), "Tue 09:05");
  assert.equal(limitLeft(new Date(2026, 11, 28, 22, 23), now), "1 h 12 min");
  assert.equal(limitLeft(new Date(2026, 11, 28, 21, 12), now), "1 min");
  assert.equal(limitLeft(new Date(2026, 11, 31, 0, 11, 30), now), "2 d 3 h");
});

test("Codex notices read from a message and from the live stream look the same", async () => {
  const { noticesFrom, noticeLabel } = await import("../src/features/chat/notices.ts");
  const { NO_PROGRESS, withProgress, hasProgress } = await import("../src/features/chat/liveProgress.ts");
  const stored = noticesFrom([
    { kind: "compacted", text: "" },
    { kind: "rerouted", text: "gpt-5.5 → gpt-5.5-mini" },
    { kind: "warning", text: "Sandbox is off" },
    { text: "no kind" }
  ]);
  assert.deepEqual(stored.map(noticeLabel), [
    "Context compacted",
    "Model switched: gpt-5.5 → gpt-5.5-mini",
    "Sandbox is off"
  ]);
  assert.deepEqual(noticesFrom(undefined), []);

  const live = withProgress(NO_PROGRESS, { case: "notice", value: { kind: "compacted", text: "" } });
  assert.deepEqual(live.notices, [{ kind: "compacted", text: "" }]);
  assert.equal(hasProgress(live), true);
});

test("reset credits read as a count the user can act on", async () => {
  const { creditsLabel } = await import("../src/features/chat/limitTime.ts");
  assert.equal(creditsLabel(1), "1 reset credit");
  assert.equal(creditsLabel(3), "3 reset credits");
});

test("a Codex account reads as who it is", async () => {
  const { accountLine, sidecarTitle } = await import("../src/features/admin/codexAccounts.ts");
  const out = { sidecar: "guest", signedIn: false, reachable: true };
  const me = { sidecar: "guest", signedIn: true, reachable: true, email: "me@example.com", plan: "plus" };
  assert.equal(sidecarTitle("admin"), "Admin Codex");
  assert.equal(accountLine(me), "me@example.com · plus");
  assert.equal(accountLine(out), "Signed out");
  assert.equal(accountLine({ ...out, reachable: false }), "Not reachable");
});

test("a chat without a title is named by where it lives", async () => {
  const { chatName } = await import("../src/features/chat/chatName.ts");
  assert.equal(chatName({ id: 4n }, false), "Chat #4");
  assert.equal(chatName({ id: 2n, tgChatId: 777n }, true), "Telegram");
  assert.equal(chatName({ id: 8n, tgChatId: -100n }, true), "Telegram group");
  assert.equal(chatName({ id: 15n, tgChatId: -100n, tgTopicId: 211n }, true), "Telegram · topic 211");
  assert.equal(chatName({ id: 15n, title: "Ops" }, true), "Ops");
});

test("audio for the transcription socket is mono 16-bit, in frames of 100 ms", async () => {
  const { toPcm16, frames, PCM_FRAME_SAMPLES } = await import("../src/features/chat/pcm.ts");
  const pcm = toPcm16([new Float32Array([1, -1, 0.5, 2]), new Float32Array([1, -1, -0.5, 2])]);
  assert.deepEqual(Array.from(pcm), [32767, -32768, 0, 32767]);
  const chunks = frames(new Int16Array(PCM_FRAME_SAMPLES * 2 + 10));
  assert.deepEqual(chunks.map((chunk) => chunk.byteLength), [3200, 3200, 20]);
});
