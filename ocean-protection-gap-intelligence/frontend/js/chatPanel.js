// Chat panel (#chat-panel), spec chat task 2.2.
// Sends the message and the current filters to POST /api/chat, shows the reply
// (and a Result_Table and a "Show on map" button when the reply has them) and
// runs the returned commands through window.executeMapCommand only. It never
// touches the state or other DOM. Everything from the server goes in through
// textContent. A sequence number drops a reply that is no longer the latest.
import { API_BASE } from "./config.js";
import { getFilters } from "./state.js";

const MAX_LENGTH = 500;
const TIMEOUT_MS = 20000;
const MSG_GREETING = "Ask about a country, a gap or the map, for example \"How protected is Fiji?\" or say \"help\".";
const MSG_UNREACHABLE = "Could not reach the server.";
const MSG_THINKING = "Thinking...";

let seq = 0;
let pending = false;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// A reply's text may contain line breaks (help, examples): one paragraph-like line each.
function textBlock(text) {
  const block = el("div", "chat-text");
  String(text).split("\n").forEach((line) => block.appendChild(el("p", "chat-line", line)));
  return block;
}

export function buildTable(table) {
  const wrap = el("div", "chat-table-wrap");
  const t = el("table", "chat-table");
  t.appendChild(el("caption", "", table.caption || "Result"));
  const head = el("tr");
  for (const name of table.columns) {
    const th = el("th", "", name);
    th.scope = "col";
    head.appendChild(th);
  }
  t.appendChild(el("thead")).appendChild(head);
  const body = el("tbody");
  for (const row of table.rows) {
    const tr = el("tr");
    row.forEach((cell, i) => {
      const td = el("td", i === 0 ? "" : "chat-num", String(cell));
      tr.appendChild(td);
    });
    body.appendChild(tr);
  }
  t.appendChild(body);
  wrap.appendChild(t);
  return wrap;
}

// Runs commands through the one entry point; returns "Could not ..." lines for failures.
export async function runCommands(commands) {
  if (!Array.isArray(commands) || !commands.length) return [];
  if (typeof window.executeMapCommand !== "function") return ["Could not change the map: it is not ready."];
  const results = await window.executeMapCommand(commands);
  return (Array.isArray(results) ? results : [results])
    .filter((r) => r && r.ok === false)
    .map((r) => `Could not ${r.action || "run that"}: ${r.reason || "unknown reason"}`);
}

export function initChatPanel() {
  const root = document.getElementById("chat-panel");
  if (!root) return;

  const title = el("h2", "", "Ask the map");
  title.id = "chat-panel-title";
  root.setAttribute("aria-labelledby", title.id);
  const log = el("div", "chat-log");
  log.id = "chat-log";
  log.setAttribute("role", "log");
  log.setAttribute("aria-live", "polite");
  log.setAttribute("aria-label", "Chat messages");
  log.tabIndex = 0;
  const status = el("p", "chat-status");
  status.setAttribute("role", "status");

  const form = el("form", "chat-form");
  form.noValidate = true;
  const label = el("label", "", "Your question");
  label.htmlFor = "chat-input";
  const row = el("div", "chat-row");
  const input = el("input");
  input.id = "chat-input";
  input.type = "text";
  input.maxLength = MAX_LENGTH;
  input.autocomplete = "off";
  const send = el("button", "chat-send", "Send");
  send.type = "submit";
  row.append(input, send);
  form.append(label, row);
  root.append(title, log, status, form);

  function add(className, ...children) {
    const item = el("div", `chat-msg ${className}`);
    item.append(...children);
    log.appendChild(item);
    log.scrollTop = log.scrollHeight;
    return item;
  }

  add("chat-bot", textBlock(MSG_GREETING));

  function setBusy(busy) {
    pending = busy;
    send.disabled = busy;
    status.textContent = busy ? MSG_THINKING : "";
  }

  // Last turns, kept in memory only; the server uses them only when the AI agent answers.
  const history = [];
  const session = Math.random().toString(36).slice(2, 12);

  async function ask(message) {
    const mine = ++seq;
    add("chat-user", el("p", "chat-line", message));
    setBusy(true);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    let reply = null;
    try {
      const res = await fetch(`${API_BASE}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, filters: getFilters(), history: history.slice(-6), session }),
        signal: controller.signal,
      });
      if (res.ok) reply = await res.json();
    } catch (err) {
      reply = null;
    } finally {
      clearTimeout(timer);
    }
    if (mine !== seq) return; // a newer request was sent: drop this one
    setBusy(false);
    if (!reply || typeof reply.reply !== "string") {
      add("chat-bot chat-error", textBlock(MSG_UNREACHABLE));
      return;
    }
    history.push({ role: "user", text: message }, { role: "assistant", text: reply.reply.slice(0, 500) });
    if (history.length > 12) history.splice(0, history.length - 12);
    const parts = [textBlock(reply.reply)];
    if (reply.table && Array.isArray(reply.table.columns) && Array.isArray(reply.table.rows)) {
      parts.push(buildTable(reply.table));
    }
    let offerButton = null;
    if (reply.offer && Array.isArray(reply.offer.commands) && reply.offer.commands.length) {
      offerButton = el("button", "chat-offer", String(reply.offer.label || "Show on map"));
      offerButton.type = "button";
      offerButton.addEventListener("click", async () => {
        offerButton.disabled = true;
        const problems = await runCommands(reply.offer.commands);
        offerButton.disabled = false;
        problems.forEach((p) => add("chat-bot chat-error", textBlock(p)));
      });
      parts.push(offerButton);
    }
    const item = add("chat-bot", ...parts);
    const problems = await runCommands(reply.commands);
    problems.forEach((p) => item.appendChild(el("p", "chat-line chat-error", p)));
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const message = input.value.trim();
    if (!message || pending) {
      input.focus();
      return;
    }
    input.value = "";
    input.focus();
    ask(message);
  });
}
