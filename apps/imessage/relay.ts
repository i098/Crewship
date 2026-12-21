import type { Confirmed } from "./proposal.ts";
import { readdirSync, readFileSync } from "node:fs";
import { cleanText } from "./clean.ts";
import type { Secondmate } from "./desk.ts";

export type RelayRequest = Readonly<{
  requestId: string;
  text: string;
  authored?: string;
  firstmate: boolean;
  replyToUs?: boolean; // a thread reply to a message that is not his own
  ownerDesk?: true;
  confirmation?: Confirmed;
  mutationPath?: string;
}>;

// Structural only: a text that is not his own direct text, or a write path, stays with Firstmate. No word of a text decides it.
export function deskMayAct(requests: readonly RelayRequest[]): boolean {
  return requests.length > 0 && !requests.some((request) => request.firstmate || request.mutationPath);
}

export function relayTarget(requests: readonly RelayRequest[], metadata: unknown, mates: Secondmate[]): Secondmate | undefined {
  if (!deskMayAct(requests)) return;
  if (!metadata || typeof metadata !== "object" || Array.isArray(metadata)) return;
  const value = metadata as Record<string, unknown>;
  if (value.category !== "work" || typeof value.target !== "string" || !Array.isArray(value.domains)
    || value.domains.length !== 1 || value.domains[0] !== value.target) return;
  return mates.find((mate) => mate.id === value.target);
}

export function relayTargetCurrent(mate: Secondmate, mates: readonly Secondmate[]): boolean {
  return mates.some((entry) => entry.id === mate.id && entry.home === mate.home && entry.scope === mate.scope);
}

export const deskRequestMarker = (requestId: string) => `[desk request ${requestId}]`;

// fm-send --fire-and-forget takes a 16-hex delivery id; the same id with the same body lands on one inbox record, however often it runs.
export const deliveryId = (key: string) => new Bun.CryptoHasher("sha256").update(key).digest("hex").slice(0, 16);

// A desk task to a mate. A slow or killed fm-send gives no receipt, and the record may or may not exist. The send is
// idempotent (stable delivery id, same body), so one more try after a lost receipt cannot deliver the task twice.
export async function sendMateTask(spawn: (text: string, deliveryId: string) => { exited: Promise<number> }, id: string, text: string): Promise<boolean> {
  for (let attempt = 0; attempt < 2; attempt++) if (await spawn(text, deliveryId(id)).exited === 0) return true;
  return false;
}

// A text to a mate counts as sent only when the sender put it in the mate's inbox: the sender script can exit 0 and drop a refused text.
export const MATE_MESSAGE_LABEL = "[from desk, not from Firstmate]";

// The desk-log record of one message_mate text: the mate id and the sent text after the redacting filter.
export const mateMessageEvent = (mate: Secondmate, text: string) => `message_mate mate=${mate.id} text=${JSON.stringify(text)}`;

export async function messageMate(fmHome: string, mate: Secondmate, text: string, send: (mate: Secondmate, text: string) => Promise<number>): Promise<boolean> {
  const id = crypto.randomUUID();
  await send(mate, `${MATE_MESSAGE_LABEL} ${text}\n${deskRequestMarker(id)}`);
  return mateInboxHas(fmHome, mate.id, id);
}

// True when a record in the mate's steering inbox (open or handled) holds the marker line of `requestId`. The sender
// may report a failure after it wrote the record, so this decides whether a delivery needs a retry or an "incomplete" note.
// It looks at the newest 200 records of each folder. A mate with no local inbox gives false.
// handledOnly: the mate has taken the message (its file moved to handled/), not merely received it.
export function mateInboxHas(fmHome: string, mateId: string, requestId: string, handledOnly = false): boolean {
  const marker = deskRequestMarker(requestId);
  const base = `${fmHome}/state/${mateId}.inbox`;
  for (const dir of handledOnly ? [`${base}/handled`] : [base, `${base}/handled`]) {
    let names: string[];
    try { names = readdirSync(dir).filter((name) => name.endsWith(".msg")).sort((a, b) => a.localeCompare(b, undefined, { numeric: true })).slice(-200); }
    catch { continue; }
    for (const name of names) {
      try { if (readFileSync(`${dir}/${name}`, "utf8").split("\n").some((line) => line.trimEnd() === marker)) return true; } catch { /* moved while reading */ }
    }
  }
  return false;
}

export const directChat = /^[^;]+;-;[^;]+$/;

// A group chat hands off to Firstmate before message_mate runs, so only a unit test reaches the directChat part of this guard.
export function mayNotice(space: string, g: { safe: unknown; vetted: boolean; muted: boolean }): boolean {
  return !!g.safe && g.vetted && !g.muted && directChat.test(space);
}

export const NOTICE_MAX = 80; // chars of the owner's text a relay notice shows

// The owner's one-line notice of a relay: who got which text. Plain words, so the outbound filter keeps the mate's name (it strips ids like `x-mate-1`).
// A secret value in the text is masked; no word holds it. fromDesk marks the desk's own text, which is not an order from Firstmate.
export function relayNotice(to: Secondmate, texts: readonly string[], safe: (text: string) => string, verb = "Sent to", fromDesk = false): string {
  const label = to.id.replace(/-/g, " ");
  const name = /\bmate\b/.test(label) ? label : `${label} mate`;
  const what = safe(texts.join(" / ").replace(/\s+/g, " ").trim());
  const short = what.length > NOTICE_MAX ? `${what.slice(0, NOTICE_MAX - 1).trimEnd()}…` : what;
  return cleanText(fromDesk ? `The desk sent this to ${name}, not from Firstmate: ${short}` : `${verb} ${name}: ${short}`);
}
