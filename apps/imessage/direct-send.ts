// POST /send-direct: one authenticated text to the owner with no desk turn and no model call (the dead-man alarm path).
// The route is off (404) unless IMESSAGE_DIRECT_SEND_TOKEN is set. Calls must carry `Authorization: Bearer <token>`.
import { createHash, timingSafeEqual } from "node:crypto";
import { cleanText, statusLine } from "./clean.ts";

export const BODY_MAX = 16_384;
export const SENDS_PER_HOUR = 5;
const HOUR_MS = 3_600_000;

export type SendFailure = { status: number; error: string };
// Sends one cleaned text (and an optional image file) to the owner; returns the failure, or undefined when queued.
export type DirectSender = (text: string, image?: string) => Promise<SendFailure | undefined>;

const digest = (s: string) => createHash("sha256").update(s).digest();

// Reads the body up to `max` bytes; undefined when it is longer, so a big upload is never held in memory.
async function readCapped(req: Request, max: number): Promise<string | undefined> {
  if (Number(req.headers.get("content-length")) > max) return undefined;
  const chunks: Uint8Array[] = [];
  let size = 0;
  if (req.body) for await (const chunk of req.body) {
    size += chunk.length;
    if (size > max) return undefined;
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

export function directSend(o: { token: string | undefined; send: DirectSender; now: () => number; log?: (line: string) => void }) {
  const log = o.log ?? console.log;
  const sent: number[] = []; // times of the sends in the last hour, a reservation included while a send runs

  return async (req: Request): Promise<Response> => {
    const want = o.token;
    const given = /^Bearer (\S+)$/.exec(req.headers.get("authorization") ?? "")?.[1];
    const now = o.now();
    if (!want || !given || !timingSafeEqual(digest(want), digest(given))) {
      if (want) log(`fm-imessage: direct send at=${new Date(now).toISOString()} len=0 result=404 bad token`); // the route is silent while off
      return new Response("not found", { status: 404 });
    }
    while (sent.length && now - sent[0] >= HOUR_MS) sent.shift();
    const reply = (status: number, text: string, why: string) => {
      log(`fm-imessage: direct send at=${new Date(now).toISOString()} len=${text.length} result=${status} ${why}`);
      const at = sent.lastIndexOf(now);
      if (status !== 429 && status !== 200 && at >= 0) sent.splice(at, 1); // a refused send does not use the limit
      return new Response(`${why}\n`, { status });
    };
    if (sent.length >= SENDS_PER_HOUR) return reply(429, "", `at most ${SENDS_PER_HOUR} direct sends per hour`);
    sent.push(now); // reserve before any await, so parallel requests cannot pass the limit together

    const raw = await readCapped(req, BODY_MAX);
    let body: { text?: unknown; image?: unknown } | undefined;
    try {
      body = raw === undefined ? undefined : JSON.parse(raw);
    } catch {}
    if (!body || typeof body !== "object" || typeof body.text !== "string" || (body.image !== undefined && typeof body.image !== "string")) {
      return reply(400, "", `nothing sent: the body must be JSON of at most ${BODY_MAX} bytes with a text and an optional image path`);
    }
    const status = statusLine(body.text);
    const text = cleanText(body.text).trim();
    if (status) return reply(400, text, `nothing sent: this is a status line (${status})`);
    if (!text) return reply(400, text, "nothing sent: empty text");

    const failure = await o.send(text, body.image);
    if (failure) return reply(failure.status, text, `nothing sent: ${failure.error}`);
    return reply(200, text, "queued");
  };
}
