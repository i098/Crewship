// Mac-only tasks: texts like "mac task add <text>" keep a short list. When the shared location arrives inside
// the quiet place named "home", the bridge sends the open list once (bridge.ts). The raw fix is compared and
// discarded; only the tasks and one inside/outside flag persist, in the private state directory.
import { readFileSync, renameSync, writeFileSync } from "node:fs";

export type MacTask = { id: number; text: string; done: boolean };
export type MacState = { tasks: MacTask[]; atHome?: boolean };

const TEXT_MAX = 120;

export type MacCommand = { kind: "add"; text: string } | { kind: "list" } | { kind: "done"; id: number };

const RE_ADD = /^\s*mac\s+task\s+add\s+(.+?)\s*$/i;
const RE_DONE = /^\s*mac\s+task\s+done\s+#?(\d+)\s*[.!]?\s*$/i;
const RE_LIST = /^\s*mac\s+tasks\s*$/i;

export function parseMacCommand(text: string): MacCommand | null {
  let m = RE_ADD.exec(text);
  if (m) return { kind: "add", text: m[1]!.slice(0, TEXT_MAX) };
  m = RE_DONE.exec(text);
  if (m) return { kind: "done", id: Number(m[1]) };
  return RE_LIST.test(text) ? { kind: "list" } : null;
}

export function loadMac(dir: string): MacState {
  try {
    const parsed = JSON.parse(readFileSync(`${dir}/mac-tasks.json`, "utf8")) as Partial<MacState>;
    const tasks = Array.isArray(parsed.tasks)
      ? parsed.tasks.filter((t) => Number.isInteger(t?.id) && typeof t.text === "string" && typeof t.done === "boolean")
      : [];
    return { tasks, ...(typeof parsed.atHome === "boolean" ? { atHome: parsed.atHome } : {}) };
  } catch {
    return { tasks: [] };
  }
}

export function saveMac(dir: string, state: MacState) {
  writeFileSync(`${dir}/mac-tasks.json.tmp`, JSON.stringify(state), { mode: 0o600 });
  renameSync(`${dir}/mac-tasks.json.tmp`, `${dir}/mac-tasks.json`);
}

export const openList = (tasks: readonly MacTask[]) => tasks.filter((t) => !t.done);

export function describeMac(tasks: readonly MacTask[]): string {
  const open = openList(tasks);
  return open.length ? open.map((t) => `${t.id}. ${t.text}`).join("\n") : "No open Mac-only tasks.";
}

// Applies one command; returns the reply and the next tasks.
export function runMac(tasks: readonly MacTask[], cmd: MacCommand): { reply: string; tasks: MacTask[] } {
  if (cmd.kind === "list") return { reply: describeMac(tasks), tasks: [...tasks] };
  if (cmd.kind === "add") {
    const id = tasks.reduce((n, t) => Math.max(n, t.id), 0) + 1;
    return { reply: `Mac-only task ${id} added. I will send the list when you get home.`, tasks: [...tasks, { id, text: cmd.text, done: false }] };
  }
  const hit = openList(tasks).find((t) => t.id === cmd.id);
  if (!hit) return { reply: `No open Mac-only task ${cmd.id}.`, tasks: [...tasks] };
  return { reply: `Mac-only task ${cmd.id} done.`, tasks: tasks.map((t) => (t === hit ? { ...t, done: true } : t)) };
}

// One arrival sends one list. The first fix after a start only records where he is, so a restart at home does
// not repeat a list; leaving home rearms the next arrival. `send` is the list text, or undefined for no message.
export function stepHome(state: MacState, inside: boolean): { state: MacState; send?: string } {
  if (state.atHome === inside) return { state };
  const next = { ...state, atHome: inside };
  const open = openList(state.tasks);
  return state.atHome === false && inside && open.length ? { state: next, send: `You are home. Mac-only tasks:\n${describeMac(open)}` } : { state: next };
}
