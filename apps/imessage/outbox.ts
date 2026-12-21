// The bridge's durable queues (bridge.ts): the outbox of sends and tapbacks, and the attachment downloads to try
// again. Kept free of spectrum-ts so tests run without it.
import { appendFileSync, closeSync, existsSync, fsyncSync, mkdirSync, openSync, readdirSync, readFileSync, renameSync, unlinkSync, writeSync } from "node:fs";
// The line's reliability pieces live together: the self-heal heartbeat is exported here so the bridge keeps one import for them.
export { heartbeat, Turns } from "./selfheal.ts";
export { ownership, probeKit, standbyChecks } from "./standby.ts";
import { routeRow, withTarget } from "./reply-target.ts";
import { alreadySent, KEY_PATTERN, logSend, recentNoKey, type Send } from "./sender-log.ts";

const NETWORK = /^(TimeoutError|ETIMEDOUT|ECONNRESET|ECONNREFUSED|EAI_AGAIN|ENOTFOUND|ENETUNREACH|EHOSTUNREACH|EPIPE|ConnectionRefused|ConnectionClosed|FailedToOpenSocket|UND_ERR_SOCKET|UND_ERR_CONNECT_TIMEOUT|UND_ERR_HEADERS_TIMEOUT|UND_ERR_BODY_TIMEOUT|UND_ERR_CLOSED)$/;

// The code of an upstream outage, for the log line: gRPC UNAVAILABLE (code 14, which Photon's HTTP client also gives
// for HTTP 502 and 503), an HTTP 502, 503 or 504, a timeout (gRPC DEADLINE_EXCEEDED, code 4), or a network failure
// with no response. Undefined for any other error.
export function transient(e: unknown): string | undefined {
  for (let x: unknown = e; x instanceof Object; x = Reflect.get(x, "cause")) {
    const status = Reflect.get(x, "status");
    const message = String(Reflect.get(x, "message"));
    if (Reflect.get(x, "grpcCode") === 14 || Reflect.get(x, "code") === 14 || /\bUNAVAILABLE\b/.test(message)) return "UNAVAILABLE";
    if (status === 502 || status === 503 || status === 504) return `HTTP ${status}`;
    if (NETWORK.test(`${Reflect.get(x, "name")}`) || NETWORK.test(`${Reflect.get(x, "code")}`) || Reflect.get(x, "grpcCode") === 4 ||
      Reflect.get(x, "code") === 4 || /\b(DEADLINE_EXCEEDED|timed out)\b|fetch failed|Unable to connect|connection (was )?closed/i.test(message)) return "TIMEOUT";
  }
}

// True only when the error proves the item itself is bad, so a later try cannot pass: a message or attachment that
// is not found or expired (HTTP 404 or 410, gRPC NOT_FOUND), an item the upstream refuses as invalid (HTTP 400 or
// 422, gRPC INVALID_ARGUMENT), or a queue file that cannot be read (marked `permanent`). Every other error, an
// unknown one too, may be an outage, so the item is tried again.
export function permanent(e: unknown): boolean {
  if (transient(e)) return false;
  for (let x: unknown = e; x instanceof Object; x = Reflect.get(x, "cause")) {
    const code = Reflect.get(x, "grpcCode") ?? Reflect.get(x, "code");
    const message = String(Reflect.get(x, "message"));
    if (Reflect.get(x, "permanent") === true || [400, 404, 410, 422].includes(Reflect.get(x, "status")) || code === 3 || code === 5 ||
      /\b(INVALID_ARGUMENT|NOT_FOUND)\b|\bnot found\b|\b(attachment|message)\b.*\bexpired\b|\bexpired\b.*\b(attachment|message)\b/i.test(message)) return true;
  }
  return false;
}

// One delivery receipt for an outbox item that finished or moved to the dead-letter folder. `hash` is the normalized
// text hash from sender-log.ts; `destination` is the chat space the item went to.
export type ReceiptOutcome = "delivered" | "failed-dead";
export type Receipt = { id: string; image?: string; hash: string; destination: string; outcome: ReceiptOutcome; at: number };

// Appends one receipt line to the receipt log, beside the queue state.
export function logReceipt(path: string, receipt: Receipt): void {
  appendFileSync(path, `${JSON.stringify(receipt)}\n`, { mode: 0o600 });
}

// One line for a failed operation: the transient code (else the error name), then the first line of the message.
export function brief(e: unknown): string {
  const message = (e instanceof Error ? e.message : String(e)).split("\n")[0];
  return `${transient(e) ?? (e instanceof Error ? e.name : "error")}: ${message}`;
}

// A durable FIFO queue in `dir`: one JSON file per item, named by a rising sequence number and written atomically
// (fsync, then rename), so an item survives a crash or a restart once add() returns. One loop per lane (`lane`;
// default: one lane for all) delivers the oldest item of its lane, so a slow or failing send holds only its own lane.
// When that fails, the loop logs one line, waits one backoff step (at most 60 × `retryMs`) and tries the same
// item again, so the order holds. Only an item that is provably bad (see `permanent`, or a file that does not
// parse) moves to `${dir}-dead/`; the loop logs one line and goes on with the next item.
// See docs/imessage.md#upstream-outages before manually removing or replaying an item.
// `deliver` may save progress with `save`. Startup resumes pending items; `lost` receives parsed dead letters.
// An optional key deduplicates submissions against pending, completed, and dead-letter receipts.
// Keyed completion keeps the item in `${dir}-done/`; keyed dead letters replay `lost` after restart.
// `receipt` receives every item that finishes (`delivered`) or moves to the dead-letter folder (`failed-dead`).
export class Queue<T> {
  private next: number;
  private readonly firstNew: number;
  private busy = new Set<string>();
  private laneBySeq = new Map<number, string>();
  private keys = new Set<string>();

  constructor(
    private dir: string,
    private name: string,
    private deliver: (item: T, save: (item: T) => void, replayed: boolean) => Promise<void>,
    private retryMs: number,
    private lost?: (item: T) => void,
    private key?: (item: T) => string | undefined,
    private lane?: (item: T) => string,
    private receipt?: (seq: number, item: T, outcome: ReceiptOutcome) => void,
  ) {
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    this.next = (this.seqs().at(-1) ?? 0) + 1;
    if (key) {
      mkdirSync(`${dir}-done`, { recursive: true, mode: 0o700 });
      for (const folder of [dir, `${dir}-done`, `${dir}-dead`]) this.restoreKeys(folder, key);
    }
    this.firstNew = this.next;
    this.drainAll();
  }

  add(item: T) {
    const id = this.key?.(item);
    if (id && this.keys.has(id)) this.syncDir();
    else {
      try { this.write(this.next, item); this.laneBySeq.set(this.next++, this.lane?.(item) ?? ""); }
      catch (e) {
        if (id && this.key) this.restoreKeys(this.dir, this.key);
        throw e;
      }
      if (id) this.keys.add(id);
    }
    this.drainAll();
  }

  // One drain loop per lane that has pending items; a running lane's loop picks up its new items itself.
  private drainAll() {
    for (const lane of new Set(this.seqs().map((seq) => this.laneOf(seq)))) void this.drain(lane);
  }

  private laneOf(seq: number): string {
    if (!this.lane) return "";
    let lane = this.laneBySeq.get(seq);
    if (lane === undefined) {
      try { lane = this.lane(JSON.parse(readFileSync(this.file(seq), "utf8"))); }
      catch { lane = ""; } // the drain buries an unreadable file
      this.laneBySeq.set(seq, lane);
    }
    return lane;
  }

  private restoreKeys(folder: string, key: (item: T) => string | undefined) {
    if (!existsSync(folder)) return;
    for (const file of readdirSync(folder).filter((f) => f.endsWith(".json"))) {
      let item: T;
      try { item = JSON.parse(readFileSync(`${folder}/${file}`, "utf8")); }
      catch { continue; } // The normal drain handles an unreadable pending item.
      const id = key(item);
      if (id) this.keys.add(id);
      if (folder === `${this.dir}-done`) this.next = Math.max(this.next, parseInt(file, 10) + 1);
      if (id && folder === `${this.dir}-dead`) queueMicrotask(() => {
        try { this.lost?.(item); }
        catch (e) { console.error(`fm-imessage: ${this.name} restored lost notice failed: ${brief(e)}`); }
      });
    }
  }

  private seqs(): number[] {
    return readdirSync(this.dir).filter((f) => /^\d+\.json$/.test(f)).map((f) => parseInt(f, 10)).sort((a, b) => a - b);
  }

  private file(seq: number): string {
    return `${this.dir}/${seq}.json`;
  }

  private write(seq: number, item: T) {
    const tmp = `${this.file(seq)}.tmp`;
    const fd = openSync(tmp, "w", 0o600);
    try {
      writeSync(fd, JSON.stringify(item));
      fsyncSync(fd);
    } finally {
      closeSync(fd);
    }
    renameSync(tmp, this.file(seq));
    this.syncDir();
  }

  private syncDir() {
    const dir = openSync(this.dir, "r");
    try {
      fsyncSync(dir);
    } finally {
      closeSync(dir);
    }
  }

  private bury(seq: number, e: unknown): boolean {
    try {
      const dead = `${this.dir}-dead`;
      mkdirSync(dead, { recursive: true, mode: 0o700 });
      renameSync(this.file(seq), `${dead}/${Date.now()}-${seq}.json`);
      this.laneBySeq.delete(seq);
      console.error(`fm-imessage: ${this.name} ${seq} cannot be delivered, moved to ${dead}/: ${brief(e)}`);
      return true;
    } catch (x) {
      console.error(`fm-imessage: ${this.name} ${seq} could not be moved to the dead-letter folder: ${brief(x)}`);
      return false;
    }
  }

  private noteReceipt(seq: number, item: T, outcome: ReceiptOutcome) {
    if (!this.receipt) return;
    try { this.receipt(seq, item, outcome); }
    catch (e) { console.error(`fm-imessage: ${this.name} ${seq} receipt failed: ${brief(e)}`); }
  }

  private async drain(lane: string) {
    if (this.busy.has(lane)) return;
    this.busy.add(lane);
    const first = () => this.seqs().find((seq) => this.laneOf(seq) === lane);
    let head: number | undefined;
    let attempt = 0;
    try {
      for (let seq = first(); seq !== undefined; seq = first()) {
        if (seq !== head) [head, attempt] = [seq, 0];
        let item: T | undefined;
        try {
          try {
            item = JSON.parse(readFileSync(this.file(seq), "utf8"));
          } catch (e) {
            throw Object.assign(new Error(`unreadable queue file: ${brief(e)}`), { permanent: true });
          }
          await this.deliver(item as T, (next) => {
            this.write(seq, next);
            item = next;
          }, seq < this.firstNew);
          this.noteReceipt(seq, item as T, "delivered");
          if (this.key?.(item as T)) renameSync(this.file(seq), `${this.dir}-done/${seq}.json`);
          else unlinkSync(this.file(seq));
          this.laneBySeq.delete(seq);
        } catch (e) {
          if (permanent(e) && this.bury(seq, e)) {
            if (item !== undefined) {
              this.noteReceipt(seq, item, "failed-dead");
              try { this.lost?.(item); } catch (x) { console.error(`fm-imessage: ${this.name} ${seq} lost notice failed: ${brief(x)}`); }
            }
            continue;
          }
          // Capped exponential backoff with jitter, so retries spread out.
          const wait = Math.min(60 * this.retryMs, this.retryMs * 2 ** attempt++) * (0.5 + Math.random() / 2);
          console.error(`fm-imessage: ${this.name} ${seq} failed (try ${attempt}), next try in ${(wait / 1000).toFixed(1)} s: ${brief(e)}`);
          await Bun.sleep(wait);
        }
      }
    } finally {
      this.busy.delete(lane);
    }
  }
}

// Runs `send(dup)` and logs the text when it answered ok. A key that already sent this text today skips the send,
// or with `alone` (a photo travels on its own) runs `send(true)` so the caller drops the text. A bare photo is not deduped or logged.
export function sendOnce(dir: string, o: Send & { alone?: boolean }, send: (dup: boolean) => Response): Response {
  if (!o.text) return send(false);
  if (alreadySent(dir, o)) return o.alone ? send(true) : new Response(`skipped: key ${o.key} already sent this content to the owner today; nothing queued\n`);
  // A keyless repeat inside 30 minutes is noise (the slk digest burst); a desk answer never is.
  if (!o.key && !o.alone && o.sender !== "desk") {
    const mins = recentNoKey(dir, o.text);
    if (mins !== undefined) return new Response(`skipped: the same text went to the owner ${mins} minutes ago; nothing queued\n`);
  }
  const res = send(false);
  if (res.ok) logSend(dir, o);
  return res;
}

// sendOnce that runs `record` only after a send answered ok, so a deduped or refused send leaves no row.
export function sendRecorded(dir: string, o: Send & { alone?: boolean }, record: () => void, send: (dup: boolean) => Response): Response {
  return sendOnce(dir, o, (dup) => {
    const res = send(dup);
    if (res.ok) record();
    return res;
  });
}

// The topic key of a /send request: undefined without one, or the 400 refusing a malformed one.
export function keyOf(req: Request): string | undefined | Response {
  const key = req.headers.get("x-fm-key")?.trim() || undefined;
  if (key && !KEY_PATTERN.test(key)) return new Response("nothing queued: --key needs 1 to 64 letters, digits, . _ : -\n", { status: 400 });
  return key;
}

// The desk's view of the log: whether a keyed text went out today, and a record of one that did.
export const deskLog = (dir: string) => ({
  sent: (key: string | undefined, text: string) => alreadySent(dir, { key, text }),
  record: (key: string | undefined, text: string) => logSend(dir, { key, sender: "desk", text }),
  report: (text: string) => logSend(dir, { sender: "desk", text }),
});

type Spot = { id: string; space: string; line?: string };

// The target, destination and send of /send and /image after the text is checked: a refused target is a 400 and queues nothing;
// the replyTarget row is written only for a threaded send that went out ok.
export function sendReply<T extends Spot>(o: {
  recent: T[]; params: URLSearchParams; proactive?: T; muted: boolean; dir: string; sender: string; text: string; alone: boolean;
  key: () => string | undefined | Response; record: (row: ReturnType<typeof routeRow>) => void; queue: (target: T | undefined, destination: T, dup: boolean) => Response;
}): Response {
  return withTarget(o.recent, o.params, (target) => {
    const destination = target ?? o.proactive;
    if (!destination) return new Response("no direct text from the owner yet; he must text the line first\n", { status: 503 });
    if (o.muted) return new Response("nothing queued: muted\n", { status: 503 });
    const key = o.key();
    if (key instanceof Response) return key;
    const record = () => { if (target && !o.params.has("no-thread")) o.record(routeRow(target, o.params)); };
    return sendRecorded(o.dir, { key, sender: o.sender, text: o.text, alone: o.alone }, record, (dup) => o.queue(target, destination, dup));
  });
}
