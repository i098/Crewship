// Errand nudge: "errand add <text> at <place>" links a task to a tagged place. When the shared location enters
// the errand's radius, the bridge sends one reminder for each open errand (bridge.ts). The raw fix is compared
// and discarded; only the errands, their visit numbers, and their inside/outside flags persist in private state.
import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { insideAny, type LocationPoint, type QuietPlace } from "./quiet-places.ts";

export type Errand = { id: number; text: string; place: string; radiusM?: number; done: boolean; inside?: boolean; visit?: number };

const TEXT_MAX = 120;

export type ErrandCommand =
  | { kind: "add"; text: string; place: string; radiusM?: number }
  | { kind: "list" }
  | { kind: "done"; id: number };

const RE_ADD = /^\s*errand\s+add\s+(.+?)\s+at\s+(.+?)(?:\s+within\s+(\d+)\s*m)?\s*[.!]?\s*$/i;
const RE_DONE = /^\s*errand\s+done\s+#?(\d+)\s*[.!]?\s*$/i;
const RE_LIST = /^\s*errands\s*$/i;

export function parseErrandCommand(text: string): ErrandCommand | null {
  let m = RE_ADD.exec(text);
  if (m) {
    const radiusM = m[3] ? Number(m[3]) : undefined;
    return { kind: "add", text: m[1]!, place: m[2]!.trim(), ...(radiusM ? { radiusM } : {}) };
  }
  m = RE_DONE.exec(text);
  if (m) return { kind: "done", id: Number(m[1]) };
  return RE_LIST.test(text) ? { kind: "list" } : null;
}

export function loadErrands(dir: string): Errand[] {
  try {
    const parsed: unknown = JSON.parse(readFileSync(`${dir}/errands.json`, "utf8"));
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((e): e is Errand => Number.isInteger(e?.id) && typeof e.text === "string" && typeof e.place === "string" && typeof e.done === "boolean");
  } catch {
    return [];
  }
}

export function saveErrands(dir: string, errands: readonly Errand[]) {
  writeFileSync(`${dir}/errands.json.tmp`, JSON.stringify(errands), { mode: 0o600 });
  renameSync(`${dir}/errands.json.tmp`, `${dir}/errands.json`);
}

const open = (errands: readonly Errand[]) => errands.filter((e) => !e.done);

export function describeErrands(errands: readonly Errand[]): string {
  const list = open(errands);
  return list.length ? list.map((e) => `${e.id}. ${e.text} · ${e.place}`).join("\n") : "No open errands.";
}

// Applies one command; `places` are the tagged places an errand can link to.
export function runErrand(errands: readonly Errand[], places: readonly QuietPlace[], cmd: ErrandCommand, loc?: LocationPoint): { reply: string; errands: readonly Errand[] } {
  if (cmd.kind === "list") return { reply: describeErrands(errands), errands };
  if (cmd.kind === "add") {
    let text = cmd.text;
    let place = places.find((p) => p.name.toLowerCase() === cmd.place.toLowerCase());
    if (!place) {
      for (const separator of cmd.place.matchAll(/\s+at\s+/gi)) {
        const suffix = cmd.place.slice(separator.index + separator[0].length).toLowerCase();
        place = places.find((p) => p.name.toLowerCase() === suffix);
        if (!place) continue;
        text += ` at ${cmd.place.slice(0, separator.index)}`;
        break;
      }
    }
    if (!place) return { reply: `No place named “${cmd.place}”. Tag it first with “quiet place add ${cmd.place}” while you are there.`, errands };
    const id = errands.reduce((n, e) => Math.max(n, e.id), 0) + 1;
    const radius = cmd.radiusM ?? place.radiusM;
    return {
      reply: `Errand ${id} added: I will remind you within ${radius} m of ${place.name}.`,
      errands: [...errands, { id, text: text.slice(0, TEXT_MAX), place: place.name, radiusM: cmd.radiusM,
        done: false, inside: loc && insideAny([{ ...place, radiusM: radius }], loc) !== undefined }],
    };
  }
  const hit = errands.find((e) => e.id === cmd.id && !e.done);
  if (!hit) return { reply: `No open errand ${cmd.id}.`, errands };
  return { reply: `Errand ${cmd.id} done.`, errands: errands.map((e) => (e === hit ? { ...e, done: true } : e)) };
}

// The first fix establishes a baseline only when the add command could not get one.
// Leaving the radius rearms the next visit.
export function stepErrands(errands: readonly Errand[], places: readonly QuietPlace[], loc: LocationPoint): { errands: Errand[]; send: Errand[] } {
  const send: Errand[] = [];
  const next = errands.map((e) => {
    const place = places.find((p) => p.name.toLowerCase() === e.place.toLowerCase());
    if (e.done || !place) return e;
    const inside = insideAny([{ ...place, radiusM: e.radiusM ?? place.radiusM }], loc) !== undefined;
    if (e.inside === inside) return e;
    if (e.inside === false && inside) send.push(e);
    return inside ? { ...e, inside } : { ...e, inside, visit: (e.visit ?? 0) + 1 };
  });
  return { errands: next, send };
}

export const reminder = (errand: Errand) => `You are near ${errand.place}. Errand ${errand.id}: ${errand.text}`;
