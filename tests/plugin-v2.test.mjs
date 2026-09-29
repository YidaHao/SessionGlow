import assert from "node:assert/strict";
import { createServer } from "node:http";
import { setTimeout as delay } from "node:timers/promises";
import test from "node:test";
import plugin from "../plugin/sessionglow.mjs";

test("v2 subscription: new sessions, lifecycle, forms, isolation and cleanup", async t => {
  const packets = [];
  let allowHistory;
  const history = new Promise(resolve => { allowHistory = resolve; });
  const server = createServer((req, res) => {
    if (req.method === "GET") {
      if (req.url.startsWith("/api/session?")) {
        void history.then(data => res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify(data)));
      } else {
        res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify({ data: req.url.endsWith("/active") ? {} : [] }));
      }
      return;
    }
    let body = "";
    req.on("data", chunk => { body += chunk; });
    req.on("end", () => { packets.push(JSON.parse(body)); res.writeHead(204).end(); });
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  process.env.SESSIONGLOW_PORT = String(server.address().port);
  const argv = process.argv;
  process.argv = [...argv, "--port", String(server.address().port)];
  const events = [], stored = new Map();
  const info = new Map();
  let wake, cleanup;
  const ctx = {
    location: { directory: "/demo" },
    storage: { get: async key => stored.get(key), set: async (key, data) => { stored.set(key, data); } },
    session: {
      get: async ({ sessionID }) => info.get(sessionID),
    },
    permission: { list: async () => [] },
    event: {
      async *subscribe({ signal }) {
        while (!signal.aborted) {
          if (events.length) { yield events.shift(); continue; }
          await new Promise(resolve => {
            const done = () => { signal.removeEventListener("abort", done); resolve(); };
            wake = done; signal.addEventListener("abort", done, { once: true });
          });
        }
      },
    },
  };
  t.after(async () => {
    cleanup?.();
    await delay(30);
    delete process.env.SESSIONGLOW_PORT;
    process.argv = argv;
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  });
  assert.equal(plugin.id, "sessionglow");
  assert.equal(typeof plugin.server, "function");
  cleanup = await plugin.setup(ctx);

  let clock = 100;
  const emit = (type, data, directory = "/demo") => {
    events.push({ type, data, created: ++clock, location: { directory } }); wake?.();
  };
  const row = id => packets.at(-1)?.sessions.find(r => r.id === id);
  async function waitFor(predicate) {
    for (let i = 0; i < 150; i++) { if (predicate()) return; await delay(10); }
    assert.fail("Expected v2 snapshot missing: " + JSON.stringify(packets.at(-1)));
  }

  emit("session.created", { sessionID: "main", title: "New task", location: { directory: "/demo" } });
  await waitFor(() => row("main")?.state === "unknown");
  const created = row("main").last_started;
  assert.ok(created > 0, "A new empty session is visible in MRU");
  emit("session.inbox.enqueued", { sessionID: "main", item: { type: "user", text: "private prompt" } });
  emit("session.execution.started", { sessionID: "main" });
  await waitFor(() => row("main")?.state === "running");
  const started = row("main").last_started;
  assert.ok(started > created);
  // Slow bootstrap must not overwrite the newly running task.
  allowHistory({ data: [{ id: "main", title: "Old", location: { directory: "/demo" }, outcome: "succeeded", time: { created: 1, updated: 2 } }] });
  await delay(20);
  assert.equal(row("main").state, "running");
  emit("session.renamed", { sessionID: "main", title: "Renamed" });
  emit("session.status.updated", { sessionID: "main", status: { type: "retry" } });
  await waitFor(() => row("main")?.detail === "重试中");
  assert.equal(row("main").last_started, started);
  assert.equal(row("main").title, "Renamed");

  emit("permission.asked", { sessionID: "main", id: "p", message: "private permission" });
  emit("form.created", { form: { sessionID: "main", id: "f", title: "private question", fields: [] } });
  await waitFor(() => row("main")?.detail === "等待回答");
  emit("permission.replied", { sessionID: "main", requestID: "p", reply: "once" });
  await delay(20);
  assert.equal(row("main").state, "waiting");
  emit("form.replied", { sessionID: "main", id: "f", answer: "private answer" });
  await waitFor(() => row("main")?.state === "running");
  emit("session.execution.failed", { sessionID: "main", error: { type: "provider.error", message: "private error" } });
  emit("session.idle", { sessionID: "main" });
  await waitFor(() => row("main")?.state === "failed");
  await delay(20);
  assert.equal(row("main").state, "failed");
  emit("session.execution.started", { sessionID: "main" });
  await waitFor(() => row("main")?.state === "running");
  emit("session.created", { sessionID: "child", parentID: "main", location: { directory: "/demo" } });
  emit("session.execution.succeeded", { sessionID: "child" });
  await waitFor(() => row("child")?.state === "done");
  assert.equal(row("child").parent_id, "main");
  assert.equal(row("main").state, "running");
  emit("session.execution.succeeded", { sessionID: "main" });
  await waitFor(() => row("main")?.state === "done");
  emit("session.execution.started", { sessionID: "main" });
  emit("session.execution.interrupted", { sessionID: "main", reason: "user" });
  await waitFor(() => row("main")?.detail === "已取消");
  emit("session.created", { sessionID: "unrelated", location: { directory: "/other" } }, "/other");
  // Durable v2 events often omit top-level location. Resolve session ownership
  // before accepting them, rather than duplicating them in every project.
  info.set("foreign", { id: "foreign", location: { directory: "/other" }, time: { created: 1, updated: 2 } });
  emit("session.execution.started", { sessionID: "foreign" }, null);
  await delay(30);
  assert.equal(row("unrelated"), undefined);
  assert.equal(row("foreign"), undefined);
  assert.equal(JSON.stringify(packets).includes("private"), false);
  assert.ok(stored.get("task-starts").main >= started);
  emit("session.deleted", { sessionID: "child" });
  await waitFor(() => !row("child") && packets.at(-1).removed.includes("child"));
  cleanup();
  await waitFor(() => packets.at(-1).online === false);
  const finalSequence = packets.at(-1).sequence;
  emit("session.execution.started", { sessionID: "main" });
  await delay(30);
  assert.equal(packets.at(-1).sequence, finalSequence);
});

test("v2 bootstrap restores outcomes, task stamps and outstanding attention", async t => {
  const packets = [];
  const stored = { done: 500, busy: 600 };
  const info = [
    { id: "done", outcome: "succeeded" }, { id: "busy", outcome: "succeeded" },
    { id: "failed", outcome: "failed" }, { id: "question", outcome: "succeeded" },
  ].map(row => ({ ...row, title: row.id, location: { directory: "/bootstrap" }, time: { created: 10, updated: 700 } }));
  const server = createServer((req, res) => {
    if (req.method === "GET") {
      const result = req.url.startsWith("/api/session?") ? { data: info }
        : req.url.endsWith("/active") ? { data: { busy: { type: "running" } } }
        : { data: req.url.includes("/question/form") ? [{ id: "f", sessionID: "question" }] : [] };
      res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify(result));
      return;
    }
    let raw = "";
    req.on("data", chunk => { raw += chunk; });
    req.on("end", () => { packets.push(JSON.parse(raw)); res.writeHead(204).end(); });
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const argv = process.argv;
  process.argv = [...argv, "--port", String(server.address().port)];
  process.env.SESSIONGLOW_PORT = String(server.address().port);
  const cleanup = await plugin.setup({
    location: { directory: "/bootstrap" },
    storage: { get: async () => stored, set: async () => {} },
    session: { get: async ({ sessionID }) => info.find(row => row.id === sessionID) },
    permission: { list: async ({ sessionID }) => sessionID === "busy" ? [{ id: "p", sessionID }] : [] },
    event: { async *subscribe({ signal }) { await new Promise(resolve => signal.addEventListener("abort", resolve, { once: true })); } },
  });
  t.after(async () => {
    cleanup();
    await delay(20);
    process.argv = argv;
    delete process.env.SESSIONGLOW_PORT;
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  });
  for (let n = 0; n < 150 && packets.at(-1)?.sessions.length !== 4; n++) await delay(10);
  const rows = Object.fromEntries(packets.at(-1).sessions.map(row => [row.id, row]));
  assert.equal(rows.done.state, "done");
  assert.equal(rows.done.last_started, 500);
  assert.equal(rows.failed.state, "failed");
  assert.equal(rows.busy.state, "waiting");
  assert.equal(rows.busy.detail, "等待授权");
  assert.equal(rows.question.state, "waiting");
  assert.equal(rows.question.detail, "等待回答");
});
