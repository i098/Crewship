// Quiet places: while the owner's shared location is inside one, the bridge holds non-urgent texts and
// sends one digest after he leaves (bridge.ts). Location is read and compared here and never stored;
// only the tagged places and the held texts persist, in the private state directory.
import { readFileSync, renameSync, writeFileSync } from "node:fs";

export type QuietPlace = { name: string; lat: number; lon: number; radiusM: number };
export type LocationPoint = { latitude: number; longitude: number; accuracy?: number };
export type HeldText = { id: string; at: number; text: string; place: string };

// The default radius around a tagged place. A place is added while he is there, so the default fits a
// room; a larger area needs a new capture from its center.
export const PLACE_RADIUS_M = 100;
const NAME_MAX = 40;
const SNIPPET_MAX = 80;

export function loadPlaces(dir: string): QuietPlace[] {
  try {
    const parsed: unknown = JSON.parse(readFileSync(`${dir}/quiet-places.json`, "utf8"));
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((p): p is QuietPlace => {
      const q = p as QuietPlace;
      return typeof q?.name === "string" && q.name.length > 0 && Number.isFinite(q.lat) && Number.isFinite(q.lon) && Number.isFinite(q.radiusM);
    });
  } catch {
    return [];
  }
}

export function savePlaces(dir: string, places: readonly QuietPlace[]) {
  writeFileSync(`${dir}/quiet-places.json.tmp`, JSON.stringify(places), { mode: 0o600 });
  renameSync(`${dir}/quiet-places.json.tmp`, `${dir}/quiet-places.json`);
}

// The great-circle distance in meters; enough for the few-hundred-meter radii here.
export function metersBetween(a: LocationPoint, b: LocationPoint): number {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(b.latitude - a.latitude);
  const dLon = toRad(b.longitude - a.longitude);
  const la1 = toRad(a.latitude);
  const la2 = toRad(b.latitude);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(la1) * Math.cos(la2) * Math.sin(dLon / 2) ** 2;
  return 2 * 6_371_000 * Math.asin(Math.sqrt(h));
}

export function insideAny(places: readonly QuietPlace[], loc: LocationPoint): QuietPlace | undefined {
  return places.find((p) => metersBetween(loc, { latitude: p.lat, longitude: p.lon }) <= p.radiusM);
}

export type QuietCommand =
  | { kind: "add"; name: string }
  | { kind: "list" }
  | { kind: "remove"; name: string };

const RE_ADD = /^\s*quiet\s+place\s+add\s+(.+?)\s*$/i;
const RE_REMOVE = /^\s*quiet\s+place\s+remove\s+(.+?)\s*$/i;
const RE_LIST = /^\s*quiet\s+(?:places|place\s+list)\s*$/i;

export function parseQuietCommand(text: string): QuietCommand | null {
  const nameOf = (raw: string) => raw.replace(/[.!]+$/, "").trim().slice(0, NAME_MAX);
  let m = RE_ADD.exec(text);
  if (m) {
    const name = nameOf(m[1]!);
    return name ? { kind: "add", name } : null;
  }
  if (RE_LIST.test(text)) return { kind: "list" };
  m = RE_REMOVE.exec(text);
  if (m) {
    const name = nameOf(m[1]!);
    return name ? { kind: "remove", name } : null;
  }
  return null;
}

// An urgent text starts with the word "urgent"; it is the documented way to pass through a quiet place.
export const URGENT_RE = /^\s*urgent(?::|\s|[!?]|$)/i;
export function isUrgent(text: string): boolean {
  return URGENT_RE.test(text);
}

export function loadHeld(dir: string): HeldText[] {
  try {
    const parsed: unknown = JSON.parse(readFileSync(`${dir}/held.json`, "utf8"));
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((h): h is HeldText => {
      const x = h as HeldText;
      return typeof x?.text === "string" && typeof x?.place === "string" && typeof x?.at === "number";
    });
  } catch {
    return [];
  }
}

export function saveHeld(dir: string, held: readonly HeldText[]) {
  writeFileSync(`${dir}/held.json.tmp`, JSON.stringify(held), { mode: 0o600 });
  renameSync(`${dir}/held.json.tmp`, `${dir}/held.json`);
}

// One short digest of the held texts: place, count, and one line per text with its time and first words.
export function digest(held: readonly HeldText[], formatTime = (at: number) =>
  new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })): string {
  const first = held[0]!;
  const lines = held.map((h) => {
    const time = formatTime(h.at);
    const snippet = h.text.replace(/\s+/g, " ").trim();
    const short = snippet.length > SNIPPET_MAX ? `${snippet.slice(0, SNIPPET_MAX)}…` : snippet;
    return `${time} — ${short}`;
  });
  return `While you were in ${first.place}, ${held.length} text${held.length === 1 ? "" : "s"} came in:\n${lines.join("\n")}\nReply to any of them to act on it.`;
}

export function describePlaces(places: readonly QuietPlace[]): string {
  if (!places.length) return "No quiet places yet. Add one with “quiet place add <name>” while you are there.";
  return places.map((p) => `${p.name} · ${p.radiusM} m`).join("\n");
}
