// Two-way iMessage between the owner and Firstmate over the transports that FM_IMESSAGE_TRANSPORTS lists in order:
//   photon (the default), the line of a Photon Spectrum project, and bluebubbles, self-hosted BlueBubbles servers on
//   Macs (bluebubbles.ts). See routes for outbound transport selection and docs/imessage.md for the routing contract.
// Inbound routing: docs/imessage.md#what-it-does. Save each request before transport acknowledgement.
// Outbound: POST text to http://127.0.0.1:$FM_IMESSAGE_PORT/send (the fm-imessage command does this).
//   The text goes to a durable outbox (outbox.ts) and the answer comes once it is on disk; one loop sends the outbox
//   in order, as plain messages by default, and tries again with backoff while the upstream
//   fails. Measured on the free shared line: plain sends into the owner's own conversation work, while a
//   conversation the service opened itself was refused. That text's conversation and message ids are kept in the
//   state directory, so a restart can still reach him.
// Photos: POST a multipart form to /image (fm-imessage --image). image.ts checks and downscales it, and the file waits in
//   the state directory while its outbox item is delivered. Photon only: the bridge has no BlueBubbles attachment send.
// Voice: a voice memo or audio attachment is saved, then transcribed by local whisperx (transcribe.ts). The note reads
//   "[voice memo, Ns] <words>" and the saved path, or the path and "transcription failed". Sends are not held up by it;
//   the next inbound message waits for it.
// Location: when he shares his location with the Photon line in Find My, GET /location (the fm-location command).
// Edits: spectrum-ts drops the Photon line's message.edited events, so the bridge reads them from that line's own
//   client and files each edit as a new note, "[edited] <new text> (was: <old text>)".
// Cards: POST card JSON to /card (fm-imessage --card). The bubble is a Spectrum app card that opens
//   FM_IMESSAGE_CARD_URL/c/<token>, which a second, card-only listener on 127.0.0.1:FM_IMESSAGE_CARD_PORT serves
//   (cards.ts). A pick files "[iMessage card pick] <key>: <choice>" and edits the bubble in place.
// Instagram: with INSTAGRAM_DM_BACKEND=graph, that listener also takes Meta's DM webhook on /instagram/webhook
//   (instagram-webhook.ts).
// Runs as the systemd --user service fm-imessage (docs/imessage.md). Docs: https://photon.codes/docs/spectrum-ts
import { cleanText, statusLine } from "./clean.ts";
import { directSend, type DirectSender } from "./direct-send.ts";
import { AsyncLocalStorage } from "node:async_hooks";
import { appendFileSync, closeSync, existsSync, fsyncSync, mkdirSync, openSync, readdirSync, readFileSync, mkdtempSync, realpathSync, renameSync, rmSync, statSync, truncateSync, writeFileSync, writeSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";
import { Database } from "bun:sqlite";
import type { AdvancedIMessage, EventTypeMap } from "@photon-ai/advanced-imessage/grpc";
import { app as appCard, attachment, edit, Spectrum } from "spectrum-ts";
import { imessage } from "spectrum-ts/providers/imessage";
import { DEFAULT_HOME_ZONE, ZoneFollower } from "./zone.ts";
import { BlueBubbles } from "./bluebubbles.ts";
import { photonProjectSecret } from "./photon-secret.ts";
import { cardLayout, cardRoutes, Cards, letter, type Layout, parseCard, type Stored } from "./cards.ts";
import { MIN_SECRET, WEB_MARK, webchatRoutes } from "./webchat.ts";
import { authorizedWritePath, createBurst, FRONT_TIMEOUT_REPLY, steChecked, TURN_MAX_MS, timeOutTurn, typingOutlivesTurn, withDeadline, type BasicAnswer, basicAnswer, bubbles, compactChat, describe, type DeskProc, DeskTiming, deskInput, directApi, deskPrompt, failover, handoffPrompt, handoffTarget, inbound, type LineMessage, localCommand, notSent, type Route, readDesk, type Saveable, type Secondmate, mateStatusLines, secondmates, socialOnly, spawnDesk, guardedText, approvalContext, typingPause, voiceAnswer, voicePrompt, type VoiceSource } from "./desk.ts";
import { sizeView } from "./desk.ts";
import { OUTCOME_MAX, settleOutcome } from "./desk-outcome.ts";
import { type DispatchModel, dispatchSelection, loadDispatchModels } from "./dispatch-policy.ts";
import { answerStatus, type FrontInput, type FrontIntent, type FrontResult, loadFrontRedactor, runFront } from "./front.ts";
import { readingEvent } from "./desk-actions.ts";
import { confirmedOffer, reviewOffer, type Confirmed, type Proposal } from "./proposal.ts";
import { deliveryId, deskMayAct, deskRequestMarker, directChat, MATE_MESSAGE_LABEL, mateInboxHas, mayNotice, messageMate, relayNotice, relayTarget, relayTargetCurrent, sendMateTask } from "./relay.ts";
import { ACK_GUID_PREFIX, createSessionTurn, sessionMayAct, TASK_GUID_PREFIX } from "./desk-session-turn.ts";
import { runSubagent } from "./subagent.ts";
import { ImageError, type Picture, type PreparedImage, prepareImage } from "./image.ts";
import { instagramWebhook } from "./instagram-webhook.ts";
import { type Kind, Memory } from "./memory.ts";
import { RexWatch, watchStrandedWake } from "./rex-watch.ts";
import { type Action, collectSessions, rateLimit, StuckWatch } from "./stuck-watch.ts";
import { paneIO, readRexPane } from "./desk-pane.ts";
import { listScripts, runScript } from "./desk-scripts.ts";
import { claim, claimHolder, claimsDir, deskActions } from "./desk-claim.ts";
import { brief, deskLog, heartbeat, keyOf, logReceipt, ownership, permanent, probeKit, Queue, sendReply, standbyChecks, transient, Turns, type ReceiptOutcome } from "./outbox.ts";
import { contentHash, openThreadSenders } from "./sender-log.ts";
import { keptTexts, withTarget } from "./reply-target.ts";
import { decodeHeic } from "./heic.ts";
import { listenFrom, run, transcribe } from "./transcribe.ts";
import { loadErrands, parseErrandCommand, reminder, runErrand, saveErrands, stepErrands } from "./errands.ts";
import { describePlaces, digest, insideAny, isUrgent, loadHeld, loadPlaces, metersBetween, parseQuietCommand, PLACE_RADIUS_M, saveHeld, savePlaces, type HeldText, type LocationPoint, type QuietCommand } from "./quiet-places.ts";
import { clearMacVisit, loadMac, parseMacCommand, runMac, saveMac, stepHome, type MacCommand, type MacState } from "./mac-tasks.ts";
import { commuteBrief, destinationPlaces, detectTrip, loadCommute, renderBrief, saveCommute } from "./commute.ts";


let stopping = false;
const children = new Set<Bun.Subprocess>();
function track<T extends Bun.Subprocess>(proc: T): T {
  children.add(proc);
  void proc.exited.finally(() => children.delete(proc));
  return proc;
}

async function stop() {
  if (stopping) return;
  stopDeskTyping?.();
  for (const controller of v2Jobs.values()) controller.abort();
  for (const timer of deadlineTimers.values()) clearTimeout(timer);
  if (commandTypingSpace) typing(commandTypingSpace, false);
  stopping = true;
  const running = [...children];
  for (const proc of running) proc.kill("SIGTERM");
  await Promise.race([Promise.all([deskTypingPending, ...running.map((proc) => proc.exited)]), Bun.sleep(2000)]);
  await Bun.sleep(500); // senders that already connected read their 503 "stopping" before the process ends
  for (const proc of children) proc.kill("SIGKILL");
  // Reap killed children, but do not let a stuck child hold the bridge open.
  await Promise.race([Promise.all([...children].map((proc) => proc.exited)), Bun.sleep(500)]);
  process.exit(0);
}
process.on("SIGTERM", () => void stop());
process.on("SIGINT", () => void stop());

function persistLatest(path: string, text: string) {
  try {
    writeFileSync(`${path}.tmp`, text, { mode: 0o600 });
    renameSync(`${path}.tmp`, path);
  } catch (e) {
    log("persist the latest text")(e);
  }
}
const env = process.env;
const need = (name: string) => env[name] || (() => { throw new Error(`fm-imessage: ${name} is not set`); })();
// Spectrum has no request-timeout option. Scope this wrapper to startup so token renewals keep their own deadlines.
const photonRequests = new AsyncLocalStorage<{ active: boolean }>();
const fetchRequest = globalThis.fetch;
globalThis.fetch = Object.assign((input: RequestInfo | URL, init?: RequestInit) => {
  if (!photonRequests.getStore()?.active) return fetchRequest(input, init);
  const signal = init?.signal ?? (input instanceof Request ? input.signal : undefined);
  const timeout = AbortSignal.timeout(3000);
  return fetchRequest(input, { ...init, signal: signal ? AbortSignal.any([signal, timeout]) : timeout });
}, fetchRequest);
const OWNER = need("FM_IMESSAGE_OWNER");
const FM_HOME = need("FM_HOME");
const INBOX = env.FM_INBOX_CMD || `${FM_HOME}/bin/fm-inbox.sh`;
const PORT = Number(env.FM_IMESSAGE_PORT || 8765);
const TRANSPORTS = (env.FM_IMESSAGE_TRANSPORTS || "photon").split(/\s+/).filter(Boolean);
const DESK_PROVIDER = env.FM_IMESSAGE_DESK_PROVIDER || "omp";
const DESK_MODEL = env.FM_IMESSAGE_DESK_MODEL || "claude-haiku-5-5";
const DESK_REASONING = env.FM_IMESSAGE_DESK_REASONING || "off";
const DESK_V2 = env.FM_IMESSAGE_DESK_V2 === "true";
// One long-lived omp session keeps the whole chat; false keeps the one-shot V2 loop.
const DESK_SESSION = DESK_V2 && env.FM_IMESSAGE_DESK_SESSION === "true";
// The desks vetted for direct answers; any other provider and model hands every request to Firstmate. The wafer desk is the owner's order of 2026-12-03. FM_IMESSAGE_DESK_VETTED adds host-chosen "provider model" entries, comma-separated.
const DESK_VETTED = ["omp claude-haiku-5-5", "inception mercury-3", "wafer DeepSeek-V4.1-Flash-1017", ...(env.FM_IMESSAGE_DESK_VETTED || "").split(",").map((desk) => desk.trim())].includes(`${DESK_PROVIDER} ${DESK_MODEL}`);
const SUPERVISOR_MODEL = env.FM_IMESSAGE_SUPERVISOR_MODEL || "";
const DIRECT_API = directApi(env, DESK_PROVIDER, DESK_MODEL);
const DESK_PROMPT = deskPrompt(env.FM_IMESSAGE_OWNER_NAME || "the owner", DESK_MODEL, SUPERVISOR_MODEL);
// Only the test suite may override the short quiet period and the burst cap.
const QUIET_MS = env.FM_IMESSAGE_TEST === "1" && env.FM_IMESSAGE_TEST_QUIET_MS ? Number(env.FM_IMESSAGE_TEST_QUIET_MS) : 350;
const MAX_WAIT_MS = env.FM_IMESSAGE_TEST === "1" && env.FM_IMESSAGE_TEST_MAX_WAIT_MS ? Number(env.FM_IMESSAGE_TEST_MAX_WAIT_MS) : 2000;
const ACK_MS = 8000;
const STALE_MS = env.FM_IMESSAGE_TEST === "1" && env.FM_IMESSAGE_TEST_STALE_MS ? Number(env.FM_IMESSAGE_TEST_STALE_MS) : 300_000; // an unanswered v2 text is re-noted to Firstmate after this
const STALE_MAX_AGE_MS = 7_200_000; // a restart does not re-note a text older than this
const TYPING_MAX_MS = 45_000; // a typing bubble with no send behind it reads as a hang, so it never runs longer than this
const RETRY_MS = Number(env.FM_IMESSAGE_RETRY_MS || 1000); // the first retry step of the outbox and the downloads
const REACT_MAX_MS = Number(env.FM_IMESSAGE_REACT_MAX_MS || 120_000); // a tapback older than this is dropped, not retried
const HELD_CHECK_MS = env.FM_IMESSAGE_TEST === "1" && env.FM_IMESSAGE_TEST_HELD_CHECK_MS ? Number(env.FM_IMESSAGE_TEST_HELD_CHECK_MS) : 60_000; // how often a held set re-checks the location
const LOCATION_ENABLED = env.FM_IMESSAGE_LOCATION_FEATURES === "true";
// Every time sent to the owner is shown in the zone of his shared location, or the home zone (docs/imessage.md#time-zone-follow).
// A fresh read per refresh: the schedules view also asks for the zone, and a cached fix hides a travel or return.
const ZONE_HYSTERESIS_MS = env.FM_IMESSAGE_TEST === "1" && env.FM_IMESSAGE_TEST_ZONE_HYSTERESIS_MS !== undefined ? Number(env.FM_IMESSAGE_TEST_ZONE_HYSTERESIS_MS) : undefined;
const zoneFollower = new ZoneFollower(env.FM_IMESSAGE_HOME_TZ || DEFAULT_HOME_ZONE, () => locationNow(true), undefined, ZONE_HYSTERESIS_MS);
const zoneNow = () => zoneFollower.refresh();
if (LOCATION_ENABLED) setInterval(() => void zoneFollower.refresh(), 300_000).unref();
const COMMUTE_POLL_MS = LOCATION_ENABLED ? Number(env.FM_IMESSAGE_COMMUTE_POLL_MS || 60_000) : 0;
const LOCATION_MAX_AGE_MS = 300_000; // an older Find My fix decides neither a hold nor a release
// systemd's StateDirectory= sets STATE_DIRECTORY; the directory is private to the account.
const STATE = env.STATE_DIRECTORY || `${env.HOME}/.local/state/fm-imessage`;
const LATEST_FILE = `${STATE}/latest`;
const DESK_DIR = `${STATE}/desk`; // empty cwd: no project context files load
const DESK_LOG = `${STATE}/desk.log`; // what the desk did, for Firstmate to read
const ATTACH_DIR = `${STATE}/attachments`; // his files, for Firstmate to open
const MEMORY_DIR = `${STATE}/memory`; // the desk's memory: the whole chat, word for word (memory.ts)
const OUTBOX_DIR = `${STATE}/outbox`; // sends and tapbacks not delivered yet, one file each (outbox.ts)
const OUTBOX_RECEIPTS = `${OUTBOX_DIR}-receipts.jsonl`; // one delivery receipt per outbox item, delivered or dead-lettered
const READS_DIR = `${STATE}/reads`; // his texts taken in whose read receipt is not sent yet
const DOWNLOADS_DIR = `${STATE}/downloads`; // his messages with an attachment not saved yet
const OUTGOING_DIR = `${STATE}/outgoing`; // photos for the outbox, until every bubble of their item is sent
const CARD_URL = env.FM_IMESSAGE_CARD_URL?.replace(/\/+$/, ""); // cards are off without it
const CARD_PORT = Number(env.FM_IMESSAGE_CARD_PORT || 8767);
const WEB_PORT = Number(env.FM_IMESSAGE_WEB_PORT || 0); // the web chat is off without it (webchat.ts)
const SENT_DIR = `${STATE}/sent`; // photos sent to him, kept for the web chat to show
const listen = listenFrom(env, track); // voice memos and audio attachments are transcribed here (transcribe.ts)
// See docs/imessage.md#mute for the mute contract.
const muted = () => existsSync(`${STATE}/muted`);
const cards = CARD_URL ? new Cards(`${STATE}/cards`) : undefined; // one file per card, token as its name
const IG_MISSING = ["INSTAGRAM_GRAPH_APP_SECRET", "INSTAGRAM_GRAPH_VERIFY_TOKEN"].filter((name) => !env[name]);
if (env.INSTAGRAM_DM_BACKEND === "graph" && IG_MISSING.length) console.error(`fm-imessage: the Instagram webhook is off: set ${IG_MISSING.join(" and ")}`);
// Meta's DM webhook, on the card listener (instagram-webhook.ts); off unless the graph backend is fully set.
const igWebhook = env.INSTAGRAM_DM_BACKEND === "graph" && !IG_MISSING.length ? instagramWebhook({
  appSecret: env.INSTAGRAM_GRAPH_APP_SECRET!,
  verifyToken: env.INSTAGRAM_GRAPH_VERIFY_TOKEN!,
  operator: env.INSTAGRAM_DM_OPERATOR || "",
  log: env.INSTAGRAM_DM_LOG || `${env.INSTAGRAM_DM_DIR || `${env.HOME}/.local/state/instagram-dm`}/messages.jsonl`,
  notify: (env.INSTAGRAM_DM_NOTIFY || "").split(/\s+/).filter(Boolean),
  say: (line) => console.log(`fm-imessage: ${line}`),
}) : undefined;
for (const dir of [STATE, DESK_DIR, ATTACH_DIR, OUTGOING_DIR, SENT_DIR]) mkdirSync(dir, { recursive: true, mode: 0o700 });
const recent: Ref[] = []; // his last texts, newest last, for a threaded reply to one a few bubbles up
const said = new Map<string, string>(); // his last 100 texts by message id, for the "was:" part of an edit note
// One line for a transient upstream failure; the whole error, with its stack, for anything else.
const log = (what: string) => (e: unknown) =>
  transient(e) ? console.error(`fm-imessage: ${what}: ${brief(e)}`) : console.error(`fm-imessage: ${what}:`, e);
const trace = (id: string, event: string) => {
  try { appendFileSync(DESK_LOG, `${new Date().toISOString()} ${id} ${event}\n`, { mode: 0o600 }); }
  catch (e) { log("trace")(e); }
};
let commandTypingTimer: NodeJS.Timeout | undefined;
let commandTypingSpace: LineMessage["space"] | undefined;
// Typing bubbles are best effort: an error is logged and never fails or delays a send.
const typing = (space: LineMessage["space"] | undefined, on: boolean, id = latestRef?.id ?? "command") => {
  if (!space) return;
  clearTimeout(commandTypingTimer);
  commandTypingSpace = on ? space : undefined;
  if (on) commandTypingTimer = setTimeout(() => typing(space, false, id), ACK_MS);
  deskTypingPending = deskTypingPending.then(async () => {
    if (!stopping || !on) {
      await (on ? space.startTyping() : space.stopTyping());
      trace(id, on ? "typing-start" : "typing-stop");
    }
  }).catch(log(on ? "start typing" : "stop typing"));
};
// This service is the memory's one writer: only the slot that owns the line builds it, after the ownership gate.
let memory!: Memory;
const memoryByRequest = new Map<string, number>();
const desk = new DeskTiming(QUIET_MS, (current) => void (DESK_V2 ? runDeskV2() : runDesk(current)).catch((e) => {
  log("desk failed")(e);
  handoffPending();
}), undefined, MAX_WAIT_MS);
let deskRun: Bun.Subprocess | undefined;
let deskGeneration = 0;
const deskSession = crypto.randomUUID();
const deskCancelled = Object.assign(new Error("desk response cancelled"), { permanent: true, maybeSent: false });
let stopDeskTyping: (() => void) | undefined;
let deskTypingRequestId: string | undefined;
let deskTypingPending: Promise<unknown> = Promise.resolve();
let inboxStatus: Promise<{ status: string; statusOk: boolean } | void>;
const v2Jobs = new Map<string, AbortController>();
const deskTurns = new Turns();
const { models: v2Models, redact: v2Redact } = DESK_V2 ? await loadV2Context() : { models: [], redact: undefined };
const deskSafe = v2Redact && ((text: string) => frontContextText(v2Redact, text)); // the redacting filter the desk acts through; none means it may not act


// A message by its transport, conversation and message ids, which outlive a restart. An item queued before there
// were transports has no `line` and is Photon's.
type Ref = { line?: string; space: string; id: string };
// One outbox item for his text `id`: bubbles followed by an optional tapback; `done` counts sent bubbles.
// The first bubble threads to his text `reply` when set. A photo in `image` is bubble 0, before text bubbles.
// `kind` selects the memory author (Firstmate unless "desk"); `silent` omits the text memory record.
// `guid` identifies sends (BlueBubbles tempGuid) and deduplicates text memory. `at` is the queue time.
// `maybe` maps each transport to the chat where the current bubble or reaction may already exist.
// `since` records when the text attempt started.
// `card` is the token of a card to send, or to edit in place once it is out.
// `front` marks the front desk's reply to a work turn: it never answers the request it accompanies.
type Out = Ref & { proposal?: Proposal; react?: string; reacted?: boolean; bubbles?: string[]; image?: Picture; done?: number; reply?: string; kind?: Kind; silent?: boolean; guid?: string; at?: number; maybe?: Record<string, string>; since?: number; card?: string; requestId?: string; requests?: string[]; deskGeneration?: number; deskSession?: string; loop?: "v2"; front?: boolean; delegated?: true; sender?: string; ste?: true; probe?: true; lane?: string };
type Received = { requestId: string; text: string; authored?: string; ref: Ref; memoryId: number; firstmate: boolean; ownerDesk?: true; confirmation?: Confirmed; replyToUs?: boolean; threadTarget?: string; threadMate?: string; at?: number; loop?: "v2" };
type V2Plan = { front: Pick<Out, "requestId" | "requests">; intents: FrontIntent[]; mate?: Secondmate };
type Routing = Received & { route: "pending" | "handoff" | "desk" | "done"; out?: Out; handoffNote?: string; mutationPath?: string; v2?: V2Plan; responded?: true | string; social?: true; noted?: true; stale?: true; dismissed?: true };
type DeskResult = { answer: { bubbles: string[] } | { react: string; text?: string } | { handled: true }; target: Routing };
type RouteEvent = { received: Received } | { ids: string[]; route: Routing["route"]; out?: Out; handoffNote?: string; mutationPath?: string; social?: true } | { deskCancelled: true } | { ids: string[]; v2: V2Plan } | { ids: string[]; responded: true | string } | { ids: string[]; stale: true } | { ids: string[]; dismissed: true } | { replyTarget: string; space: string; by: "id" | "position" };
// Rolling deploy confirm (ownership.ts): one item through the outbox that reads from the transport and sends no text.
// It has its own lane, so a retrying text never holds it, and it reads the owner's latest text back from the transport.
const probe = probeKit<Ref, Out>(
  (ref, id) => outbox.add({ ...ref, requestId: id, requests: [], guid: id, probe: true, lane: "probe" }),
  (o) => lineOf(o)!.find(o).catch((e: unknown) => { if (!permanent(e)) throw e; }),
);
const ROUTING_LOG = `${STATE}/routing.jsonl`;
const directDesk = (ref: Ref) => DESK_SESSION && directChat.test(ref.space);
const deskOwnsInput = (item: Pick<Received, "ref" | "loop" | "requestId">) =>
  item.loop === "v2" && directDesk(item.ref) && !item.requestId.startsWith("web-");
const routing = new Map<string, Routing>();
const mateDeliveries = new Set<string>();
function quotedTarget(c: LineMessage["content"]): { id: string } | undefined {
  if (c.type === "reply") return c.target;
  if (c.type === "effect") return quotedTarget(c.content);
}
// The mate whose home or id the sender header names; the main home and unknown senders give none.
const mateOfSender = (sender: string | undefined) => sender ? secondmates(FM_HOME).find((m) => m.home === sender || m.id === sender)?.id : undefined;
const ownerBubbles = new Set<string>();
const isOwnerBubble = (id: string) => said.has(id) || ownerBubbles.has(id);
// The newest photo we sent, name and caption: the desk cannot see a picture, so a thread reply to one is read against this text.
// shortcut: one photo in memory, look the quoted photo up in the memory index when a reply to an older photo must resolve
let lastPicture: string | undefined;
const whoSent = (id: string) => {
  if (isOwnerBubble(id)) return "the owner";
  const sender = threadSenders?.find(id);
  return sender === undefined ? undefined : sender ? `us (sender ${sender})` : "us";
};
let routingRetry: NodeJS.Timeout | undefined;
const ackBurst = createBurst(); // one honest line per burst of texts
const deadlineTimers = new Map<string, NodeJS.Timeout>(); // one deadline per request; a fired entry stays so it never fires twice
const staleNoted = new Set<string>(); // one stale note per request
type Bubble = string | Picture;
// The last poll sent from this chat, so results need no guid in the conversation.
const POLLS = `${STATE}/polls.json`;
// A poll that offers a task keeps its proposal here until his answer closes it; the file survives a restart.
type PollRecord = { guid: string; title: string; proposal?: Proposal; at?: number };
function savePolls(change: (all: Record<string, PollRecord>) => void) {
  let all: Record<string, PollRecord> = {};
  try { all = JSON.parse(readFileSync(POLLS, "utf8")); } catch { /* first poll */ }
  change(all);
  writeFileSync(`${POLLS}.tmp`, JSON.stringify(Object.fromEntries(Object.entries(all).slice(-50))), { mode: 0o600 });
  renameSync(`${POLLS}.tmp`, POLLS);
}
function rememberPoll(space: string, guid: string, title: string, proposal?: Proposal) {
  savePolls((all) => { all[space] = { guid, title, ...(proposal && { proposal, at: Date.now() }) }; });
}
function closePollOffer(guid: string) {
  savePolls((all) => { for (const poll of Object.values(all)) if (poll.guid === guid) delete poll.proposal; });
}
function latestPoll(space: string) {
  try { return JSON.parse(readFileSync(POLLS, "utf8"))[space] as PollRecord | undefined; }
  catch { return; }
}
// One transport. `find` reads a message whole (with its attachments); `send` sends one bubble into a conversation,
// threaded to message `reply` when set; `home` is a conversation with him that works before he texts this transport;
// `latest` is his latest text on it.
type Line = {
  name: string;
  messages: AsyncIterable<LineMessage>;
  find(ref: Ref): Promise<LineMessage>;
  send(space: string, text: string, reply?: string, guid?: string, beforeSend?: () => void, sentId?: (id: string) => void): Promise<"accepted" | "reconciled">;
  sendImage?(space: string, picture: Picture, reply?: string): Promise<unknown>; // Photon only
  sendPoll?(space: string, title: string, choices: string[]): Promise<string>; // Photon only; returns the poll message guid
  sendCard?(space: string, url: string, layout: Layout, live?: boolean, session?: unknown): Promise<unknown>; // Photon only; returns the card session
  sent?(space: string, text: string, since: number): Promise<boolean>;
  react(ref: Ref, emoji: string, beforeSend: () => void): Promise<unknown>;
  markSeen?(id: string): void; // the bridge has handled message `id`; a transport that keeps its own seen-set stores it
  release?(id: string): void; // the bridge failed to handle message `id`; the transport may deliver it again
  home?: string;
  latest?: Ref;
  activate?(): void; // starts the transport's inbound side
};
let raw: AdvancedIMessage | undefined; // the Find My client (Photon only)
const lines: Line[] = [];
async function startLine(name: string): Promise<Line> {
  if (name === "bluebubbles") {
    // FM_BLUEBUBBLES_RELAYS: "url,VARIABLE" items, space-separated, in failover order. VARIABLE names the environment
    // service-environment variable that holds that relay's password.
    const relays = need("FM_BLUEBUBBLES_RELAYS").split(/\s+/).filter(Boolean).map((item) => {
      const [url = "", variable = ""] = item.split(",");
      return { url, password: need(variable) };
    });
    const bb = new BlueBubbles(relays, STATE, { trackPending: DESK_SESSION });
    // The relays post their webhooks to this address:port; bluebubbles.ts reads each message back with the password.
    const listen = new URL(`http://${need("FM_BLUEBUBBLES_WEBHOOK")}`);
    return {
      name,
      activate: () => { // the webhook port and the polling wait until this bridge owns the line
        Bun.serve({ hostname: listen.hostname, port: Number(listen.port), fetch: (req) =>
          stopping ? new Response("stopping\n", { status: 503 }) : bb.webhook(req) });
        bb.start();
      },
      messages: bb,
      find: (ref) => bb.message(ref.id),
      send: (space, text, reply, guid, beforeSend, sentId) => bb.send(space, text, reply, guid, beforeSend, sentId),
      sent: (space, text, since) => bb.sent(space, text, since),
      markSeen: (id) => bb.markSeen(id),
      release: (id) => bb.release(id),
      react: (ref, emoji, beforeSend) => bb.react(ref.space, ref.id, emoji, beforeSend),
      home: `iMessage;-;${OWNER}`,
    };
  }
  const startup = { active: true };
  const app = await photonRequests.run(startup, async () => {
    try {
      return await Spectrum({
        projectId: need("PHOTON_PROJECT_ID"),
        projectSecret: photonProjectSecret(env),
        providers: [imessage.config()],
      });
    } finally {
      startup.active = false;
    }
  });
  // Spectrum has no public accessor for the line's Advanced iMessage client, which owns Find My locations and the raw
  // message events with his edits; this reads its internal platform map (spectrum-ts 12.10). Recheck after a
  // spectrum-ts upgrade.
  const internals = Reflect.get(app, "__internal") as { platforms?: Map<string, { client?: { client?: AdvancedIMessage }[] }> } | undefined;
  raw = internals?.platforms?.get?.("imessage")?.client?.[0]?.client;
  if (!raw) console.warn("fm-imessage: no Advanced iMessage client in spectrum-ts internals; GET /location and edits are off until the bridge is updated for this spectrum-ts");
  const find = async (ref: Ref) => {
    const message = await (await imessage(app).space.get(ref.space)).getMessage(ref.id);
    if (!message) throw new Error(`message ${ref.id} not found`);
    return message;
  };
  const photon = raw;
  // A reply target that is gone sends the bubble unthreaded.
  const threadOf = async (space: string, reply?: string) => reply ? await find({ space, id: reply }).catch((e) => {
    if (!permanent(e)) throw e;
    console.error(`fm-imessage: reply target ${reply} gone, sending unthreaded: ${brief(e)}`);
  }) : undefined;
  return {
    name,
    messages: (async function* () {
      if (photon) void watchEdits(photon);
      for await (const [, message] of app.messages) yield message;
    })(),
    find,
    async send(space, text, reply, _guid, beforeSend, sentId) {
      const thread = await threadOf(space, reply);
      if (thread) {
        beforeSend?.();
        const sent = await thread.reply(text);
        if (sent?.id) sentId?.(sent.id);
      } else {
        const chat = await imessage(app).space.get(space);
        beforeSend?.();
        const sent = await chat.send(text);
        if (sent?.id) sentId?.(sent.id);
      }
      return "accepted" as const;
    },
    async sendImage(space, picture, reply) {
      const content = attachment(picture.path, { name: picture.name, mimeType: picture.mimeType });
      const thread = await threadOf(space, reply);
      return thread ? thread.reply(content) : (await imessage(app).space.get(space)).send(content);
    },
    // A card goes out once as an app bubble; with its card session, the same bubble is edited in place.
    async sendCard(space, url, layout, live, session) {
      const chat = await imessage(app).space.get(space);
      const content = appCard(url, { layout, ...(live === undefined ? {} : { live }) });
      if (!session) return Reflect.get((await chat.send(content)) ?? {}, "miniAppCardSession");
      // The edit reads only the target's card session, and its send replaces that with the next session.
      const target = { id: Reflect.get(session as object, "messageGuid"), direction: "outbound", content: { type: "app" }, miniAppCardSession: session };
      await chat.send(edit(content, target as never));
      return target.miniAppCardSession;
    },
    async sendPoll(space, title, choices) {
      if (!raw) throw new Error("Polls need the native Photon client.");
      return (await raw.polls.create(space, title, choices)).pollMessageGuid;
    },
    react: async (ref, emoji, beforeSend) => {
      const message = await find(ref).catch((e: unknown) => {
        throw Object.assign(e instanceof Error ? e : new Error(String(e)), { maybeSent: false });
      });
      beforeSend();
      return message.react(emoji);
    },
  };
}
const lineHealth = new Map<string, { connected: boolean; lastError?: string }>(TRANSPORTS.map((name) => [name, { connected: false }]));
const startups = TRANSPORTS.map((name) => {
  if (!["photon", "bluebubbles"].includes(name)) throw new Error(`fm-imessage: unknown transport ${name}`);
  const notReady = async (): Promise<never> => {
    throw Object.assign(new Error(`${name} is not ready`), { status: 503, maybeSent: false });
  };
  const line: Line = {
    name, find: notReady, send: notReady, react: notReady,
    ...(name === "photon" ? { sendCard: notReady, sendImage: notReady } : {}),
    messages: (async function* () {
      const ready = await started;
      if (!ready) return;
      try {
        for await (const message of ready.messages) {
          lineHealth.set(name, { connected: true });
          yield message;
        }
        lineHealth.set(name, { connected: false, lastError: "message stream ended" });
      } catch (e) {
        lineHealth.set(name, { connected: false, lastError: brief(e) });
        throw e;
      }
    })(),
  };
  lines.push(line);
  const started = startLine(name).then((ready) => {
    // Keep the lineHealth-tracking messages wrapper defined above instead of overwriting it with ready.messages.
    const { messages: _messages, ...rest } = ready;
    Object.assign(line, rest);
    lineHealth.set(name, { connected: true });
    return ready;
  }).catch((e) => {
    lineHealth.set(name, { connected: false, lastError: brief(e) });
    if (TRANSPORTS.length === 1) throw e;
    console.error(`fm-imessage: ${name} did not start, using the other transports: ${brief(e)}`);
  });
  return started;
});
// A slot bridge (rolling deploy, docs/imessage.md#rolling-deploys) waits here, connected but silent, until it owns the line.
if (env.FM_IMESSAGE_SLOT) {
  await ownership({
    state: STATE, slot: env.FM_IMESSAGE_SLOT, port: PORT, standbyPort: Number(env.FM_IMESSAGE_NEXT_PORT || 8766), line: startups[0],
    every: () => Promise.all(startups).then((ready) => { if (ready.includes(undefined)) throw new Error("a transport did not start"); }),
    say: (line) => console.log(`fm-imessage: ${line}`),
    checks: standbyChecks(env, () => readDesk(track(spawnDesk({ model: DESK_MODEL, provider: DESK_PROVIDER, reasoning: DESK_REASONING, voice: true, system: "Reply with the single word ok.", prompt: "ping", spent: 0, memoryDir: MEMORY_DIR, cwd: DESK_DIR, env })))),
  });
} else await startups[0];
const threadSenders = DESK_SESSION ? openThreadSenders(STATE) : undefined;
for (const ready of startups) void ready.then((line) => line?.activate?.()).catch((e) => console.error(`fm-imessage: could not start a transport's inbound side: ${brief(e)}`));
memory = new Memory(MEMORY_DIR, (system) => compactChat(system, () => stopping, track), log("memory"));
sizeView(memory, DESK_PROVIDER, DESK_PROMPT, handoffPrompt(secondmates(FM_HOME)));
for (const message of memory.msgs) if (message.requestId) memoryByRequest.set(message.requestId, message.i);
// A configured transport, including one whose startup has not completed.
const lineOf = (ref: Ref) => lines.find((line) => line.name === (ref.line ?? "photon"));
// A Ref on a transport; a Photon one has no `line`, the same as the items queued before there were transports.
const refOn = (name: string, space: string, id: string): Ref => (name === "photon" ? { space, id } : { line: name, space, id });
// Each transport's latest text, kept so a restart can still reach him: space, id and time, one per line.
// Photon keeps the file name it always had. A file without the time (the older format) counts as the oldest.
const latestFile = (name: string) => (name === "photon" ? LATEST_FILE : `${LATEST_FILE}-${name}`);
let latest: LineMessage | undefined; // his latest text on any transport: command typing and tapbacks go there
let latestRef: Ref | undefined; // the ids of `latest`, kept even when it cannot be fetched after a restart
let latestAt = -1;
let proactiveRef: Ref | undefined;
let proactiveAt = -1;
for (const name of TRANSPORTS) {
  for (const suffix of ["", "-direct"]) {
    const saved = Bun.file(`${latestFile(name)}${suffix}`);
    if (!(await saved.exists())) continue;
    const [space = "", id = "", time = ""] = (await saved.text()).trim().split("\n");
    const ref = refOn(name, space, id);
    const at = Number(time) || 0;
    if (!suffix) {
      const line = lineOf(ref);
      if (line) line.latest = ref;
      if (at > latestAt) [latestRef, latestAt] = [ref, at];
    }
    if (directChat.test(space) && at > proactiveAt) [proactiveRef, proactiveAt] = [ref, at];
  }
}

// Replay routing before a transport can release ownership. A torn final line was never acknowledged.
if (existsSync(ROUTING_LOG)) {
  const saved = readFileSync(ROUTING_LOG, "utf8");
  const rows = saved.split("\n");
  let torn = false;
  for (let i = 0; i < rows.length; i++) {
    if (!rows[i]) continue;
    try { applyRoute(JSON.parse(rows[i])); }
    catch (e) {
      if (i !== rows.length - 1) throw e;
      log("torn routing tail")(e);
      torn = true;
    }
  }
  if (torn) truncateSync(ROUTING_LOG, Buffer.byteLength(saved.slice(0, saved.lastIndexOf("\n") + 1)));
  else if (saved && !saved.endsWith("\n")) appendFileSync(ROUTING_LOG, "\n");
}
// His last texts come back from the log, so a --reply-id of a text from before this start still finds its text.
recent.push(...keptTexts(routing.values()));
const outbox = new Queue<Out>(OUTBOX_DIR, "outbox item", (o, save, replayed) => (o.probe ? probe.confirm(o) : cancelledByOptOut(o) ? Promise.resolve() : deliver(o, save, replayed)), RETRY_MS, lostDeskAnswer, (o) => o.requestId, outLane, outboxReceipt);
const downloads = new Queue<Ref>(DOWNLOADS_DIR, "attachment download", fetchAgain, RETRY_MS, (ref) => {
  if (!fileNote(`${ref.line ?? "photon"}-${ref.id}-lost`, `(an earlier attachment of message ${ref.id} could not be saved; the bridge gave up, so no path will follow)`)) {
    console.error(`fm-imessage: the inbox note for the lost attachment of message ${ref.id} failed`);
  }
});
// One read receipt per owner text, sent once the text is durable in routing. The keyed queue survives a restart and never repeats.
for (const f of existsSync(`${READS_DIR}-done`) ? readdirSync(`${READS_DIR}-done`) : []) {
  const done = `${READS_DIR}-done/${f}`;
  if (Date.now() - statSync(done).mtimeMs > 7 * 86_400_000) rmSync(done, { force: true });
}
const reads = new Queue<Ref>(READS_DIR, "read receipt", async (ref) => {
  const line = lineOf(ref);
  if (!line) throw Object.assign(new Error(`transport ${ref.line} is not set`), { permanent: true });
  await (await line.find(ref)).read();
  trace(ref.id, "read");
}, RETRY_MS, undefined, (ref) => `${ref.line ?? "photon"}-${ref.id}`);
for (const item of routing.values()) {
  ensureRemembered(item);
  // A text from before the start goes to Firstmate: a resumed desk session carries old context and must not act on it.
  if (item.route === "pending") recordRoute({ ids: [item.requestId], route: "handoff" });
  if (item.route === "done") watchStale(item.requestId);
}
flushRoutes();
scheduleDeadlines();
// Held texts from before a restart: resume the leave-check now.
if (loadHeld(STATE).length) {
  // Off, the bridge cannot see that he left; releasing them is a delivery decision this switch does not make.
  if (LOCATION_ENABLED) { scheduleHeldCheck(); void checkHeld(); }
  else console.warn("fm-imessage: location features are off; held texts stay in held.json until location features are on");
}
if (!LOCATION_ENABLED) {
  try { clearMacVisit(STATE); } catch (e) { log("mac tasks")(e); }
}

// Stop a pending or running desk turn: he sent more, or Firstmate is active on the line.
function cancelDesk(keepTyping = false) {
  if (!keepTyping) stopDeskTyping?.();
  if (!deskRun) return;
  deskRun.kill();
  deskRun = undefined;
}

// POST /send-direct: the dead-man alarm path, a text with no desk turn (docs/imessage.md#direct-send).
const sendDirectRoute = directSend({ token: env.IMESSAGE_DIRECT_SEND_TOKEN, send: sendDirect, now: Date.now });

Bun.serve({
  hostname: "127.0.0.1",
  port: PORT,
  async fetch(req) {
    if (stopping) return new Response("stopping\n", { status: 503 });
    if (!localCommand(req.headers, PORT)) return new Response("forbidden\n", { status: 403 });
    const url = new URL(req.url);
    if (req.method === "GET" && url.pathname === "/health") {
      if (url.searchParams.get("transport") === "1") {
        const transports = Object.fromEntries(lineHealth);
        const ok = [...lineHealth.values()].some((h) => h.connected);
        return Response.json({ ok, transports }, { status: ok ? 200 : 503 });
      }
      return new Response("ok\n");
    }
    // The schedules collector shows times in the same zone as the bridge texts; the answer is only the zone name.
    if (req.method === "GET" && url.pathname === "/location-zone") return Response.json({ zone: await zoneNow() });
    if (req.method === "GET" && url.pathname === "/location") {
      if (!LOCATION_ENABLED) return new Response("Location features are off. Set crewship.imessage.location_features to true to enable them.\n", { status: 403 });
      if (!raw) return new Response("no location: it needs the photon transport and a spectrum-ts whose location client the bridge can reach\n", { status: 503 });
      try {
        return Response.json(await raw.locations.get(OWNER));
      } catch (e) {
        return new Response(`no location: ${e instanceof Error ? e.message : String(e)}; he shares it with the line in Find My\n`, { status: 503 });
      }
    }
    if (req.method === "POST" && url.pathname === "/send-direct") return sendDirectRoute(req);
    if (req.method === "POST" && url.pathname === "/probe") return latestRef ? probe.start(latestRef) : new Response("no latest text to read back from the transport\n", { status: 503 });
    if (req.method !== "POST" || !["/send", "/outcome", "/image", "/typing", "/react", "/card"].includes(url.pathname)) return new Response("not found", { status: 404 });
    if (muted()) return new Response("nothing queued: muted\n", { status: 503 });
    const ref = latestRef;
    if (!ref) return new Response("no text from the owner yet; he must text the line first\n", { status: 503 });
    // Supervisor activity cancels a legacy draft; only a confirmed response ends the deadline wait.
    if (!DESK_V2) {
      recordRoute({ deskCancelled: true });
      desk.firstmateActive();
      handoffPending();
      cancelDesk();
    }
    if (url.pathname === "/typing") {
      typing(latest?.space, true);
      return new Response("typing\n");
    }
    if (url.pathname === "/react") {
      const emoji = (await req.text()).trim();
      if (!emoji) return new Response("no emoji", { status: 400 });
      return queue({ ...ref, requests: [], react: emoji }, `tapback ${emoji}`);
    }
    if (url.pathname === "/card") {
      if (!cards) return new Response("nothing queued: cards are off; set FM_IMESSAGE_CARD_URL\n", { status: 503 });
      let card;
      try {
        card = parseCard(await req.text());
      } catch (e) {
        return new Response(`nothing queued: ${e instanceof Error ? e.message : String(e)}\n`, { status: 400 });
      }
      // Like a proactive text, a card goes to his latest direct chat. Only Photon can send an app bubble.
      const chat = proactiveRef;
      if (!chat || !lineOf(chat) || (card.app && !lineOf(chat)!.sendCard)) return new Response(`nothing queued: ${card.app ? "an app card needs his latest direct chat on the photon transport" : "no direct chat with him yet"}\n`, { status: 503 });
      if (muted()) return new Response("nothing queued: muted\n", { status: 503 });
      return queue({ ...chat, ...(DESK_V2 ? { requests: v2ResponseIds(chat) } : {}), card: cards.add(card, chat).token }, `card ${card.key}`);
    }
    // /image is a multipart form: the file `image` and the optional text `caption`, sent as bubbles after the photo.
    const form = url.pathname === "/image" ? await req.formData().catch(() => new FormData()) : undefined;
    const photo = form && await photoOf(form);
    if (photo instanceof Response) return photo;
    const rawText = form ? String(form.get("caption") ?? "") : await req.text();
    const sender = req.headers.get("x-fm-sender")?.trim() || undefined;
    if (url.pathname === "/outcome") return outcomeRoute(req, rawText.trim(), sender);
    const status = statusLine(rawText);
    if (status) return new Response(`nothing queued: this is a status line (${status}); write one plain-prose sentence for the owner\n`, { status: 422 });
    const parts = bubbles(cleanText(rawText));
    if (!parts.length && !photo) return new Response("empty message", { status: 400 });
    // ?reply=N targets his Nth latest text; ?reply-id=ID targets that exact message id. ?no-thread forces plain, even with an explicit target.
    const who = mateOfSender(sender) ?? sender ?? "main";
    return sendReply({ recent, params: url.searchParams, proactive: proactiveRef, muted: muted(), dir: STATE, sender: who, text: parts.join("\n\n"), alone: !!photo,
      key: () => keyOf(req), record: recordRoute,
      queue: (target, destination, dup) => queueSend({ destination, target, photo, parts: dup ? [] : parts, sender, plain: url.searchParams.has("no-thread") }) });
  },
});

// The request that an exact reply target (reply-id) quotes.
function quotedRoute(target: Ref | undefined, exact: boolean) {
  return target && exact ? [...routing.values()].find((item) => sameChat(item.ref, target) && item.ref.id === target.id) : undefined;
}

// Stages the photo and queues one /send or /image item to its destination.
function queueSend(o: { destination: Ref; target?: Ref; photo?: PreparedImage; parts: string[]; sender?: string; plain: boolean }) {
  const { destination, target, photo, parts } = o;
  const image = photo && stage(photo);
  const what = [image && `image ${image.name}${photo?.resized ? " (downscaled)" : ""}`, parts.length && `${parts.length} bubble(s)`].filter(Boolean).join(" and ");
  // A mate's text answers none of his texts. A reply answers only its target; any other main text answers the texts that arrived before it was queued.
  return queue({ ...destination, image, bubbles: parts,
    ...answeredBy(destination, target, o.sender),
    reply: o.plain ? undefined : target?.id, sender: o.sender }, what);
}

// The refusal that answers a report the desk may not review, or undefined.
function outcomeRefusal(report: string): Response | undefined {
  if (!report) return new Response("The report is empty.\n", { status: 400 });
  if (!deskSafe || !DESK_VETTED) return new Response("The desk review is unavailable.\n", { status: 503 });
  if (report.length > OUTCOME_MAX) return new Response("The report is too long.\n", { status: 413 });
  if (deskSafe(report) !== report) return new Response("The desk refused protected content.\n", { status: 422 });
}

// /outcome: the desk model reviews the report before the answer, then the route sends the text it chose. The answer is `sent`, `held: <reason>` or `dropped: <reason>`,
// and each report that is not sent writes one desk.log line with the reason (docs/imessage.md#front-desk-review). Text only.
async function outcomeRoute(req: Request, report: string, sender: string | undefined) {
  const url = new URL(req.url);
  const id = `outcome-${new Bun.CryptoHasher("sha256").update(report).digest("hex").slice(0, 8)}`;
  const refuse = async (res: Response) => {
    const reason = (await res.text()).trim();
    trace(id, `outcome-dropped: ${reason}`);
    return new Response(`dropped: ${reason}\n`, { status: res.status });
  };
  const refused = outcomeRefusal(report);
  if (refused) return refuse(refused);
  let quoted: Routing | undefined;
  const badTarget = withTarget(recent, url.searchParams, (target) => {
    quoted = quotedRoute(target, url.searchParams.has("reply-id"));
    return new Response();
  });
  if (!badTarget.ok) return refuse(badTarget);
  const mate = mateOfSender(sender);
  const source = mate ? `Second mate ${mate}` : !sender || sender === FM_HOME || sender === "main" ? "Firstmate" : "A worker";
  return settleOutcome({ source, text: report, quotedRequest: quoted?.authored ?? quoted?.text }, deskSafe!, askDesk, (event) => trace(id, event), (text) => {
    if (stopping) return new Response("stopping\n", { status: 503 });
    if (req.signal.aborted) return new Response("the caller left before the review ended\n", { status: 499 });
    return sendReply({ recent, params: url.searchParams, proactive: proactiveRef, muted: muted(), dir: STATE, sender: mate ?? sender ?? "main", text, alone: false,
      key: () => keyOf(req), record: recordRoute,
      queue: (target, destination, dup) => dup ? new Response("skipped: the same report went out today; nothing queued\n")
        : queue({ ...destination, bubbles: bubbles(text), ste: true, sender, ...answeredBy(destination, target, sender),
          reply: url.searchParams.has("no-thread") ? undefined : target?.id }, "report") });
  });
}

// A mate's text answers none of his texts. A reply answers only its target; any other main text answers the texts that arrived before it was queued.
function answeredBy(destination: Ref, target: Ref | undefined, sender: string | undefined): Pick<Out, "requests"> {
  return mateOfSender(sender) ? { requests: [] } : DESK_V2 ? { requests: v2ResponseIds(destination, target) }
    : target ? { requests: [...routing.values()].filter((r) => sameChat(r.ref, target) && r.ref.id === target.id).map((r) => r.requestId) } : {};
}

// Queues a direct text, like the stuck-watch owner text: to his latest direct chat, answering none of his texts.
async function sendDirect(text: string, imagePath?: string): ReturnType<DirectSender> {
  const chat = proactiveRef;
  if (!chat || !lineOf(chat)) return { status: 503, error: "no direct chat with him yet" };
  let image: Picture | undefined;
  if (imagePath) {
    if (!lineOf(chat)!.sendImage) return { status: 503, error: "photos need the photon transport" };
    try {
      image = stage(await prepareImage(readFileSync(imagePath), imagePath.split("/").pop()!));
    } catch (e) {
      return { status: 400, error: e instanceof ImageError ? e.message : "cannot read the image" };
    }
  }
  if (put({ ...chat, image, bubbles: bubbles(text), requests: [] })) return;
  if (image) rmSync(image.path, { force: true });
  return { status: 503, error: stopping ? "stopping" : "muted" };
}

// The photo of an /image request, checked and downscaled, or the refusal to answer with.
async function photoOf(form: FormData): Promise<PreparedImage | Response> {
  const file = form.get("image");
  if (!(file instanceof File)) return new Response("nothing queued: no image in the request\n", { status: 400 });
  if (!lines.some((line) => line.sendImage)) return new Response("nothing queued: photos need the photon transport, which is not running\n", { status: 503 });
  try {
    return await prepareImage(await file.bytes(), file.name);
  } catch (e) {
    if (e instanceof ImageError) return new Response(`nothing queued: ${e.message}\n`, { status: 400 });
    throw e;
  }
}
if (cards || igWebhook) {
  const routes = cards ? cardRoutes(cards, picked) : () => new Response("not found\n", { status: 404 });
  // This port is public through the tunnel: no debug page, and no error line that names a token. Meta's webhook
  // payloads pass 4 KiB, so the body limit is larger with the webhook on.
  Bun.serve({ hostname: "127.0.0.1", port: CARD_PORT, maxRequestBodySize: igWebhook ? 65536 : 4096, development: false,
    fetch: (req) => stopping ? new Response("stopping\n", { status: 503 })
      : igWebhook && new URL(req.url).pathname === "/instagram/webhook" ? igWebhook(req) : routes(req),
    error(e) {
      console.error(`fm-imessage: card page failed: ${brief(e).replace(/[A-Za-z0-9_-]{43}/g, "<token>")}`);
      return new Response("error\n", { status: 500 });
    } });
  if (cards) console.log(`fm-imessage: card pages on 127.0.0.1:${CARD_PORT} for ${CARD_URL}`);
  if (igWebhook) console.log(`fm-imessage: Instagram webhook on 127.0.0.1:${CARD_PORT}/instagram/webhook`);
}
// The web chat (docs/imessage.md#web-chat): loopback only, no sign-in of its own; the operator publishes this port only with `tailscale serve` or behind an access gateway that enforces sign-in on public requests.
if (WEB_PORT) {
  const web = webchatRoutes({ port: WEB_PORT, host: env.FM_IMESSAGE_WEB_HOST, msgs: () => memory.msgs, send: webSend, attachDir: ATTACH_DIR, sentDir: SENT_DIR });
  Bun.serve({ hostname: "127.0.0.1", port: WEB_PORT, maxRequestBodySize: 16384, development: false,
    fetch: (req) => stopping ? new Response("stopping\n", { status: 503 }) : web(req) });
  console.log(`fm-imessage: web chat on 127.0.0.1:${WEB_PORT}`);
  if ((env.WEB_ACCESS_PASSWORD ?? "").length < MIN_SECRET) console.warn(`fm-imessage: WEB_ACCESS_PASSWORD is unset or shorter than ${MIN_SECRET} characters, so the web chat cannot hide the password`);
}
// Alerts from Rex agent status (rex-watch.ts); off unless FM_IMESSAGE_REX_ALERTS=true. Read-only: only `rex-crew --agents` runs.
if (env.FM_IMESSAGE_REX_ALERTS === "true") {
  const list = (name: string, fallback: string) => (env[name] || fallback).split(/[\s,]+/).filter(Boolean);
  const watch = new RexWatch({
    alertOn: list("FM_IMESSAGE_REX_STATUSES", "done,blocked,idle"),
    debounceMs: Number(env.FM_IMESSAGE_REX_DEBOUNCE_MS || 20_000),
    skip: list("FM_IMESSAGE_REX_SKIP", "firstmate"),
  });
  let polling = false;
  setInterval(async () => {
    if (polling || stopping) return;
    polling = true;
    try {
      const run = Bun.spawn(["rex-crew", "--agents"], { stdout: "pipe", stderr: "ignore", timeout: 10_000 });
      const text = watch.poll(await new Response(run.stdout).text(), Date.now());
      const to = proactiveRef;
      if (text && to) put({ ...to, bubbles: [text], requests: [] });
      else if (text) console.log("fm-imessage: Rex alert dropped: no chat known yet");
    } catch (e) {
      log("Rex status poll")(e);
    } finally {
      polling = false;
    }
  }, Number(env.FM_IMESSAGE_REX_POLL_MS || 15_000));
  console.log("fm-imessage: Rex status alerts on");
}
// Stuck supervisors (stuck-watch.ts): bump the main session or a second mate that sits on a prompt or leaves its notes unread, then text the owner once.
// Read-only except the bump: it runs `rex-crew --agents` and `rex capture`. FM_IMESSAGE_STUCK_MS=0 turns it off.
const stuckMs = Number(env.FM_IMESSAGE_STUCK_MS ?? 900_000);
if (stuckMs > 0 && !Bun.which(env.FM_IMESSAGE_REX_BIN || "rex")) console.log("fm-imessage: stuck supervisor check off, Rex not found");
else if (stuckMs > 0) {
  const watch = new StuckWatch({ zone: () => zoneFollower.zone, stuckMs, graceMs: Number(env.FM_IMESSAGE_STUCK_GRACE_MS || 300_000), file: `${STATE}/stuck-watch.json` });
  let polling = false;
  setInterval(async () => {
    if (polling || stopping) return;
    polling = true;
    try {
      const mates = secondmates(FM_HOME);
      const limit = rateLimit(`${env.HOME}/.omp/stats.db`, Date.now());
      const sessions = await collectSessions({ home: FM_HOME, mates, agentsJson: await runRex(["rex-crew", "--agents"]), limit,
        readPane: (pane) => readRexPane(runRex, env.FM_IMESSAGE_REX_BIN || "rex", pane).catch(() => undefined) });
      for (const a of watch.poll(sessions, Date.now(), limit)) a.done(await runStuckAction(a, mates));
    } catch (e) {
      log("stuck check")(e);
    } finally {
      polling = false;
    }
  }, Number(env.FM_IMESSAGE_STUCK_POLL_MS || 60_000));
  console.log(`fm-imessage: stuck supervisor check on, after ${Math.round(stuckMs / 60_000)} min`);
}

// Runs one bump or owner text of the stuck watch; false when it did not go through (a bump comes again each poll until one goes through or the grace ends, an owner text on every poll).
async function runStuckAction(a: Action, mates: Secondmate[]): Promise<boolean> {
  try {
    if (a.kind === "owner") return !!proactiveRef && put({ ...proactiveRef, bubbles: [a.text], requests: [] });
    if (a.id === "main") return await noteMain(`stuck-${a.key}`, a.text, "desk");
    const mate = mates.find((m) => m.id === a.id);
    // A bump to a mate is fire-and-forget (a stable id per incident): the desk text is the escalation, not a reply wait.
    return !!mate && await spawnSender(mate, `${MATE_MESSAGE_LABEL} ${a.text}`, deliveryId(a.key)).exited === 0;
  } catch (e) {
    log("stuck check action")(e);
    return false;
  }
}
// Tells the owner once when the omp extension had to wake an idle main (rex-watch.ts).
const strandedWake = watchStrandedWake(`${FM_HOME}/state/.stranded-wake.log`, (text) => !!proactiveRef && put({ ...proactiveRef, bubbles: [text], requests: [] }));
console.log(`fm-imessage: listening on 127.0.0.1:${PORT}, latest text ${latest ? "restored" : latestRef ? "known by id" : "unknown"}`);
heartbeat({ env, port: PORT, turns: deskTurns, stopping: () => stopping });
if (latestRef) {
  const ref = latestRef;
  void startups[TRANSPORTS.indexOf(ref.line ?? "photon")]?.then((line) => line?.find(ref)).then((message) => {
    if (latestRef === ref) latest = message;
  }).catch(log("could not restore the latest text; sends still go to it"));
}

// Puts one item in the outbox and answers once the item is on disk.
function queue(item: Out, what: string) {
  if (!put(item)) {
    if (item.image) rmSync(item.image.path, { force: true });
    if (item.card) rmSync(`${STATE}/cards/${item.card}.json`, { force: true });
    return new Response(stopping ? "stopping\n" : "nothing queued: muted\n", { status: 503 });
  }
  return new Response(`queued ${what}; the bridge sends in order and retries while the upstream fails\n`);
}

// Saves a photo for the outbox. The file is synced to disk before the item that names it is queued.
function stage(photo: PreparedImage): Picture {
  const path = `${OUTGOING_DIR}/${crypto.randomUUID()}-${photo.name}`;
  const fd = openSync(path, "w", 0o600);
  try {
    writeSync(fd, photo.bytes);
    fsyncSync(fd);
  } finally {
    closeSync(fd);
  }
  return { path, name: photo.name, mimeType: photo.mimeType };
}

// Puts one item in the outbox with a client GUID of its own.
function put(item: Out) {
  if (stopping) return false;
  if (muted()) return false;
  const requests = item.requests ?? [...routing.values()].filter((r) => !r.responded && sameChat(r.ref, item)).map((r) => r.requestId);
  outbox.add({ guid: crypto.randomUUID(), at: Date.now(), ...item, requests });
  return true;
}

function finishDeskDelivery(o: Out) {
  if (o.front) return;
  const id = deskTypingRequestId;
  if (id && (o.requestId === id || o.requests?.includes(id))) stopDeskTyping?.();
}

function hasRestoredUnsentText(o: Out): boolean {
  return !!o.bubbles && (o.done ?? 0) < o.bubbles.length && o.deskSession !== deskSession;
}

function checkV2Delivery(o: Out) {
  if (muted()) throw deskCancelled;
  let latest: Routing | undefined;
  for (const item of routing.values()) {
    if (!sameChat(item.ref, o)) continue;
    if (item.loop !== "v2" || !item.responded || item.responded === o.guid) latest = item;
  }
  const ids = o.requests;
  if (!latest || !ids || !ids.includes(latest.requestId)) throw deskCancelled;
  for (const id of ids) {
    const item = routing.get(id);
    if (item?.responded && item.responded !== o.guid) throw deskCancelled;
  }
}

function checkDeskDelivery(o: Out) {
  if (o.loop === "v2") {
    checkV2Delivery(o);
    return;
  }
  if (o.guid?.startsWith(TASK_GUID_PREFIX) || o.guid?.startsWith(ACK_GUID_PREFIX)) {
    if (muted()) throw deskCancelled;
    return;
  }
  if (o.kind === "desk" && (o.deskGeneration !== deskGeneration || hasRestoredUnsentText(o))) throw deskCancelled;
}

// Opted out: a queued location reminder is dropped, never sent.
function cancelledByOptOut(o: Out) {
  return !LOCATION_ENABLED && /^(mac|errand)-arrival-/.test(o.requestId ?? "");
}

async function deliver(o: Out, save: (o: Out) => void, replayed: boolean) {
  if (stopping) throw new Error("bridge stopping");
  const kind = o.kind ?? "supervisor";
  if (o.card) return deliverCard(o, kind);
  if (o.done) recordResponse(o);
  const update = (next: Out) => { save(next); o = next; };
  update(await steChecked(o, { ...DIRECT_API, redact: v2Redact, split: bubbles }));
  const parts: Bubble[] = [...(o.image ? [o.image] : []), ...(o.bubbles ?? [])];
  if (parts.length && !o.guid) save((o = { ...o, guid: crypto.randomUUID() }));
  for (let i = o.done ?? 0; i < parts.length; i++) {
    const part = parts[i]!;
    if (i > 0 && typeof part === "string") {
      deliveryTyping(kind, true);
      await Bun.sleep(typingPause(part));
    }
    if (!await sendCurrentBubble(o, i, part, update, replayed ? undefined : threadSenders)) {
      lostDeskAnswer(o);
      break;
    }
    if (i === parts.length - 1) finishDeskDelivery(o);
    save((o = { ...o, done: i + 1, maybe: undefined, since: undefined }));
    recordResponse(o);
  }
  const text = deliveredText(o);
  if (o.image && text) lastPicture = text;
  const at = text === undefined ? undefined : remember(kind, text, `outbox-text-${o.guid}`);
  if (o.react) return deliverReaction(o, save);
  if (o.image) settleSent(o.image, at);
}

// A sent photo's staged file: kept for the web chat under its memory index, deleted otherwise.
function settleSent(image: { path: string; name: string }, at: number | undefined) {
  // shortcut: the web chat's copies are never pruned, add a retention sweep when the directory grows large
  if (WEB_PORT && at !== undefined && existsSync(image.path)) renameSync(image.path, `${SENT_DIR}/${at}-${image.name}`);
  else rmSync(image.path, { force: true });
}

async function sendCurrentBubble(o: Out, i: number, part: Bubble, save: (o: Out) => void, store: typeof threadSenders): Promise<boolean> {
  try {
    if (o.deskSession !== deskSession) checkDeskDelivery(o);
    if (latest && o.kind !== "desk" && !stopDeskTyping) typing(latest.space, false);
    await sendBubble(o, i, part, save, store);
    return true;
  } catch (e) {
    if (e !== deskCancelled) throw e;
    return false;
  }
}

function deliveryTyping(kind: Kind, on: boolean) {
  if (latest && kind !== "desk" && !stopDeskTyping) typing(latest.space, on);
}

function deliveredText(o: Out) {
  if (o.silent || !o.done) return;
  return [...(o.image ? [`[image: ${o.image.name}]`] : []), ...(o.bubbles ?? [])].slice(0, o.done).join("\n\n");
}

// One desk model call for the review of a report.
async function askDesk(prompt: string, system: string) {
  if (!deskSafe || !DESK_VETTED) throw new Error("The desk review is unavailable.");
  const proc = track(spawnDesk({ provider: DESK_PROVIDER, model: DESK_MODEL, reasoning: DESK_REASONING, system, prompt, spent: 0, memoryDir: MEMORY_DIR, cwd: DESK_DIR, env }));
  const { ok, drafted } = await readDesk(proc);
  if (!ok) throw new Error("The desk could not review the report.");
  return drafted;
}

async function deliverReaction(o: Out, save: (o: Out) => void) {
  // A tapback is best effort: when its transport stays down it is dropped, so it never holds the sends behind it.
  if (!o.reacted) {
    if (o.at === undefined) save((o = { ...o, at: Date.now() }));
    if (Date.now() - o.at! > REACT_MAX_MS) throw Object.assign(new Error(`tapback ${o.react} older than ${REACT_MAX_MS / 1000} s, dropped`), { permanent: true });
    const line = lineOf(o);
    if (!line) throw Object.assign(new Error(`transport ${o.line} is not set`), { permanent: true });
    try {
      await line.react(o, o.react!, () => {
        checkDeskDelivery(o);
        save({ ...o, maybe: { ...o.maybe, [line.name]: o.space } });
      });
    } catch (e) {
      if (notSent(e)) save(o);
      throw e;
    }
    trace(o.id, "transport-accepted");
    finishDeskDelivery(o);
    save((o = { ...o, reacted: true, maybe: undefined }));
  }
  if (o.kind === "desk") recordResponse(o);
  remember(o.kind ?? "supervisor", `tapback ${o.react} on message ${o.id}`);
}

// Sends a card's bubble. A link card is its page's URL as a plain text, which iMessage shows as a link preview from
// the page's Open Graph tags. An app card (`"app": true`) is a Spectrum app bubble, edited in place once it is out.
// An outage retries in order like a text. Any other failure (the plan or the line refuses app cards, for example)
// moves the item to the dead-letter folder, so the texts behind it go on, and files a note the first time. No error
// that names the token reaches a log.
async function deliverCard(o: Out, kind: Kind) {
  const card = cards?.read(o.card!);
  if (!card) throw Object.assign(new Error("the card's record is gone (expired)"), { permanent: true });
  if (card.sent && o.requests?.length !== 0) recordResponse(o);
  const line = lineOf(o);
  if (!line || (card.app && !line.sendCard)) throw Object.assign(new Error(`a card needs the ${card.app ? "photon" : o.line ?? "photon"} transport`), { permanent: true });
  if (card.sent && !card.session) {
    console.error(`fm-imessage: card ${card.key} has no card session, so its bubble stays as it was sent`);
    return;
  }
  const url = `${CARD_URL}/c/${card.token}`;
  try {
    let session;
    if (card.app) {
      session = await line.sendCard!(o.space, url, cardLayout(card), card.live, card.session);
      trace(o.id, card.sent ? "card-update-accepted" : "transport-accepted");
    } else {
      const outcome = await line.send(o.space, url, undefined, o.guid && `${o.guid}-0`);
      trace(o.id, outcome === "reconciled" ? "history-reconciled" : "transport-accepted");
    }
    cards!.save({ ...cards!.read(card.token)!, sent: true, session: session ?? card.session });
  } catch (e) {
    if (transient(e)) throw e;
    const why = brief(e).replaceAll(card.token, "<token>");
    if (!card.sent) fileNote(`card-${card.key}-${card.expires}-failed`, `(card ${card.key} was not sent: ${why})`);
    throw Object.assign(new Error(`card ${card.key}: ${why}`), { permanent: true });
  }
  if (!card.sent) {
    recordResponse(o);
    remember(kind, `[card ${card.key}: ${card.title}]`);
  }
}

// His pick on a choice card's page: the inbox note, then the bubble edit, queued behind the sends before it.
function picked(card: Extract<Stored, { kind: "choice" }>, choice: number): boolean {
  const text = `[iMessage card pick] ${card.key}: ${letter(choice)}. ${card.options[choice]}`;
  if (!fileNote(`card-${card.key}-${card.expires}-pick`, text)) return false;
  remember("owner", text);
  if (card.chat && card.app) put({ ...card.chat, card: card.token, requests: [] });
  return true;
}

// A text typed on the web chat page: received like an iMessage, so it is routed, retried and followed up, but always for
// Firstmate (the desk has no message to answer or react to). Its ref is a synthetic id in the owner's chat, so a plain
// send to the owner answers it; the note and the memory entry keep the web mark.
function webSend(text: string): boolean {
  if (stopping) return false;
  const id = `web-${crypto.randomUUID()}`;
  receive(id, `${WEB_MARK}${text}`, { ...(proactiveRef ?? { space: `iMessage;-;${OWNER}` }), id }, true);
  if (!DESK_V2) handoffPending();
  return true;
}

// Remember the bubble ID a thread reply quotes, so the next reply on that thread reaches the sending mate.
function threadSenderSink(o: Out, bubble: Bubble, store: typeof threadSenders) {
  if (!store || typeof bubble !== "string") return undefined;
  return (id: string) => {
    try { store.remember(id, o.sender ?? ""); }
    catch (error) { log("save thread sender")(error); }
  };
}

async function sendBubble(o: Out, i: number, bubble: Bubble, save: (o: Out) => void, store: typeof threadSenders) {
  const guid = `${o.guid}-${i}`;
  const maybe: Record<string, string> = {};
  if (o.maybe) {
    for (const [name, space] of Object.entries(o.maybe)) {
      if (o.kind === "desk" && (name !== (o.line ?? "photon") || space !== o.space)) continue;
      const line = lines.find((l) => l.name === name);
      // A photo has no text to look for, so a try that may have sent it stays on its transport and is sent again.
      if (!line?.sent || typeof bubble !== "string") {
        if (line || TRANSPORTS.includes(name)) maybe[name] = space;
        continue;
      }
      try {
        if (!await line.sent(space, bubble, o.since ?? 0)) continue;
        trace(o.id, "history-reconciled");
        return;
      } catch (e) {
        checkDeskDelivery(o);
        throw e;
      }
    }
    save((o = { ...o, maybe: Object.keys(maybe).length ? maybe : undefined }));
  }
  checkDeskDelivery(o);
  const sentId = threadSenderSink(o, bubble, store);
  const since = o.since ?? Date.now();
  try {
    const via = await failover(routes(o, i, maybe, guid, sentId), bubble, (line) => console.error(`fm-imessage: outbox ${line}`));
    if (via !== (o.line ?? "photon")) console.error(`fm-imessage: sent bubble ${i + 1} on the ${via} fallback`);
  } catch (e) {
    if (Object.keys(maybe).length) save({ ...o, maybe, since });
    throw e;
  }
}

// One delivery receipt per real outbox item, written when the queue finishes it or moves it to the dead-letter folder.
// A probe and an opt-out drop are not sends, so they leave no receipt.
function outboxReceipt(seq: number, o: Out, outcome: ReceiptOutcome) {
  if (o.probe || cancelledByOptOut(o)) return;
  logReceipt(OUTBOX_RECEIPTS, {
    id: o.guid ?? o.requestId ?? String(seq),
    ...(o.image ? { image: o.image.name } : {}),
    hash: contentHash((o.bubbles ?? []).join("\n\n")),
    destination: o.space,
    outcome,
    at: Date.now(),
  });
}

// Each chat has one lane for its answers, so their bubbles stay in order, and one for the front desk's ack, so a slow
// send never holds the ack of a new text. Other chats never wait on this chat.
function outLane(o: Out): string {
  return o.lane ?? `${o.line ?? "photon"}|${o.space}|${o.front ? "front" : ""}`;
}

// Desk responses stay on their queued chat's transport, even during retries.
// Other plain sends, including --no-thread replies, stay there unless retrying an uncertain attempt.
// `routes` preserves each uncertain attempt's chat even when a newer inbound text changes line.latest.
// A photo can use another transport when its queued transport cannot send images.
function candidates(o: Out, i: number, retry: boolean): Line[] {
  const photo = o.image !== undefined && i === 0;
  const pool = photo ? lines.filter((line) => line.sendImage) : lines;
  const queued = lineOf(o);
  if (o.kind === "desk") return queued ? [queued] : [];
  const preferred = (!o.reply || i === 0) && queued && pool.includes(queued) ? queued : undefined;
  if (retry || (photo && !preferred)) return pool;
  if (!o.reply) return preferred ? [preferred] : [];
  return preferred ? [preferred, ...pool.filter((line) => line !== preferred)] : pool;
}

function routes(o: Out, i: number, maybe: Record<string, string>, guid: string, sentId?: (id: string) => void): Route<Bubble>[] {
  const only = Object.keys(maybe);
  return candidates(o, i, only.length > 0).flatMap((line) => {
    const own = line === lineOf(o);
    const space = o.kind === "desk" ? o.space : maybe[line.name] ?? (own ? o.space : line.latest?.space ?? line.home);
    if (!space || (only.length && !only.includes(line.name))) return [];
    const reply = own && i === 0 ? o.reply : undefined;
    return [{ name: line.name, send: async (bubble: Bubble) => {
      if (stopping) throw new Error("bridge stopping");
      try {
        checkDeskDelivery(o);
        if (typeof bubble === "string") {
          const outcome = await line.send(space, bubble, reply, guid, () => checkDeskDelivery(o), sentId);
          trace(o.id, outcome === "reconciled" ? "history-reconciled" : "transport-accepted");
        } else {
          await line.sendImage!(space, bubble, reply);
          trace(o.id, "transport-accepted");
        }
      } catch (e) {
        if (!notSent(e)) maybe[line.name] = space;
        throw e;
      }
    } }];
  });
}

// A memory error never stops a send, a tapback or the inbox note: it is logged.
function remember(kind: Kind, text: string, requestId?: string): number | undefined {
  if (requestId && memoryByRequest.has(requestId)) return memoryByRequest.get(requestId);
  try {
    const id = memory.append(kind, text, requestId);
    if (requestId) memoryByRequest.set(requestId, id);
    return id;
  } catch (e) {
    log("memory")(e);
  }
}

type V2Auth = { keys: Parameters<typeof loadDispatchModels>[2]; close(): void };

async function loadV2Auth(base: string, databasePath: string): Promise<V2Auth> {
  const { AuthStorage, SqliteAuthCredentialStore } =
    await import(pathToFileURL(Bun.resolveSync("@oh-my-pi/pi-ai/auth-storage", base)).href);
  // The store creates tables and triggers on open, so it cannot use the live OMP database
  // read-only. It reads a private snapshot instead and never writes to the original.
  const dir = mkdtempSync(join(tmpdir(), "fm-imessage-auth-"));
  let database: Database | undefined;
  let auth: V2Auth | undefined;
  try {
    const source = new Database(databasePath, { readonly: true, create: false });
    try { source.run("VACUUM INTO ?", [join(dir, "auth.db")]); } finally { source.close(); }
    database = new Database(join(dir, "auth.db"));
    const opened = new AuthStorage(new SqliteAuthCredentialStore(database));
    auth = opened;
    await opened.credentials.reload();
    return { get keys() { return opened.keys; }, close() { opened.close(); rmSync(dir, { recursive: true, force: true }); } };
  } catch (error) {
    if (auth) auth.close();
    else database?.close();
    rmSync(dir, { recursive: true, force: true });
    throw error;
  }
}

async function loadV2Context(): Promise<{ models: DispatchModel[]; redact?: FrontInput["redact"] }> {
  const context: { models: DispatchModel[]; redact?: FrontInput["redact"] } = { models: [] };
  const executable = Bun.which("omp");
  if (!executable) return context;
  const base = dirname(realpathSync(executable));
  let agentDir: string | undefined;
  let paths: { getAgentDir(): string; getAgentDbPath(agentDir: string): string };
  try {
    paths = await import(pathToFileURL(Bun.resolveSync("@oh-my-pi/pi-utils/dirs", base)).href);
    // These bindings come from the selected installed OMP, not a static bridge dependency.
    agentDir = paths.getAgentDir();
  } catch (error) {
    log("OMP configuration path")(error);
    return context;
  }
  let auth: V2Auth | undefined;
  try {
    auth = await loadV2Auth(base, paths.getAgentDbPath(agentDir!));
    context.models = await loadDispatchModels(FM_HOME, agentDir!, auth.keys, DESK_DIR);
  } catch (error) {
    log("dispatch catalog")(error);
  } finally {
    auth?.close();
  }
  try {
    context.redact = await loadFrontRedactor(DESK_DIR, agentDir!, env);
  } catch (error) {
    log("front secret masking")(error);
  }
  return context;
}

function sameChat(a: Ref, b: Ref | undefined) {
  return a.space === b?.space && (a.line ?? "photon") === (b?.line ?? "photon");
}

function chatKey(ref: Ref) {
  return `${ref.line ?? "photon"}:${ref.space}`;
}

function cancelV2(ref: Ref) {
  const key = chatKey(ref);
  v2Jobs.get(key)?.abort();
  v2Jobs.delete(key);
}

function v2ResponseIds(ref: Ref, target?: Ref) {
  return [...routing.values()].filter((r) => r.loop === "v2" && !r.responded && sameChat(r.ref, ref)
    && (!target || r.ref.id === target.id)).map((r) => r.requestId);
}

function recordResponse(o: Out) {
  if (o.front) return;
  if (o.requests?.length) ackBurst.reset(chatKey(o));
  const legacy: string[] = [];
  const selected: string[] = [];
  for (const id of o.requests ?? []) {
    const item = routing.get(id);
    if (!item || item.responded || !sameChat(item.ref, o)) continue;
    if (item.loop === "v2") {
      selected.push(id);
    } else legacy.push(id);
  }
  if (legacy.length) recordRoute({ ids: legacy, responded: true });
  if (selected.length) {
    recordRoute({ ids: selected, responded: o.guid! });
    cancelV2(o);
    if (DESK_V2) desk.inboundText();
  }
  trace(o.id, "response-confirmed");
}

function scheduleDeadlines() {
  const chats = new Map<string, Routing[]>();
  for (const item of routing.values()) {
    if (item.loop === "v2" || !item.at || item.responded || !directChat.test(item.ref.space)) continue;
    const key = chatKey(item.ref);
    const pending = chats.get(key) ?? [];
    pending.push(item);
    chats.set(key, pending);
  }
  for (const pending of chats.values()) scheduleChatDeadline(pending);
}

function scheduleChatDeadline(pending: Routing[]) {
  const target = pending.at(-1)!;
  if (deadlineTimers.has(target.requestId)) return;
  if (socialOnly(pending.map((r) => r.authored ?? r.text), memory.msgs[pending[0]!.memoryId - 1])) return;
  deadlineTimers.set(target.requestId, setTimeout(() => handOffAtDeadline(pending), Math.max(0, ACK_MS - (Date.now() - target.at!))));
}

// Eight seconds after the latest unanswered request: give still-unassigned requests to Firstmate. It sends nothing to the owner.
function handOffAtDeadline(pending: Routing[]) {
  pending = pending.filter((r) => r.loop !== "v2" && !r.responded);
  const target = pending.at(-1);
  if (stopping || muted() || !target
    || target !== [...routing.values()].findLast((r) => !r.responded && sameChat(r.ref, target.ref))) return;
  if (target.out) return finishDeskDelivery(target.out);
  const unassigned = pending.filter((r) => r.route === "pending");
  if (!unassigned.length) return;
  cancelDesk(true);
  recordRoute({ ids: unassigned.map((r) => r.requestId), route: "handoff" });
  desk.inboundText();
  flushRoutes();
}

function handoffV2(pending: Routing[]) {
  const ids = pending.filter((r) => !r.responded).map((r) => r.requestId);
  if (!ids.length) return;
  recordRoute({ ids, route: "handoff" });
  flushRoutes();
}

function commitV2Answer(pending: Routing[], parts: string[], target = pending.at(-1)!, delegated?: true, proposal?: Proposal) {
  if (proposal) for (const item of routing.values()) if (!item.dismissed && item.out?.proposal && sameChat(item.ref, target.ref)) recordRoute({ ids: [item.requestId], dismissed: true });
  ackBurst.reset(chatKey(pending.at(-1)!.ref));
  const ids = pending.map((r) => r.requestId);
  recordRoute({ ids, route: "desk", out: {
    ...target.ref, requestId: target.requestId, requests: ids, kind: "desk", loop: "v2",
    guid: crypto.randomUUID(), at: Date.now(), bubbles: parts, reply: target.ref.id, ...(delegated && { delegated }), ...(proposal && { proposal }),
  } });
  flushRoutes();
}

// A purely social turn ends with a tapback on his text, no words.
function commitV2Reaction(pending: Routing[], emoji: string) {
  ackBurst.reset(chatKey(pending.at(-1)!.ref));
  const target = pending.at(-1)!;
  const ids = pending.map((r) => r.requestId);
  recordRoute({ ids, route: "desk", social: true, out: {
    ...target.ref, requestId: target.requestId, requests: ids, kind: "desk", loop: "v2",
    guid: crypto.randomUUID(), at: Date.now(), react: emoji,
  } });
  flushRoutes();
}

// A turn past its limit: Firstmate gets the text and the owner gets one honest reply, unless an answer is already queued.
function queueAck(pending: Routing[], bubble: string) {
  if (!ackBurst.claim(chatKey(pending.at(-1)!.ref))) return;
  const guid = `${ACK_GUID_PREFIX}${crypto.randomUUID()}`;
  outbox.add({ ...pending.at(-1)!.ref, requestId: guid, requests: [], kind: "desk", guid, at: Date.now(), bubbles: [bubble], deskGeneration, deskSession, ste: true });
}

// One short text tells the owner who got which of his texts. Only a desk's own relays notify: desk-only answers send none.
// It is a fixed line, so it skips the model rewrite (`ste`), and its guid keeps a newer owner text from cancelling it.
function noticeRelay(origin: Routing | undefined, to: Secondmate, texts: readonly string[], fromDesk = false) {
  if (!origin || !deskSafe || !mayNotice(origin.ref.space, { safe: deskSafe, vetted: DESK_VETTED, muted: muted() })) return;
  const guid = `${ACK_GUID_PREFIX}${crypto.randomUUID()}`;
  outbox.add({ ...origin.ref, requestId: guid, requests: [], kind: "desk", guid, at: Date.now(), deskGeneration, deskSession, ste: true,
    bubbles: [relayNotice(to, texts, deskSafe, "Sent to", fromDesk)] });
}
function timeOutV2(pending: Routing[], controller: AbortController, current: () => boolean) {
  log("v2 desk")(new Error(`turn timed out after ${TURN_MAX_MS} ms`));
  pending = pending.filter((r) => r.route === "pending");
  if (!pending.length) { controller.abort(); return; }
  timeOutTurn(pending, controller, current, () => handoffV2(pending), (bubble) => queueAck(pending, bubble));
}

async function runDeskV2() {
  const chats = new Map<string, Routing[]>();
  for (const item of routing.values()) {
    if (item.loop !== "v2" || item.responded || item.route !== "pending") continue;
    const key = chatKey(item.ref);
    const pending = chats.get(key) ?? [];
    pending.push(item);
    chats.set(key, pending);
  }
  await Promise.all([...chats.entries()].filter(([key]) => !v2Jobs.has(key)).map(async ([key, pending]) => {
    const controller = new AbortController();
    v2Jobs.set(key, controller);
    const current = () => !stopping && !controller.signal.aborted && v2Jobs.get(key) === controller
      && pending.every((r) => !r.responded);
    // Typing starts with the turn and ends with it, unless a desk answer still waits for delivery.
    const finishTyping = muted() ? () => {} : startDeskTyping(pending, () => !stopping);
    const turnDone = deskTurns.begin();
    try {
      await withDeadline(runV2Turn(pending, controller, current), TURN_MAX_MS, () => timeOutV2(pending, controller, current));
    } catch (error) {
      if (current()) {
        log("v2 desk")(error);
        handoffV2(pending.filter((r) => r.route === "pending"));
      }
    } finally {
      turnDone();
      if (!typingOutlivesTurn(pending)) finishTyping();
      if (v2Jobs.get(key) === controller) v2Jobs.delete(key);
    }
  }));
}

function frontContextText(redact: FrontInput["redact"], text: string): string {
  const body = redact(JSON.stringify({ messages: [{ content: text }] }));
  return JSON.parse(body).messages[0].content;
}

async function draftV2Front(pending: Routing[], signal: AbortSignal, mates: Secondmate[]): Promise<FrontResult> {
  const handoff: FrontResult = { intents: [
    { kind: "relay", target: "firstmate", domains: [], category: "approval" },
  ] };
  if (pending.some((r) => r.firstmate)) return handoff;
  const original = pending.map((r) => r.text);
  const from = Math.min(...pending.map((r) => memoryByRequest.get(r.requestId) ?? r.memoryId));
  const history = memory.msgs.slice(Math.max(0, from - 12), from)
    .filter((message) => !message.requestId || !routing.get(message.requestId)?.social);
  if (!v2Redact) return runFront({
    original, recent: history.map(({ kind, text }) => ({ kind, text })),
    mates: [], models: [], apiKey: "", model: DESK_MODEL, signal, redact: () => { throw new Error("Front masking unavailable"); },
  });
  if (original.some((text) => frontContextText(v2Redact, text) !== text)) return handoff;
  const recent = history.map(({ kind, text }) => {
    return { kind, text: kind === "supervisor" ? text : frontContextText(v2Redact, text) }; // Firstmate's own reports are never masked
  });
  return runFront({
    original, recent, mates: mates.map(({ id, scope }) => ({ id, scope })),
    models: v2Models.map(({ id, reasoning }) => ({ id, reasoning })),
    ...DIRECT_API, signal, redact: v2Redact,
  });
}

// A desk task goes to Firstmate as an inbox note, or to a mate (the delegator adds the marker `id` its handling is traced by).
async function sendDeskTask(target: string | Secondmate, id: string, text: string) {
  if (target === "firstmate") {
    return await noteMain(`desk-task-${id}`, text);
  }
  if (typeof target === "string") return false; // a helper has no inbox
  return await sendMateTask((body, delivery) => spawnSender(target, body, delivery), id, `[from captain via desk] ${text}`);
}

// The desk's pane tools reuse the Rex binary the status alerts poll; its scripts come from one fixed directory (desk-scripts.ts).
async function runRex(cmd: string[]): Promise<string> {
  const proc = track(Bun.spawn(cmd, { stdout: "pipe", stderr: "pipe", timeout: 10_000 }));
  const [out, err, code] = await Promise.all([new Response(proc.stdout).text(), new Response(proc.stderr).text(), proc.exited]);
  if (code !== 0) throw new Error(`${cmd.slice(1, 3).join(" ")} failed: ${err.trim().slice(0, 200) || `exit ${code}`}`);
  return out;
}
const deskPanes = paneIO(runRex, env.FM_IMESSAGE_REX_BIN || "rex");
const SCRIPTS_DIR = env.FM_IMESSAGE_DESK_SCRIPTS || `${FM_HOME}/desk-scripts`;
// The desk's file tools (desk-files.ts) reach only these folders. The claims live in the state directory, so a restart keeps them.
const DESK_FILES = `${STATE}/desk-files`;
const FILE_ROOTS = { write: [env.FM_IMESSAGE_DESK_SKILLS || `${env.HOME}/.omp/agent/skills`, DESK_FILES], read: [env.FM_IMESSAGE_DESK_SKILLS || `${env.HOME}/.omp/agent/skills`, DESK_FILES] };
mkdirSync(DESK_FILES, { recursive: true });
const CLAIMS = claimsDir({ ...env, STATE_DIRECTORY: STATE });

const runSessionTurn = createSessionTurn<Routing>({
  env, provider: DESK_PROVIDER, model: DESK_MODEL, reasoning: DESK_REASONING, supervisorModel: SUPERVISOR_MODEL, vetted: DESK_VETTED,
  stateDir: STATE, memoryDir: MEMORY_DIR, fmHome: FM_HOME, memory, track, log, muted,
  memoryIndex: (r) => memoryByRequest.get(r.requestId) ?? r.memoryId,
  safe: deskSafe,
  handoff: handoffV2, answer: commitV2Answer, react: commitV2Reaction, relay: handoffToMate, inbox: readInboxStatus,
  stopping: () => stopping, listed: (mate) => relayTargetCurrent(mate, secondmates(FM_HOME)), held: (mate, id) => mateInboxHas(FM_HOME, mate.id, id),
  send: sendDeskTask,
  message: (mate, text) => messageMate(FM_HOME, mate, text, (m, t) => spawnSender(m, t).exited),
  sendPoll: async (title, choices, origin, proposal) => {
    const line = lineOf(origin.ref);
    if (!line?.sendPoll || !origin.ownerDesk || line.name !== "photon" || origin.ref.space !== `any;-;${OWNER}`) throw new Error("Polls need the owner's direct Photon chat.");
    const guid = await line.sendPoll(origin.ref.space, title, choices);
    if (!guid) throw new Error("Photon didn't return a poll receipt; don't resend.");
    rememberPoll(origin.ref.space, guid, title, proposal);
    return guid;
  },
  pollResults: async (origin) => {
    if (!raw) throw new Error("Poll results need the photon transport.");
    const known = latestPoll(origin.ref.space);
    if (!known) return "No poll has been sent from here in this chat yet.";
    const poll = await raw.polls.get(known.guid);
    if (poll.chatGuid !== origin.ref.space || poll.pollMessageGuid !== known.guid) throw new Error("Poll receipt belongs to another chat.");
    const counts = new Map<string, number>();
    for (const vote of poll.votes) counts.set(vote.optionIdentifier, (counts.get(vote.optionIdentifier) ?? 0) + 1);
    const mine = poll.votes.filter((v) => v.participant.address === OWNER)
      .map((v) => poll.options.find((o) => o.optionIdentifier === v.optionIdentifier)?.text).filter(Boolean);
    const summary = JSON.stringify({ title: poll.title, totalVotes: poll.votes.length, ownerVote: mine.join(", ") || null,
      options: poll.options.map((o) => ({ text: o.text, votes: counts.get(o.optionIdentifier) ?? 0 })) });
    return deskSafe ? deskSafe(summary) : summary;
  },
  pane: deskPanes.read, press: deskPanes.press,
  scripts: () => listScripts(SCRIPTS_DIR), script: (name) => runScript(SCRIPTS_DIR, name, { ...env, FM_HOME }),
  remember: (text) => void remember("desk", text),
  decided: (origin, reading) => trace(origin.requestId, readingEvent(reading)),
  traced: (origin, event) => trace(origin.requestId, event),
  roots: FILE_ROOTS, claim: (kind, key, actor) => claim(CLAIMS, kind, key, actor),
  canSend: () => lines.some((line) => line.sendImage),
  sendImage: async (bytes, name, origin) => {
    if (!lines.some((line) => line.sendImage)) throw new Error("photos need the photon transport, which is not running");
    const photo = stage(await prepareImage(bytes, name));
    const guid = `${ACK_GUID_PREFIX}${crypto.randomUUID()}`;
    outbox.add({ ...origin.ref, requestId: guid, requests: [], kind: "desk", guid, at: Date.now(), image: photo, bubbles: [], deskGeneration, deskSession });
  },
  ...deskLog(STATE),
  notice: noticeRelay,
  report: (parts, guid, origin) => (deskLog(STATE).report(parts.join("\n\n")), outbox.add({ ...origin.ref, requestId: guid, requests: [], kind: "desk",
    guid, at: Date.now(), bubbles: parts, deskGeneration, deskSession })),
});

// Exact thread replies route by their quoted target; the session gate still covers the whole burst.
async function routeSessionBurst(pending: Routing[], controller: AbortController, current: () => boolean): Promise<void> {
  if (pending.some(isThreadReply)) {
    if (!sessionMayAct(pending, { vetted: DESK_VETTED, muted, safe: deskSafe })) return handoffV2(pending);
    pending = await relayThreadReplies(pending, current);
    if (!pending.length || !current()) return;
  }
  return runSessionTurn(pending, controller, current);
}

async function runV2Turn(pending: Routing[], controller: AbortController, current: () => boolean) {
  if (!current()) return;
  if (DESK_SESSION) return routeSessionBurst(pending, controller, current);
  if (muted()) return handoffV2(pending);
  if (pending.some((r) => r.mutationPath)) return handoffV2(pending);
  const target = pending.at(-1)!;
  let plan = target.v2;
  if (!plan || !pending.every((r) => r.v2?.front.requestId === plan!.front.requestId)
    || plan.front.requests?.length !== pending.length) {
    const mates = secondmates(FM_HOME);
    const front = await draftV2Front(pending, controller.signal, mates);
    if (!current()) return;
    if (muted()) return handoffV2(pending);
    if (front.timedOut) queueAck(pending, FRONT_TIMEOUT_REPLY);
    if (!front.intents.length) {
      return commitV2Reaction(pending, /\b(?:lol|ha(?:ha)+)\b|😂/iu.test(pending.at(-1)!.text) ? "😂" : "❤️");
    }
    plan = { intents: front.intents, mate: relayTarget(pending, front.intents[0], mates), front: {
      requestId: `front-${target.requestId}`, requests: pending.map((r) => r.requestId),
    } };
    recordRoute({ ids: pending.map((r) => r.requestId), v2: plan });
  }
  const intent = plan.intents[0];
  if (intent?.kind === "status") return statusV2(pending, secondmates(FM_HOME), controller.signal, current);
  // No canned receipt: a fixed line sent for every text read as the desk's answer. Typing stays on until the real answer.
  if (intent?.kind === "dispatch") await dispatchV2(pending, intent, controller.signal, current);
  else if (intent?.kind === "relay") await relayV2(pending, plan, current);
}

// The desk answers a status question itself from the inbox status and the mates' last status lines.
// Anything it cannot answer from them, and any request it may not act on, goes to Firstmate.
async function statusV2(pending: Routing[], mates: Secondmate[], signal: AbortSignal, current: () => boolean) {
  if (!deskMayAct(pending) || !v2Redact) return handoffV2(pending);
  const inbox = await readInboxStatus();
  if (!current()) return;
  if (muted() || !inbox.statusOk) return handoffV2(pending);
  const reply = await answerStatus({
    original: pending.map((r) => r.text), status: `${inbox.status}\n${mateStatusLines(FM_HOME, mates)}`.slice(0, 30_000),
    ...DIRECT_API, signal, redact: v2Redact,
  });
  if (!current()) return;
  const text = reply && cleanText(reply);
  if (!text || muted()) return handoffV2(pending);
  commitV2Answer(pending, bubbles(text));
}

async function dispatchV2(pending: Routing[], intent: Extract<FrontIntent, { kind: "dispatch" }>, signal: AbortSignal, current: () => boolean) {
  const selection = dispatchSelection(intent, v2Models);
  if (!selection) return handoffV2(pending);
  const status = await readInboxStatus();
  if (!current()) return;
  if (muted()) return handoffV2(pending);
  if (!status.statusOk) return handoffV2(pending);
  const from = Math.min(...pending.map((r) => memoryByRequest.get(r.requestId) ?? r.memoryId));
  const writePath = armWrite(pending);
  const result = await runSubagent({
    ...selection, memoryDir: MEMORY_DIR, cwd: DESK_DIR, env,
    owner: env.FM_IMESSAGE_OWNER_NAME || "the owner", supervisorModel: SUPERVISOR_MODEL,
    requests: pending.map((r) => ({ authored: r.authored ?? r.text, context: r.text })),
    view: memory.render(from), recent: memory.recent(from), status: status.status,
    writePath, current, signal, onProcess: track,
  });
  if (!current() || !result) return;
  if (muted()) return handoffV2(pending);
  if (result.kind === "handoff") return handoffV2(pending);
  if (result.kind === "handled") {
    recordRoute({ ids: pending.map((r) => r.requestId), route: "done" });
    stopDeskTyping?.();
    return;
  }
  const target = pending[(result.target ?? pending.length) - 1];
  if (!target) return handoffV2(pending);
  commitV2Answer(pending, result.bubbles, target);
}

async function relayV2(pending: Routing[], plan: V2Plan, current: () => boolean) {
  const unassigned = pending.filter((r) => r.route === "pending");
  if (!unassigned.length || !current()) return;
  if (!plan.mate) return handoffV2(unassigned);
  await handoffToMate(unassigned, plan.mate, current);
}

function prefetchInboxStatus() {
  if (DESK_VETTED) inboxStatus = readInboxStatus().catch(log("read inbox status"));
}

async function readInboxStatus() {
  const inbox = track(Bun.spawn([INBOX, "status"], { cwd: FM_HOME, env: { ...env, FM_HOME }, stdout: "pipe", stderr: "ignore", timeout: 5000 }));
  const status = await new Response(inbox.stdout).text();
  return { status, statusOk: await inbox.exited === 0 };
}

function startDeskTyping(pending: Routing[], current: () => boolean) {
  const space = pending.every(({ ref }) => sameChat(ref, latestRef)) ? latest?.space : undefined;
  stopDeskTyping?.();
  deskTypingRequestId = pending.at(-1)!.requestId;
  let active = true;
  let refreshing = false;
  const refresh = () => {
    if (!active || refreshing || !space) return;
    refreshing = true;
    deskTypingPending = deskTypingPending.then(async () => {
      if (active && !stopping && current()) {
        await space.startTyping();
        trace(pending.at(-1)!.ref.id, "typing-start");
      }
    }).catch(log("start typing")).finally(() => { refreshing = false; });
  };
  const started = Date.now();
  const timer = setInterval(() => {
    if (stopping || !current() || Date.now() - started > TYPING_MAX_MS) finishTyping();
    else refresh();
  }, 4000);
  const finishTyping = () => {
    if (!active) return;
    active = false;
    clearInterval(timer);
    if (stopDeskTyping === finishTyping) {
      stopDeskTyping = undefined;
      deskTypingRequestId = undefined;
    }
    deskTypingPending = deskTypingPending.then(async () => {
      await space?.stopTyping();
      if (space) trace(pending.at(-1)!.ref.id, "typing-stop");
    }).catch(log("stop typing"));
  };
  stopDeskTyping = finishTyping;
  refresh();
  return finishTyping;
}

function deskTypingCurrent(pending: Routing[], current: () => boolean) {
  return () => pending.every((r) => !r.responded) && (current() || typingOutlivesTurn(pending));
}

// One classification and answer for the whole pending burst; cancellation leaves every request owned on disk.
async function runDesk(current: () => boolean) {
  if (stopping) return;
  const pending = pendingRoutes();
  if (!pending.length) return;
  if (pending.some((item) => item.mutationPath)) return handoffPending();
  if (!DESK_VETTED || pending.some((r) => r.firstmate)) return handoffPending();
  const mates = secondmates(FM_HOME);
  const finishTyping = startDeskTyping(pending, deskTypingCurrent(pending, current));
  const queued = await draftAndCommit(pending, mates, current).catch((error) => {
    log("desk failed")(error);
    handoffPending();
  });
  if (!queued && !typingOutlivesTurn(pending)) finishTyping();
}

async function draftAndCommit(pending: Routing[], mates: Secondmate[], current: () => boolean) {
  const result = pending.some((r) => r.firstmate) ? undefined : await draftBasic(pending, current);
  if (stopping || !current()) return false;
  if (result === undefined) {
    const mate = await draftHandoff(pending, mates, current);
    if (stopping || !current()) return false;
    if (mate) await handoffToMate(pending, mate, current);
    else handoffPending();
  } else commitDeskAnswer(pending, result);
  logDeskOutcome(pending, result);
  return !!result && !("handled" in result.answer);
}

function logDeskOutcome(pending: Routing[], result: DeskResult | undefined) {
  const at = result?.target.ref ?? pending.at(-1)!.ref;
  appendFileSync(DESK_LOG, `${new Date().toISOString()} ${at.id} ${result === undefined ? "handoff" : "bubbles" in result.answer ? "basic" : "handled" in result.answer ? "handled" : `react ${result.answer.react}`}\n`, { mode: 0o600 });
}

function commitDeskAnswer(pending: Routing[], result: DeskResult) {
  const { answer, target } = result;
  if ("handled" in answer) {
    recordRoute({ ids: pending.map((r) => r.requestId), route: "done" });
    stopDeskTyping?.();
    return;
  }
  const ids = pending.filter((r) => sameChat(r.ref, target.ref)).map((r) => r.requestId);
  const guid = crypto.randomUUID();
  deskTypingRequestId = target.requestId;
  recordRoute({ ids, route: "desk",
    out: { ...target.ref, requestId: target.requestId, requests: ids,
      ...("bubbles" in answer ? { bubbles: answer.bubbles }
        : { react: answer.react, ...(answer.text ? { bubbles: [answer.text] } : {}) }),
      kind: "desk", guid, at: Date.now(), deskGeneration, deskSession } });
  handoffPending();
}

function armWrite(pending: Routing[]): string | undefined {
  const path = authorizedWritePath(pending.map((item) => item.authored ?? item.text));
  if (path) recordRoute({ ids: pending.map((item) => item.requestId), route: "pending", mutationPath: path });
  return path;
}

async function draftBasic(pending: Routing[], current: () => boolean): Promise<DeskResult | undefined> {
  const result = await inboxStatus;
  if (!result || stopping || !current()) return;
  const { status, statusOk } = result;
  const from = pending.reduce((first, r) => Math.min(first, memoryByRequest.get(r.requestId) ?? r.memoryId), memory.msgs.length);
  const latestText = pending.map((r, i) => `owner ${i + 1}: ${JSON.stringify({ authored: r.authored ?? r.text, context: r.text })}`).join("\n");
  const { prompt, spent } = deskInput(DESK_PROMPT, memory.render(from), status, latestText, DESK_PROVIDER, memory.recent(from));
  if (!statusOk || !prompt.includes(latestText)) return;
  const writePath = armWrite(pending);
  trace(pending.at(-1)!.ref.id, "model-start");
  const proc = track(spawnDesk({ provider: DESK_PROVIDER, model: DESK_MODEL, reasoning: DESK_REASONING, system: DESK_PROMPT, prompt, spent, memoryDir: MEMORY_DIR, cwd: DESK_DIR, env, serverTools: true, writePath,
    question: pending.map((item) => item.authored ?? item.text).join("\n") }));
  deskRun = proc;
  const { ok, drafted, tools, question } = await readDesk(proc, true);
  trace(pending.at(-1)!.ref.id, ok ? "model-result" : "model-failed");
  if (deskRun !== proc) return;
  deskRun = undefined;
  if (stopping || !current()) return;
  const answer = basicAnswer(ok, drafted, status, { desk: DESK_MODEL, supervisor: SUPERVISOR_MODEL }, tools);
  if (!answer) {
    trace(pending.at(-1)!.ref.id, "model-handoff");
    return;
  }
  if (Object.keys(tools).length) appendFileSync(DESK_LOG, `${new Date().toISOString()} ${pending.at(-1)!.requestId} tool-results ${Object.entries(tools).map(([id, tool]) => `${id}:${tool.name}`).join(",")}\n`, { mode: 0o600 });
  return prepareDeskAnswer(answer, pending, from, question);
}

async function prepareDeskAnswer(answer: BasicAnswer, pending: Routing[], from: number, question: string): Promise<DeskResult | undefined> {
  const target = pending[("target" in answer ? answer.target ?? pending.length : pending.length) - 1];
  if (!target) return;
  if ("react" in answer && !socialOnly(pending.map((r) => r.authored ?? r.text), memory.msgs[from - 1])) return;
  if ("answer" in answer) {
    const rewritten = await rewriteVoice(answer, question);
    if (!rewritten) return;
    return { answer: { bubbles: rewritten }, target };
  }
  return { answer, target };
}

async function draftHandoff(pending: Routing[], mates: Secondmate[], current: () => boolean): Promise<Secondmate | undefined> {
  if (!mates.length || pending.some((item) => item.mutationPath)) return;
  const status = await inboxStatus;
  if (!status?.statusOk || stopping || !current()) return;
  const from = pending.reduce((first, r) => Math.min(first, memoryByRequest.get(r.requestId) ?? r.memoryId), memory.msgs.length);
  const latestText = JSON.stringify(pending.map((r) => r.text));
  const system = handoffPrompt(mates);
  const { prompt, spent } = deskInput(system, memory.render(from), status.status, latestText, DESK_PROVIDER, memory.recent(from));
  if (!prompt.includes(latestText)) return;
  const proc = track(spawnDesk({ provider: DESK_PROVIDER, model: DESK_MODEL, reasoning: DESK_REASONING, system, prompt, spent, memoryDir: MEMORY_DIR, cwd: DESK_DIR, env }));
  deskRun = proc;
  const { ok, drafted } = await readDesk(proc);
  if (deskRun !== proc) return;
  deskRun = undefined;
  return handoffTarget(ok, drafted, mates);
}

function spawnSender(mate: Secondmate, text: string, delivery?: string) {
  const sender = join(dirname(realpathSync(Bun.which(INBOX) ?? INBOX)), "fm-send.sh");
  return track(Bun.spawn([sender, mate.id, ...(delivery ? ["--fire-and-forget", delivery] : []), text], { cwd: FM_HOME, env: { ...env, FM_HOME }, stdout: "ignore", stderr: "ignore", timeout: delivery ? 30_000 : 5000 })); // fm-send bounds its own remote legs at 30 s
}

// True when this call sent the text; false when the mate's inbox already held it or the send failed.
async function deliverToMate(item: Routing, mate: Secondmate): Promise<boolean> {
  const text = `[from captain via desk] ${item.text}\n${deskRequestMarker(item.requestId)}`;
  const routed = `routed to ${mate.id}`;
  if (mateInboxHas(FM_HOME, mate.id, item.requestId)) { recordRoute({ ids: [item.requestId], route: "done", handoffNote: routed }); return false; }
  // Save uncertainty before the send, once per request; a restart must not blindly repeat a delivery.
  let handoffNote: string | undefined = `Delivery to ${mate.id} may be incomplete; check its inbox before sending again.`;
  if (!routing.get(item.requestId)?.noted) recordRoute({ ids: [item.requestId], route: "handoff", handoffNote });
  let proc: Bun.Subprocess | undefined;
  try {
    proc = spawnSender(mate, text);
    deskRun = proc;
    if (await proc.exited === 0 || mateInboxHas(FM_HOME, mate.id, item.requestId)) handoffNote = routed;
  } catch (e) {
    if (!proc) handoffNote = undefined;
    log("mate delivery")(e);
  } finally {
    if (deskRun === proc) deskRun = undefined;
  }
  // A failed send keeps the note already saved; a second row for the same request adds nothing.
  if (handoffNote === routed) recordRoute({ ids: [item.requestId], route: "done", handoffNote });
  else if (handoffNote === undefined) recordRoute({ ids: [item.requestId], route: "handoff" });
  return handoffNote === routed;
}

// The old journal's threadMate was inferred from text. It cannot authorize a relay.
function isThreadReply(item: Received) {
  return item.threadTarget !== undefined || item.threadMate !== undefined;
}

async function relayThreadReplies(pending: Routing[], current: () => boolean) {
  const mates = secondmates(FM_HOME);
  const remaining: Routing[] = [];
  for (const item of pending) {
    if (!current() || stopping) break;
    if (!isThreadReply(item)) { remaining.push(item); continue; }
    const sender = item.threadTarget ? threadSenders?.find(item.threadTarget) : undefined;
    if (sender === "" || sender === FM_HOME || (item.threadTarget && isOwnerBubble(item.threadTarget))) {
      remaining.push(item);
      continue;
    }
    const mate = sender && mates.find((m) => m.home === sender || m.id === sender);
    if (mate && !muted()) await handoffToMate([item], mate, current);
    else handoffV2([item]);
  }
  return remaining;
}

async function handoffToMate(pending: Routing[], mate: Secondmate, current: () => boolean) {
  recordRoute({ ids: pending.map((r) => r.requestId), route: "handoff" });
  for (const item of pending) mateDeliveries.add(item.requestId);
  const sent: Routing[] = [];
  try {
    for (const item of pending) {
      if (stopping || !current()
        || !relayTargetCurrent(mate, secondmates(FM_HOME))) break;
      if (await deliverToMate(item, mate)) sent.push(item);
    }
  } finally {
    for (const item of pending) mateDeliveries.delete(item.requestId);
    if (sent.length) noticeRelay(sent.at(-1), mate, sent.map((r) => r.authored ?? r.text));
    flushRoutes();
  }
}

async function rewriteVoice(source: VoiceSource, question: string): Promise<string[] | undefined> {
  let proc: DeskProc | undefined;
  try {
    proc = track(spawnDesk({ provider: DESK_PROVIDER, model: DESK_MODEL, voice: true,
      system: voicePrompt(question), prompt: JSON.stringify({ draft: source.answer, question }), spent: 0, memoryDir: MEMORY_DIR, cwd: DESK_DIR, env }));
    deskRun = proc;
    const { ok, drafted } = await readDesk(proc);
    return voiceAnswer(source, question, ok, drafted);
  } catch {
    return;
  } finally {
    if (deskRun === proc) deskRun = undefined;
  }
}

function applyReceived(received: Received) {
  deskGeneration++;
  if (DESK_SESSION && !received.requestId.startsWith("web-")) ownerBubbles.add(received.ref.id);
  routing.set(received.requestId, { ...received, ...(deskOwnsInput(received) ? { ownerDesk: true } : {}), route: "pending" });
}

function applyOut(ids: string[], event: { route: Routing["route"]; out?: Out; handoffNote?: string; mutationPath?: string; social?: true }) {
  for (const id of ids) Object.assign(routing.get(id)!, { route: event.route, out: event.out,
    handoffNote: event.handoffNote, ...(event.handoffNote?.includes("may be incomplete") ? { noted: true } : {}), ...(event.social ? { social: true } : {}), ...(event.mutationPath ? { mutationPath: event.mutationPath } : {}) });
}

function applyRoute(event: RouteEvent) {
  if ("replyTarget" in event) return; // audit-only row: it changes no routing state on replay
  if ("deskCancelled" in event) deskGeneration++;
  else if ("received" in event) applyReceived(event.received);
  else if ("v2" in event) {
    for (const id of event.ids) routing.get(id)!.v2 = event.v2;
  } else if ("stale" in event) {
    for (const id of event.ids) routing.get(id)!.stale = true;
  } else if ("dismissed" in event) {
    for (const id of event.ids) routing.get(id)!.dismissed = true;
  } else if ("responded" in event) {
    for (const id of event.ids) routing.get(id)!.responded = event.responded;
  } else if ("route" in event) applyOut(event.ids, event);
}

function recordRoute(event: RouteEvent) {
  const fd = openSync(ROUTING_LOG, "a", 0o600);
  try {
    writeSync(fd, `${JSON.stringify({ at: Date.now(), ...event })}\n`);
    fsyncSync(fd);
  } finally { closeSync(fd); }
  const dir = openSync(STATE, "r");
  try { fsyncSync(dir); } finally { closeSync(dir); }
  applyRoute(event);
  if ("route" in event && event.route === "done") for (const id of event.ids) watchStale(id);
}

// A v2 text with no answer STALE_MS after its route finished: file one more inbox note. Nothing goes to the owner.
function watchStale(id: string) {
  const item = routing.get(id);
  if (!item?.at || item.loop !== "v2" || item.responded || item.stale || Date.now() - item.at > STALE_MAX_AGE_MS || !directChat.test(item.ref.space) || staleNoted.has(id)) return;
  staleNoted.add(id);
  setTimeout(() => {
    const open = routing.get(id);
    if (stopping || muted() || !open || open.responded) return;
    const minutes = Math.round((Date.now() - open.at!) / 60_000);
    if (fileNote(`stale-${id}`, `(still unanswered ${minutes} min after it arrived; answer it now)\n${open.text}`, claimLine([id]).trimEnd())) recordRoute({ ids: [id], stale: true });
    else log("stale note")(new Error(id));
  }, STALE_MS);
}

function ensureRemembered(item: Received) {
  if (memoryByRequest.has(item.requestId) || item.text === undefined) return;
  try { memoryByRequest.set(item.requestId, memory.append("owner", item.text, item.requestId)); }
  catch (e) {
    log("memory")(e);
    if (routing.get(item.requestId)?.route === "pending") recordRoute({ ids: [item.requestId], route: "handoff" });
  }
}

function lostDeskAnswer(item: Out) {
  if (item.front) return;
  finishDeskDelivery(item);
  if (item.delegated) return;
  if (!item.requests?.length || (!hasRestoredUnsentText(item) && (item.done || Object.keys(item.maybe ?? {}).length))) return;
  const ids = item.loop === "v2" ? item.requests.filter((id) => !routing.get(id)?.responded) : item.requests;
  if (!ids.length) return;
  recordRoute({ ids, route: "handoff" });
  flushRoutes();
}

function pendingRoutes() {
  return [...routing.values()].filter((r) => r.route === "pending");
}

function handoffPending() {
  const pending = pendingRoutes();
  if (pending.length) recordRoute({ ids: pending.map((r) => r.requestId), route: "handoff" });
  flushRoutes();
}

// The decision is durable before either side effect. Inbox ids and keyed outbox receipts close replay gaps.
function flushRoutes() {
  if (stopping) return;
  clearTimeout(routingRetry);
  let failed = false;
  for (const item of routing.values()) {
    try {
      if (mateDeliveries.has(item.requestId)) continue;
      if (item.route === "desk" && muted()) {
        if (item.out) finishDeskDelivery(item.out);
        recordRoute({ ids: [item.requestId], route: item.out?.delegated ? "done" : "handoff" });
      }
      if (item.route === "handoff") {
        const warning = item.handoffNote ?? (item.mutationPath ? `The desk may have changed ${item.mutationPath}; inspect it before retrying this action.` : undefined);
        // A firstmate-only text never gets a desk turn, so the desk cannot hold its claim: no claim note.
        if (!fileNote(item.requestId, `${warning ? `${warning}\n` : ""}${item.text}`, item.firstmate ? "" : claimLine([item.requestId]).trimEnd())) throw new Error("the inbox note failed; routing retains the request");
        trace(item.ref.id, "inbox-accepted");
      } else if (item.route !== "desk") continue;
      if (item.out) outbox.add(item.out);
      recordRoute({ ids: [item.requestId], route: "done", out: item.out });
    } catch (e) {
      log("route delivery")(e);
      failed = true;
    }
  }
  if (failed) routingRetry = setTimeout(flushRoutes, RETRY_MS);
}

async function saveAttachment(c: Saveable, id: string) {
  const path = `${ATTACH_DIR}/${id}-${String(c.name ?? "file").replace(/[^\w.-]/g, "_")}`;
  await Bun.write(path, await c.read());
  return path;
}

// The note text for a message, and the first error of an attachment that could not be saved.
async function noteText(message: LineMessage) {
  let failed: unknown;
  const text = await describe(message.content, message.id, (c, id) => saveAttachment(c, id).catch((e) => {
    failed ??= e;
    throw e;
  }), (path) => transcribe(path, listen).catch((e) => {
    log("transcribe")(e);
    throw e;
  }), whoSent, (path) => decodeHeic(path, (cmd) => run(listen, cmd)).catch((e) => {
    log("heic")(e);
    throw e;
  }));
  // The desk cannot see a picture, so a thread reply to one we sent carries the caption of the newest photo we sent.
  const target = message.content.type === "reply" ? message.content.target : undefined;
  const answersPicture = target?.content.type === "attachment" && whoSent(target.id) !== "the owner";
  return { text: answersPicture && lastPicture && text ? `${text}\n(it answers a picture we sent; the newest picture we sent said: ${JSON.stringify(lastPicture.slice(0, 600))})` : text, failed };
}

function claimLine(ids: readonly string[]): string {
  const dir = claimsDir({ ...env, STATE_DIRECTORY: STATE });
  return ids.map((id) => {
    if (claimHolder(dir, "msg", id) !== "desk") return `Before you act, run: fm-claim msg ${id}. On exit code 3, stop: the desk already acted.\n`;
    const done = deskActions(dir, id);
    return `The desk already acted on owner text ${id}${done.length ? `: ${done.join("; ")}` : ""}. Do not repeat it. Only answer the owner.\n`;
  }).join("");
}

// An inbox note for Firstmate. The default sender is a background desk task, which waits for the answer file, not for fm-imessage.
async function noteMain(requestId: string, text: string, from = "captain via desk"): Promise<boolean> {
  if (stopping) return false;
  const proc = track(Bun.spawn([INBOX, "note", "--request-id", requestId, "--", `[from ${from}] ${text}`],
    { cwd: FM_HOME, env: { ...env, FM_HOME }, stdout: "ignore", stderr: "ignore", timeout: 5000 }));
  return await proc.exited === 0;
}

// Files a Firstmate inbox note; true when the inbox took it. The claim instruction rides in the header bracket,
// so it reaches Firstmate with the text in one note and the owner's text stays the whole body.
function fileNote(requestId: string, text: string, claim = ""): boolean {
  if (stopping) return false;
  const head = `[iMessage from the owner; answer with fm-imessage${claim ? `; ${claim.replace(/\s*\n\s*/g, " ")}` : ""}]`;
  return Bun.spawnSync(
    [INBOX, "note", "--request-id", requestId, "--", `${head} ${text}`],
    { cwd: FM_HOME, env: { ...env, FM_HOME }, timeout: 5000 },
  ).exitCode === 0;
}

// Tries the attachments of his message again; once all are saved, files its note again with their paths.
async function fetchAgain(ref: Ref) {
  if (stopping) throw new Error("bridge stopping");
  const line = lineOf(ref);
  if (!line) throw Object.assign(new Error(`transport ${ref.line} is not set`), { permanent: true });
  const { text, failed } = await line.find(ref).then(noteText).catch((e) => {
    // A shutdown must not bury a download before its final inbox notice can be filed.
    throw stopping ? new Error("bridge stopping") : e;
  });
  if (stopping) throw new Error("bridge stopping");
  if (failed !== undefined) throw failed;
  if (text !== undefined && !fileNote(`${line.name}-${ref.id}-saved`, `(an earlier attachment is saved now) ${text}`)) {
    throw new Error("the inbox note failed");
  }
}

// Keep the newest inbound of each kind for proactive replies and startup recovery.
function rememberInbound(line: Line, message: LineMessage, ref: Ref, at: number) {
  if (at >= latestAt) {
    latest = message;
    latestRef = line.latest = ref;
    latestAt = at;
    recent.push(ref);
    recent.splice(0, Math.max(0, recent.length - 10));
    persistLatest(latestFile(line.name), `${message.space.id}\n${message.id}\n${at}\n`);
  }
  if (directChat.test(ref.space) && at >= proactiveAt) {
    proactiveRef = ref;
    strandedWake?.retry();
    proactiveAt = at;
    persistLatest(`${latestFile(line.name)}-direct`, `${ref.space}\n${ref.id}\n${at}\n`);
  }
}
// The Find My fix, fresh enough, as a point; cached briefly so a burst does not hammer the location client.
let locationCache: { at: number; loc: LocationPoint } | undefined;
let locationPending: Promise<LocationPoint | undefined> | undefined;
async function locationNow(fresh = false): Promise<LocationPoint | undefined> {
  if (!LOCATION_ENABLED) return undefined;
  if (!fresh && locationCache && Date.now() - locationCache.at < 30_000) return locationCache.loc;
  return locationPending ??= readLocation().finally(() => { locationPending = undefined; });
}

async function readLocation(): Promise<LocationPoint | undefined> {
  if (!raw) return undefined;
  try {
    const got = (await raw.locations.get(OWNER)) as LocationPoint & { locationTimestamp?: string };
    if (!Number.isFinite(got.latitude) || !Number.isFinite(got.longitude)) return undefined;
    const ts = typeof got.locationTimestamp === "string" ? Date.parse(got.locationTimestamp) : NaN;
    if (Number.isFinite(ts) && Date.now() - ts > LOCATION_MAX_AGE_MS) return undefined;
    locationCache = { at: Date.now(), loc: got };
    return got;
  } catch (e) {
    log("location")(e);
    return undefined;
  }
}

// One outbox item with one fixed bubble, threaded to his text `reply` when given; `ste` keeps it verbatim.
function queueQuietReply(ref: Ref, bubble: string, reply?: string) {
  const guid = `quiet-${crypto.randomUUID()}`;
  outbox.add({ ...ref, requestId: guid, requests: [], kind: "desk", guid, at: Date.now(), bubbles: [bubble], deskGeneration, deskSession, ...(reply === undefined ? {} : { reply }), ste: true });
}

function queueLocationNotice(ref: Ref, bubble: string, requestId: string) {
  return put({ ...ref, requestId, requests: [], bubbles: [bubble], ste: true });
}

async function answerQuietCommand(cmd: QuietCommand): Promise<string> {
  const places = loadPlaces(STATE);
  switch (cmd.kind) {
    case "list":
      return describePlaces(places);
    case "remove": {
      const next = places.filter((p) => p.name.toLowerCase() !== cmd.name.toLowerCase());
      if (next.length === places.length) return `No quiet place named “${cmd.name}”.`;
      savePlaces(STATE, next);
      return `Quiet place “${cmd.name}” removed.`;
    }
    case "add": {
      const loc = await locationNow(true); // a place is tagged where he is right now
      if (!loc) return "I can't see your location right now, so I can't add that place. Try again in a moment.";
      if (places.some((p) => p.name.toLowerCase() === cmd.name.toLowerCase())) return `Quiet place “${cmd.name}” already exists. Remove it first to add it again.`;
      savePlaces(STATE, [...places, { name: cmd.name, lat: loc.latitude, lon: loc.longitude, radiusM: PLACE_RADIUS_M }]);
      return `Quiet place “${cmd.name}” added: texts are held while you are within ${PLACE_RADIUS_M} m of here. Prefix a text with “urgent” to still get it through.`;
    }
  }
}

let heldTimer: NodeJS.Timeout | undefined;
function clearHeldTimer() {
  if (heldTimer) { clearInterval(heldTimer); heldTimer = undefined; }
}
function scheduleHeldCheck() {
  if (heldTimer) return;
  heldTimer = setInterval(() => void checkHeld(), HELD_CHECK_MS);
}
async function checkHeld() {
  const held = loadHeld(STATE);
  if (!held.length) { clearHeldTimer(); return; }
  const loc = await locationNow(true); // a leave must not wait out the arrival cache
  if (!loc) return; // cannot tell yet; keep waiting
  if (insideAny(loadPlaces(STATE), loc)) return; // still inside
  clearHeldTimer();
  saveHeld(STATE, []);
  const dest = proactiveRef ?? latestRef;
  if (!dest) return; // no chat to reach him yet; the next inbound text retries
  queueQuietReply(dest, digest(held, await zoneNow()));
  trace(dest.id, "quiet-digest");
}
// Commute brief: while a place named "home" or "office" exists, each poll samples the location once. A fresh
// fix meaningfully closer to one than the stored fix starts a trip toward it; the card then goes out once per
// trip, and the trip clears on arrival inside either destination. The card lists the open decisions and the
// finished work since the last card, from the firstmate home's status files (commute.ts). Location keeps only
// the last fix, in memory here and in state/commute.json; nothing else of the fixes persists.
let commuting = false;
async function pollCommute() {
  if (commuting || stopping) return;
  commuting = true;
  try {
    const places = destinationPlaces(loadPlaces(STATE));
    if (!places.length) return;
    const loc = await locationNow(true); // a departure must not wait out the arrival cache
    if (!loc) return;
    const st = loadCommute(STATE);
    const fix = { latitude: loc.latitude, longitude: loc.longitude, at: Math.floor(Date.now() / 1000), ...(Number.isFinite(loc.accuracy) ? { accuracy: loc.accuracy } : {}) };
    if (st.trip) {
      if (insideAny(places, loc)) {
        st.trip = undefined; // arrived: the trip ends, so the next trip can get its own card
        st.fix = fix;
        saveCommute(STATE, st);
        return;
      }
      if (st.trip.sentAt) return; // one card per trip, already out
      // The card is due but not out yet; fall through to send it.
    } else {
      if (!st.fix || Date.now() - st.fix.at * 1000 > 30 * 60_000) {
        st.fix = fix; // the first fix, or one too old to judge movement from, only starts the next comparison
        saveCommute(STATE, st);
        return;
      }
      const place = detectTrip(st.fix, fix, places);
      st.fix = fix;
      if (!place) {
        saveCommute(STATE, st);
        return;
      }
      st.trip = { place: place.name, sentAt: 0 };
    }
    const dest = proactiveRef ?? latestRef;
    if (!dest) { saveCommute(STATE, st); return; } // no chat yet; the trip stays due for the next poll
    const text = renderBrief(commuteBrief(FM_HOME, st.lastBriefAt ?? 0));
    st.trip!.sentAt = Math.floor(Date.now() / 1000);
    st.lastBriefAt = Math.floor(Date.now() / 1000);
    saveCommute(STATE, st);
    queueQuietReply(dest, text);
    trace(dest.id, "commute-brief");
  } catch (e) {
    log("commute brief")(e);
  } finally {
    commuting = false;
  }
}
// Mac-only tasks: the list goes out once when the fix arrives inside the place named "home" (mac-tasks.ts).
let macPolling = false;
async function pollMacHome() {
  if (macPolling || stopping) return;
  macPolling = true;
  try {
    await macHomeStep();
  } catch (e) {
    log("mac tasks")(e);
  } finally {
    macPolling = false;
  }
}
async function macHomeStep() {
  const home = loadPlaces(STATE).find((p) => p.name.toLowerCase() === "home");
  const loc = home && await locationNow(true);
  if (!home || !loc) return;
  const st = loadMac(STATE);
  const distance = metersBetween(loc, { latitude: home.lat, longitude: home.lon });
  const accuracy = loc.accuracy ?? 0;
  if (distance - accuracy <= home.radiusM && distance + accuracy > home.radiusM) return;
  const step = stepHome(st, distance <= home.radiusM);
  if (step.send) {
    const dest = proactiveRef;
    if (!dest || !queueLocationNotice(dest, step.send, `mac-arrival-${st.visit ?? 0}`)) return;
    trace(dest.id, "mac-tasks");
  }
  if (step.state !== st) saveMac(STATE, step.state);
}

// Errand nudge: one reminder per visit when the fix enters an open errand's radius (errands.ts).
let errandPolling = false;
async function pollErrands() {
  if (errandPolling || stopping) return;
  errandPolling = true;
  try {
    if (!loadErrands(STATE).some((e) => !e.done)) return;
    const loc = await locationNow(true);
    if (!loc) return;
    const errands = loadErrands(STATE);
    const step = stepErrands(errands, loadPlaces(STATE), loc);
    if (step.send.length) {
      const dest = proactiveRef;
      if (!dest) return;
      for (const errand of step.send) {
        if (!queueLocationNotice(dest, reminder(errand), `errand-arrival-${errand.id}-${errand.visit ?? 0}`)) return;
      }
      trace(dest.id, "errand-nudge");
    }
    if (step.errands.some((e, i) => e !== errands[i])) saveErrands(STATE, step.errands);
  } catch (e) {
    log("errands")(e);
  } finally {
    errandPolling = false;
  }
}
if (COMMUTE_POLL_MS > 0) setInterval(() => {
  void pollCommute();
  void pollMacHome();
  void pollErrands();
}, COMMUTE_POLL_MS);
function appendHeld(text: string, ref: Ref, placeName: string) {
  const held = loadHeld(STATE);
  held.push({ id: ref.id, at: Date.now(), text, place: placeName });
  saveHeld(STATE, held);
}

// A Mac-only task command is consumed here; only the direct chat can use it.
function macCommand(ref: Ref, mac: MacCommand) {
  if (!directChat.test(ref.space)) return;
  const source = `mac-command-${ref.line ?? "photon"}:${ref.space}:${ref.id}`;
  let st: MacState;
  try {
    st = loadMac(STATE);
  } catch {
    queueLocationNotice(ref, "I cannot read the Mac-only tasks.", source);
    return;
  }
  const out = runMac(st.tasks, mac, source);
  if (out.tasks !== st.tasks) saveMac(STATE, { ...st, tasks: out.tasks });
  queueLocationNotice(ref, out.reply, source);
  trace(ref.id, "mac-command");
}

// Quiet-place commands are answered here; every other text is held while he is inside a quiet place unless
// it is urgent. Returns true when the message is consumed here and must not route to the desk or Firstmate.
async function quietGate(ref: Ref, text: string): Promise<boolean> {
  if (!LOCATION_ENABLED) return false;
  const mac = parseMacCommand(text);
  if (mac) {
    macCommand(ref, mac);
    return true;
  }
  const errand = parseErrandCommand(text);
  if (errand) {
    if (!directChat.test(ref.space)) return true;
    const loc = errand.kind === "add" ? await locationNow(true) : undefined;
    const errands = loadErrands(STATE);
    const out = runErrand(errands, loadPlaces(STATE), errand, loc);
    if (out.errands !== errands) saveErrands(STATE, out.errands);
    queueLocationNotice(ref, out.reply, `errand-command-${ref.line ?? "photon"}:${ref.space}:${ref.id}`);
    trace(ref.id, "errand-command");
    return true;
  }
  const cmd = parseQuietCommand(text);
  if (cmd) {
    queueQuietReply(ref, await answerQuietCommand(cmd), ref.id);
    trace(ref.id, "quiet-command");
    return true;
  }
  const places = loadPlaces(STATE);
  if (!places.length || isUrgent(text)) return false;
  const loc = await locationNow();
  if (!loc) return false; // unknown location never holds
  const place = insideAny(places, loc);
  if (!place) {
    void checkHeld(); // outside now: release anything held
    return false;
  }
  appendHeld(text, ref, place.name);
  scheduleHeldCheck();
  trace(ref.id, "quiet-held");
  return true;
}

async function handle(line: Line, message: LineMessage) {
  const { text, failed } = await noteText(message);
  if (stopping) return;
  console.log(`fm-imessage: inbound ${line.name} ${message.content.type} -> ${text === undefined ? "ignored" : "note"}`);
  if (text === undefined) return;
  const ref = refOn(line.name, message.space.id, message.id);
  if (await quietGate(ref, text)) {
    heard(message.id, text);
    reads.add(ref);
    rememberInbound(line, message, ref, message.timestamp?.getTime() || Date.now());
    return;

  }
  const authored = authoredText(message.content);
  const target = DESK_SESSION ? quotedTarget(message.content) : undefined;
  const sentAt = message.timestamp?.getTime();
  const offer = message.sender?.id === OWNER && directDesk(ref) && authored !== undefined ? pendingOffer(ref, sentAt, target?.id) : undefined;
  const decision = offer && authored ? await reviewOffer(offer, authored, DIRECT_API) : "OTHER";
  if (offer && decision === "DISMISS") dismissOffer(offer);
  receive(`${line.name}-${message.id}`, text, ref, authored === undefined || !directChat.test(ref.space), authored, target ? target.id ?? "" : undefined,
    decision === "ACCEPT" ? sentAt : undefined, decision === "ACCEPT" ? offer?.guid : undefined);
  heard(message.id, text);
  if (failed !== undefined) {
    log("download an attachment")(failed);
    downloads.add(ref);
  }
  const at = message.timestamp?.getTime() || Date.now();
  rememberInbound(line, message, ref, at);
  reads.add(ref); // the text is durable in routing: it is taken in, whichever way it is answered
  trace(message.id, "inbound-held");
  const pending = pendingRoutes();
  if (!DESK_V2 && pending.some((r) => r.firstmate)) handoffPending();
}

// Persist the full input before marking it read or seen. A duplicate never opens another routing decision.
// The offer his text answers: the newest of a reply that carried a proposal and a poll that did, sent before he wrote.
function pendingOffer(ref: Ref, sentAt?: number, target?: string) {
  const parent = target ? routing.get(`photon-${target}`) : undefined;
  const prior = parent?.out?.proposal && !parent.dismissed && sameChat(parent.ref, ref) ? parent
    : [...routing.values()].filter((r) => !r.dismissed && r.out?.proposal && sameChat(r.ref, ref)).at(-1);
  const poll = latestPoll(ref.space);
  const asked = poll?.proposal && poll.at && (!prior?.out?.at || poll.at > prior.out.at) ? poll : undefined;
  const at = asked ? asked.at : prior?.out?.at;
  if (!at || !sentAt || sentAt < at) return;
  return asked ? { ...asked.proposal!, guid: asked.guid } : confirmedOffer(prior!.out);
}
function dismissOffer(offer: { guid: string }) {
  const ids = [...routing.values()].filter((r) => r.out?.guid === offer.guid && !r.dismissed).map((r) => r.requestId);
  if (ids.length) recordRoute({ ids, dismissed: true });
  closePollOffer(offer.guid);
}
function receive(requestId: string, text: string, ref: Ref, firstmate: boolean, authored = text, threadTarget?: string, assentTime?: number, acceptedGuid?: string) {
  if (routing.has(requestId)) return;
  const ownerDesk = deskOwnsInput({ requestId, ref, loop: DESK_V2 ? "v2" : undefined });
  const candidate = acceptedGuid !== undefined && ownerDesk && !firstmate ? pendingOffer(ref, assentTime, threadTarget) : undefined;
  const confirmation = candidate?.guid === acceptedGuid ? candidate : undefined;
  const received: Received = { requestId, text, ...(authored === text ? {} : { authored }), ref, memoryId: memory.msgs.length, firstmate, ...(ownerDesk ? { ownerDesk: true } : {}), ...(threadTarget === undefined ? {} : { threadTarget, replyToUs: threadTarget !== "" && !isOwnerBubble(threadTarget) }), ...(confirmation && { confirmation }), at: Date.now(), ...(DESK_V2 ? { loop: "v2" } : {}) };
  if (!DESK_V2) prefetchInboxStatus();
  recordRoute({ received });
  if (confirmation) dismissOffer(confirmation);
  ensureRemembered(received);
  flushRoutes();
  if (DESK_V2) cancelV2(ref);
  else cancelDesk();
  if (commandTypingSpace) typing(commandTypingSpace, false);
  desk.inboundText();
  scheduleDeadlines();
}

function authoredText(content: LineMessage["content"]): string | undefined {
  if (content.type === "text") return content.text;
  if (content.type === "markdown") return content.markdown;
  if (content.type === "reply" || content.type === "effect") return authoredText(content.content);
  if (content.type === "group") {
    const parts = content.items.map((m) => authoredText(m.content));
    return parts.every((part) => part !== undefined) ? parts.join("\n") : undefined;
  }
}

function heard(id: string, text: string) {
  said.delete(id);
  said.set(id, text);
  if (said.size > 100) said.delete(said.keys().next().value!);
}

// His edits, from the Photon line's own event stream: spectrum-ts consumes message.edited without passing it on.
// ponytail: an edit made while this stream is down is lost; replay events.catchUp if that matters.
async function watchEdits(client: AdvancedIMessage) {
  for (;;) {
    try {
      for await (const e of client.messages.subscribeEvents()) {
        if (e.type === "message.edited" && !e.isFromMe && (e.actor?.address ?? e.chatGuid.split(";-;")[1]) === OWNER) edited(e);
      }
    } catch (e) {
      log("edit stream")(e);
    }
    await Bun.sleep(5 * RETRY_MS);
  }
}

function edited(e: EventTypeMap["message.edited"]) {
  if (stopping) return;
  const text = e.content.text ?? "(no text)";
  const was = said.get(e.messageGuid) ?? "not known: the bridge did not see the text before the edit";
  console.log("fm-imessage: inbound edit -> note");
  const ref = routing.get(`photon-${e.messageGuid}`)?.ref ?? { space: e.chatGuid, id: e.messageGuid };
  receive(`photon-${e.messageGuid}-edit-${e.sequence}`, `[edited] ${text} (was: ${was})`, ref, true);
  heard(e.messageGuid, text);
  if (!DESK_V2) handoffPending();
}

// Every transport's messages, each message once even when two transports report it. A message that fails to be
// handled is released, so a webhook or catch-up delivers it again.
const delivered = new Set<string>();
for await (const [line, message] of inbound(lines, 1000, delivered)) {
  if (stopping) break;
  if (message.direction === "outbound") {
    line.markSeen?.(message.id);
    continue;
  }
  if (message.sender?.id !== OWNER) {
    console.log(`fm-imessage: ignored a ${line.name} message from ${message.sender?.id ?? "unknown"}`);
    line.markSeen?.(message.id);
    continue;
  }
  const handled = await handle(line, message).then(() => true, (e) => void log("failed to handle a message")(e));
  if (stopping) break;
  if (handled) line.markSeen?.(message.id);
  else {
    delivered.delete(message.id);
    line.release?.(message.id);
  }
}
