// Commute brief: when the shared location starts moving toward a tagged home or office, the bridge sends
// one card with the open decisions and the finished work since the last card (bridge.ts). Location is read
// and compared here and never printed; only the last fix needed for direction, the in-flight trip, and the
// last-card time persist, in the private state directory. The card text comes from the firstmate home's
// status files, which list the open decisions and the finished work per task; cleanText strips anything
// private (paths, key/corr tokens, task prefixes) before it can leave the host.
import { readdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { cleanText } from "./clean.ts";
import { metersBetween, type LocationPoint, type QuietPlace } from "./quiet-places.ts";

export type CommuteState = {
  fix?: LocationPoint & { at: number; accuracy?: number }; // the last sample, replaced on every poll
  trip?: { place: string; sentAt: number }; // sentAt 0 means detected but not yet out
  lastBriefAt?: number; // epoch seconds of the last card, to bound "finished work since"
};

export function loadCommute(dir: string): CommuteState {
  try {
    const parsed: unknown = JSON.parse(readFileSync(`${dir}/commute.json`, "utf8"));
    if (!parsed || typeof parsed !== "object") return {};
    const s = parsed as Record<string, unknown>;
    const out: CommuteState = {};
    const f = s.fix as Partial<LocationPoint> & { at?: unknown; accuracy?: unknown } | undefined;
    if (f && typeof f === "object" && Number.isFinite(f.latitude) && Number.isFinite(f.longitude) && Number.isFinite(f.at)) {
      out.fix = { latitude: f.latitude as number, longitude: f.longitude as number, at: f.at as number };
      if (Number.isFinite(f.accuracy)) out.fix.accuracy = f.accuracy as number;
    }
    const t = s.trip as { place?: unknown; sentAt?: unknown } | undefined;
    if (t && typeof t === "object" && typeof t.place === "string" && Number.isFinite(t.sentAt)) {
      out.trip = { place: t.place, sentAt: t.sentAt as number };
    }
    if (Number.isFinite(s.lastBriefAt)) out.lastBriefAt = s.lastBriefAt as number;
    return out;
  } catch {
    return {};
  }
}

export function saveCommute(dir: string, state: CommuteState) {
  writeFileSync(`${dir}/commute.json.tmp`, JSON.stringify(state), { mode: 0o600 });
  renameSync(`${dir}/commute.json.tmp`, `${dir}/commute.json`);
}

// A commute destination is a tagged place named "home" or "office"; any other name is not a destination.
export function destinationPlaces(places: readonly QuietPlace[]): QuietPlace[] {
  return places.filter((p) => p.name.toLowerCase() === "home" || p.name.toLowerCase() === "office");
}

const TRIP_MARGIN_M = 50; // the smallest gain that counts as movement, before the fixes' own error

// A trip starts when a fresh fix is meaningfully closer to a destination than the previous fix and outside it.
// The margin covers the combined error of the two fixes, so standing still cannot start a trip.
// Among several destinations, the one gained on most wins; it also carries the trip's place name.
export function detectTrip(prev: LocationPoint, now: LocationPoint, places: readonly QuietPlace[]): QuietPlace | undefined {
  const margin = TRIP_MARGIN_M + (prev.accuracy ?? 0) + (now.accuracy ?? 0);
  let best: { place: QuietPlace; gainM: number } | undefined;
  for (const p of places) {
    const target = { latitude: p.lat, longitude: p.lon };
    const gainM = metersBetween(prev, target) - metersBetween(now, target);
    if (gainM <= margin || metersBetween(now, target) <= p.radiusM) continue;
    if (!best || gainM > best.gainM) best = { place: p, gainM };
  }
  return best?.place;
}

const STATUS_DIR = "state";
const DONE_RE = /^done \[at=(\d+)\]/;
const STATE_RE = /^(needs-decision|blocked|resolved)\b/;
const KEY_RE = /\[key=([^\]]+)\]/;
const DETAIL_RE = /\]:\s(.*)$/;

// The card text parts from a firstmate home: the still-open decisions (a decisions line stays open until a
// `resolved` line with the same key, or, keyless, until any `resolved` line) and the done lines newer than
// the last card. A missing or unreadable home and status file contribute nothing.
export function commuteBrief(home: string, since: number): { decisions: string[]; finished: string[] } {
  const decisions: string[] = [];
  const finished: { at: number; text: string }[] = [];
  let names: string[];
  try {
    names = readdirSync(`${home}/${STATUS_DIR}`).sort();
  } catch {
    return { decisions, finished };
  }
  for (const name of names) {
    if (!name.endsWith(".status")) continue;
    const id = name.slice(0, -7);
    let lines: string[];
    try {
      lines = readFileSync(`${home}/${STATUS_DIR}/${name}`, "utf8").split("\n");
    } catch {
      continue;
    }
    const open = new Map<string, { word: string; text: string }>();
    for (const raw of lines) {
      const line = raw.trim();
      if (!line) continue;
      const detail = DETAIL_RE.exec(line)?.[1] ?? "";
      const done = DONE_RE.exec(line);
      if (done && Number(done[1]!) > since) {
        const text = cleanText(detail);
        if (text) finished.push({ at: Number(done[1]!), text: `${id}: ${text}` });
        continue;
      }
      const word = STATE_RE.exec(line)?.[1];
      if (!word) continue;
      const key = KEY_RE.exec(line)?.[1];
      if (word === "resolved") {
        open.delete(key ?? `${id}:keyless`);
      } else {
        const text = cleanText(detail);
        if (text) open.set(key ?? `${id}:keyless`, { word, text: `${id}: ${word}: ${text}` });
      }
    }
    for (const { text } of open.values()) decisions.push(text);
  }
  const done = finished.sort((a, b) => b.at - a.at).slice(0, 10).map((f) => f.text);
  if (finished.length > 10) done.push(`(+${finished.length - 10} more)`);
  return { decisions, finished: done };
}

export function renderBrief(b: { decisions: string[]; finished: string[] }): string {
  const lines = ["Commute brief", "Open decisions:"];
  if (!b.decisions.length) lines.push("- none");
  else for (const d of b.decisions) lines.push(`- ${d}`);
  lines.push("Finished work since the last brief:");
  if (!b.finished.length) lines.push("- none");
  else for (const f of b.finished) lines.push(`- ${f}`);
  return lines.join("\n");
}
