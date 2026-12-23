const assert = require("node:assert/strict");
const { test } = require("node:test");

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
