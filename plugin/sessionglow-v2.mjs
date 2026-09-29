// Native OpenCode 2.x events. Never forward prompt, tool or response contents.
import { randomUUID } from "node:crypto";
import { setTimeout as delay } from "node:timers/promises";

const EVENTS = new Set([
  "session.created", "session.renamed", "session.moved", "session.deleted",
  "session.execution.started", "session.execution.succeeded", "session.execution.failed",
  "session.execution.interrupted", "session.status.updated", "session.idle", "session.inbox.enqueued",
  "session.shell.started", "session.shell.ended", "permission.asked", "permission.replied",
  "form.created", "form.replied", "form.cancelled",
]);
const text = value => typeof value === "string" ? value.replace(/\s+/g, " ").slice(0, 180) : "";
const stamp = value => Number.isFinite(value) && value >= 0 ? value : Date.now();

export async function setupV2(ctx) {
  const port = Number(process.env.SESSIONGLOW_PORT || 8790);
  if (!Number.isInteger(port) || port < 1 || port > 65535) return;
  const directory = ctx.location.directory;
  const instance = randomUUID();
  const control = new AbortController();
  const sessions = new Map();
  const touched = new Set();
  const removed = new Set();
  const pendingRequests = new Map();
  const taskStarts = new Map();
  let sequence = 0, pending = null, sending = false, online = true, streamOnline = true;
  let work = Promise.resolve(), saveWork = Promise.resolve();
  const arg = name => process.argv[process.argv.indexOf(name) + 1];
  const apiPort = process.argv.includes("--port") ? Number(arg("--port")) : null;
  const endpoint = apiPort > 0 ? `127.0.0.1:${apiPort}` : "";
  const source = { endpoint, directory, pid: process.pid };

  async function read(method, input) {
    if (typeof method !== "function") return null;
    try { return await method(input, { signal: AbortSignal.timeout(2000) }); }
    catch { return null; }
  }

  async function api(path, query = {}) {
    // V2's plugin context deliberately omits session.list/active/form.list.
    // Read these public endpoints from the same local server when its port is
    // explicit (OpenChamber/serve). Credentials never enter the panel snapshot.
    if (!endpoint) return null;
    try {
      const url = new URL(`/api${path}`, `http://${endpoint}`);
      for (const [key, value] of Object.entries(query)) url.searchParams.set(key, value);
      const headers = {};
      if (process.env.OPENCODE_SERVER_PASSWORD) {
        const login = `${process.env.OPENCODE_SERVER_USERNAME || "opencode"}:${process.env.OPENCODE_SERVER_PASSWORD}`;
        headers.Authorization = `Basic ${Buffer.from(login).toString("base64")}`;
      }
      const response = await fetch(url, { headers, signal: AbortSignal.timeout(2000) });
      if (response.ok) return await response.json();
      await response.body?.cancel();
    } catch { /* API startup or reload is temporary; live events remain primary. */ }
    return null;
  }

  function remember() {
    // Ordered writes preserve the newest task stamp across plugin reloads.
    const saved = Object.fromEntries([...taskStarts].slice(-192));
    saveWork = saveWork.then(() => ctx.storage.set("task-starts", saved)).catch(() => {});
  }

  function trim() {
    if (sessions.size <= 192) return;
    const rows = [...sessions.values()].filter(r => !["running", "waiting"].includes(r.state))
      .sort((a, b) => a.last_started - b.last_started);
    for (const row of rows) {
      if (sessions.size <= 192) break;
      if (![...sessions.values()].some(r => r.parent_id === row.id)) {
        sessions.delete(row.id); taskStarts.delete(row.id);
      }
    }
  }

  async function drain() {
    if (sending) return;
    sending = true;
    try {
      while (pending) {
        const body = pending; pending = null;
        try {
          const response = await fetch(`http://127.0.0.1:${port}/opencode`, {
            method: "POST", headers: { "Content-Type": "application/json" }, body,
            signal: AbortSignal.timeout(600),
          });
          await response.body?.cancel();
        } catch { break; } // Heartbeat retries; Agent execution is never blocked.
      }
    } finally { sending = false; }
  }

  function send() {
    trim();
    pending = JSON.stringify({ instance_id: instance, sequence: ++sequence, online: online && streamOnline,
      source, sessions: [...sessions.values()].slice(-256), removed: [...removed] });
    void drain();
  }

  function metadata(info) {
    if (!info || typeof info.id !== "string") return null;
    const old = sessions.get(info.id);
    const outcome = { succeeded: "done", failed: "failed", interrupted: "failed" }[info.outcome];
    const row = old || { id: info.id, state: outcome || "unknown", detail: "",
      last_started: taskStarts.get(info.id) ?? stamp(info.time?.created), updated_at: stamp(info.time?.updated) };
    row.parent_id = info.parentID || null;
    row.title = text(info.title) || info.id.slice(0, 12);
    row.project = text(info.location?.directory) || directory;
    sessions.set(row.id, row);
    return row;
  }

  async function ensure(id, depth = 0) {
    if (typeof id !== "string") return null;
    let row = sessions.get(id);
    if (!row) {
      const info = await read(ctx.session.get.bind(ctx.session), { sessionID: id });
      if (info?.location?.directory !== directory) return null;
      row = metadata(info);
    }
    if (row?.parent_id && depth < 8 && !sessions.has(row.parent_id)) await ensure(row.parent_id, depth + 1);
    return row;
  }

  function attention(id) {
    return [...pendingRequests.values()].find(request => request.sessionID === id);
  }

  function begin(row, created, explicit = false) {
    if (explicit || !["running", "waiting"].includes(row.state)) {
      row.last_started = Math.max(row.last_started, stamp(created));
      taskStarts.delete(row.id); taskStarts.set(row.id, row.last_started);
      remember();
    }
    row.state = attention(row.id) ? "waiting" : "running";
    row.detail = attention(row.id)?.detail || "";
  }

  function finish(row, state, detail = "") {
    row.state = state; row.detail = detail;
    for (const [key, request] of pendingRequests) if (request.sessionID === row.id) pendingRequests.delete(key);
  }

  async function handle(event) {
    const data = event.data || {};
    const form = data.form;
    const id = data.sessionID || form?.sessionID;
    if (typeof id !== "string") return;
    touched.add(id);
    if (event.type === "session.deleted") {
      sessions.delete(id); taskStarts.delete(id); removed.add(id);
      if (removed.size > 192) removed.delete(removed.values().next().value);
      for (const [key, request] of pendingRequests) if (request.sessionID === id) pendingRequests.delete(key);
      remember(); send(); return;
    }
    const row = event.type === "session.created" && data.location?.directory === directory
      ? metadata({ ...data, id, time: { created: event.created, updated: event.created } }) : await ensure(id);
    if (!row || !online) return;
    if (event.type === "session.renamed") row.title = text(data.title) || row.title;
    else if (event.type === "session.moved") metadata(await read(ctx.session.get.bind(ctx.session), { sessionID: id }));
    else if (["session.execution.started", "session.shell.started"].includes(event.type)) begin(row, event.created);
    else if (event.type === "session.inbox.enqueued") {
      if (data.item?.type === "user") begin(row, event.created, true);
    } else if (event.type === "session.execution.succeeded") finish(row, "done");
    else if (event.type === "session.execution.failed") finish(row, "failed", text(data.error?.type) || "任务失败");
    else if (event.type === "session.execution.interrupted") finish(row, "failed", data.reason === "user" ? "已取消" : "任务中断");
    else if (event.type === "session.shell.ended") {
      finish(row, data.shell?.exit === 0 ? "done" : "failed", data.shell?.exit === 0 ? "" : "命令失败");
    } else if (event.type === "session.status.updated" && ["busy", "retry"].includes(data.status?.type)) {
      begin(row, event.created);
      if (data.status.type === "retry" && row.state !== "waiting") row.detail = "重试中";
    } else if (event.type === "permission.asked" || event.type === "form.created") {
      const key = event.type === "permission.asked" ? `permission:${data.id}` : `form:${form.id}`;
      pendingRequests.set(key, { sessionID: id, detail: form ? "等待回答" : "等待授权" });
      row.state = "waiting"; row.detail = pendingRequests.get(key).detail;
    } else if (["permission.replied", "form.replied", "form.cancelled"].includes(event.type)) {
      pendingRequests.delete(event.type === "permission.replied" ? `permission:${data.requestID}` : `form:${data.id}`);
      if (row.state === "waiting" && !attention(id)) { row.state = "running"; row.detail = ""; }
    } else if (event.type === "session.idle" || (event.type === "session.status.updated" && data.status?.type === "idle")) {
      // Status idle is not a success signal; recover the explicit persisted outcome.
      if (["running", "waiting", "unknown"].includes(row.state)) {
        const info = await read(ctx.session.get.bind(ctx.session), { sessionID: id });
        const outcome = { succeeded: "done", failed: "failed", interrupted: "failed" }[info?.outcome];
        if (outcome) finish(row, outcome);
      }
    }
    row.updated_at = Math.max(row.updated_at + 1, stamp(event.created));
    send();
  }

  async function bootstrap() {
    const saved = await ctx.storage.get("task-starts").catch(() => null);
    if (saved && typeof saved === "object") for (const [id, time] of Object.entries(saved).slice(-192)) {
      if (!touched.has(id) && Number.isFinite(time)) taskStarts.set(id, time);
    }
    const list = await api("/session", { directory, limit: 32 });
    for (const info of list?.data || []) {
      if (info.location?.directory === directory && !touched.has(info.id) && !removed.has(info.id)) metadata(info);
    }
    const active = (await api("/session/active"))?.data;
    await Promise.all([...sessions.values()].map(async row => {
      const [permissions, forms] = await Promise.all([
        read(ctx.permission.list.bind(ctx.permission), { sessionID: row.id }),
        api(`/session/${encodeURIComponent(row.id)}/form`).then(result => result?.data),
      ]);
      if (!online || touched.has(row.id)) return;
      if (active?.[row.id]?.type === "running") row.state = "running";
      for (const [kind, requests] of [["permission", permissions], ["form", forms]]) {
        for (const request of Array.isArray(requests) ? requests : []) {
          pendingRequests.set(`${kind}:${request.id}`, { sessionID: row.id, detail: kind === "form" ? "等待回答" : "等待授权" });
        }
      }
      if (attention(row.id)) { row.state = "waiting"; row.detail = attention(row.id).detail; }
    }));
    if (online) send();
  }

  async function listen() {
    while (online) {
      try {
        streamOnline = true;
        for await (const event of ctx.event.subscribe({ signal: control.signal })) {
          if (!online) break;
          if (!EVENTS.has(event.type)) continue;
          // V2 streams are server-wide; never claim another location's sessions.
          const location = event.location?.directory || event.data?.location?.directory;
          if (location && location !== directory) continue;
          work = work.then(() => online ? handle(event) : undefined).catch(() => {});
        }
      } catch { /* Reconnect without affecting running Agent operations. */ }
      if (online) {
        streamOnline = false; send();
        try { await delay(1000, undefined, { signal: control.signal }); } catch { break; }
      }
    }
  }

  void listen();
  void bootstrap().catch(() => {});
  send();
  const heartbeat = setInterval(send, 5000);
  heartbeat.unref?.();
  return () => { online = false; control.abort(); clearInterval(heartbeat); send(); };
}
