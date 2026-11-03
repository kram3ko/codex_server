const assert = require("node:assert/strict");
const { registerHooks } = require("node:module");
const path = require("node:path");
const { test } = require("node:test");
const { pathToFileURL } = require("node:url");

registerHooks({
  resolve(specifier, context, next) {
    return next(specifier.startsWith(".") && !path.extname(specifier)
      ? `${specifier}.ts` : specifier, context);
  },
});

const setTimeoutOriginal = globalThis.setTimeout;
globalThis.setTimeout = (fn, delay, ...args) => {
  const timer = setTimeoutOriginal(fn, delay, ...args);
  return delay >= 60_000 ? timer.unref() : timer;
};

let scenario = 0;
async function setup(t, handler) {
  globalThis.window = new EventTarget();
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    const method = String(url).split("/").at(-1);
    calls.push(method);
    const body = await handler(method);
    return Response.json(body ?? { code: "unauthenticated", message: "invalid session" },
      { status: body ? 200 : 401 });
  });
  const moduleUrl = pathToFileURL(path.resolve(__dirname, "../src/features/auth/auth.ts"));
  const { auth } = await import(`${moduleUrl}?scenario=${++scenario}`);
  return { auth, calls };
}

test("missing session and wrong password return; subsequent login succeeds", { timeout: 2000 }, async (t) => {
  let allowLogin = false;
  const { auth, calls } = await setup(t, async (method) =>
    method === "Login" && allowLogin ? { expiresIn: "86400" } : null);
  assert.equal(await auth.refresh(), false);
  await assert.rejects(auth.login("user@example.com", "wrong"), /invalid session/);
  assert.equal(auth.signedIn, false);
  allowLogin = true;
  await auth.login("user@example.com", "correct");
  assert.equal(auth.signedIn, true);
  assert.deepEqual(calls, ["Refresh", "Login", "Login"]);
});

test("initial refresh finishes before login starts", { timeout: 2000 }, async (t) => {
  let finishRefresh, startRefresh;
  const pending = new Promise((resolve) => { finishRefresh = resolve; });
  const started = new Promise((resolve) => { startRefresh = resolve; });
  const { auth, calls } = await setup(t, async (method) => {
    if (method === "Refresh") { startRefresh(); await pending; return null; }
    return { expiresIn: "86400" };
  });
  await started;
  const login = auth.login("user@example.com", "password");
  await new Promise(setImmediate);
  assert.deepEqual(calls, ["Refresh"]);
  finishRefresh();
  await login;
  assert.deepEqual(calls, ["Refresh", "Login"]);
  assert.equal(auth.signedIn, true);
});

test("protected requests refresh once and retry", { timeout: 2000 }, async (t) => {
  let attempts = 0;
  const { auth, calls } = await setup(t, async (method) => {
    if (method === "ListChats") return ++attempts === 1 ? null : { chats: [] };
    return { expiresIn: "86400" };
  });
  await auth.refresh();
  const { createClient } = await import("@connectrpc/connect");
  const { ChatService } = await import("../src/gen/codex/v1/chat_pb.ts");
  const { transport } = await import("../src/shared/lib/transport.ts");
  assert.deepEqual((await createClient(ChatService, transport).listChats({})).chats, []);
  assert.deepEqual(calls, ["Refresh", "ListChats", "Refresh", "ListChats"]);
});
