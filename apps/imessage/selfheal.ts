// Self-healing for the iMessage line (docs/imessage.md#self-healing). Event driven: systemd restarts the bridge when it
// stops sending WATCHDOG=1, and the bridge sends it only while the line is healthy (port answers, no desk turn stuck
// past the deadline, the pi-natives .node loads). A failed start that never became healthy counts as a failed heal;
// the second one in a row alerts the owner once, and so does an active slot that exhausts its retries. Run as
// `bun selfheal.ts start` from ExecStartPre, and as `bun selfheal.ts failed` from the OnFailure unit, which names the
// slot in FM_IMESSAGE_SLOT.
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, renameSync, rmSync, statSync, writeFileSync, copyFileSync, appendFileSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join, relative } from "node:path";
import { pathToFileURL } from "node:url";
import { readActive } from "./ownership.ts";

type Env = Record<string, string | undefined>;
type State = { pending: boolean; fails: number; alerted: boolean; deployAlerted: boolean; checkAlerted: boolean };

const home = (env: Env) => env.HOME || homedir();
export const stateDir = (env: Env = process.env) => env.STATE_DIRECTORY || `${home(env)}/.local/state/fm-imessage`;
const stateFile = (env: Env) => `${stateDir(env)}/selfheal.json`;
const emptyState = (): State => ({ pending: false, fails: 0, alerted: false, deployAlerted: false, checkAlerted: false });

export function loadState(env: Env = process.env): State {
  try {
    return { ...emptyState(), ...JSON.parse(readFileSync(stateFile(env), "utf8")) };
  } catch {
    return emptyState();
  }
}
function saveState(env: Env, state: State) {
  mkdirSync(stateDir(env), { recursive: true, mode: 0o700 });
  writeFileSync(`${stateFile(env)}.tmp`, JSON.stringify(state), { mode: 0o600 });
  renameSync(`${stateFile(env)}.tmp`, stateFile(env));
}

// The bridge reached a healthy beat: the last start worked. deployAlerted stays owned by deploy-failed/deploy-ok.
export function markHealthy(env: Env = process.env) {
  const state = loadState(env);
  if (state.pending || state.fails || state.alerted || state.checkAlerted) {
    saveState(env, { ...emptyState(), deployAlerted: state.deployAlerted });
  }
}

const run = async (cmd: string[], env: Env, timeout = 30_000) => {
  const proc = Bun.spawn(cmd, { env: env as Record<string, string>, stdout: "pipe", stderr: "pipe", timeout });
  const [out, code] = await Promise.all([new Response(proc.stdout).text(), proc.exited]);
  return { out, code };
};

// omp 19.1 unpacks natives into <version>/embedded-<hash>/; older omp put the .node files in <version>/ itself.
export function nativesDir(dir: string): string {
  if (!existsSync(dir)) return dir;
  const names = readdirSync(dir);
  if (names.some((f) => f.endsWith(".node"))) return dir;
  const embedded = names.filter((f) => f.startsWith("embedded-")).sort((a, b) => statSync(join(dir, b)).mtimeMs - statSync(join(dir, a)).mtimeMs);
  return embedded.length ? join(dir, embedded[0]) : dir;
}

// omp 19.4 ships one unsuffixed pi_natives.linux-x64.node; older omp ships a modern and a baseline build, and this CPU needs its own.
export const hasNative = (files: string[], avx2: boolean) =>
  files.includes("pi_natives.linux-x64.node") || files.includes(`pi_natives.linux-x64-${avx2 ? "modern" : "baseline"}.node`);

// Does every pi-natives .node under ~/.omp/natives/<omp version> load? Run in a child so a bad file cannot crash the bridge.
async function loads(base: string, env: Env): Promise<boolean> {
  const dir = nativesDir(base);
  const files = existsSync(dir) ? readdirSync(dir).filter((f) => f.endsWith(".node")) : [];
  if (!hasNative(files, /\bavx2\b/.test(readFileSync("/proc/cpuinfo", "utf8")))) return false;
  for (const file of files) {
    const code = `process.dlopen({ exports: {} }, ${JSON.stringify(join(dir, file))})`;
    if ((await run([process.execPath, "-e", code], env, 20_000)).code !== 0) return false;
  }
  return true;
}

// A compiled omp embeds its natives and unpacks them into $HOME/.omp/natives/<version> when a command like --help needs them, so a
// scratch HOME gives a fresh copy that is never half-written. Returns "ok", "repaired", or throws.
async function ompNatives(env: Env): Promise<"ok" | "repaired"> {
  const omp = env.FM_IMESSAGE_OMP || "omp";
  // omp built from npm packages (the bun install, the Nix package) is a script: it loads pi-natives from its own packages, which
  // bridgeNatives checks, and never writes ~/.omp/natives.
  const program = Bun.which(omp, { PATH: env.PATH });
  if (program && (await Bun.file(realpathSync(program)).slice(0, 2).text()) === "#!") return "ok";
  const version = (await run([omp, "--version"], env, 30_000)).out.trim().split("/").pop();
  if (!version) throw new Error("omp --version printed nothing");
  const dir = `${home(env)}/.omp/natives/${version}`;
  if (await loads(dir, env)) return "ok";
  const scratch = mkdtempSync(join(env.TMPDIR || "/tmp", "fm-natives-"));
  try {
    await run([omp, "--help"], { ...env, HOME: scratch }, 60_000);
    const freshBase = `${scratch}/.omp/natives/${version}`;
    if (!(await loads(freshBase, env))) throw new Error(`omp ${version} did not unpack natives that load`);
    const fresh = nativesDir(freshBase);
    const target = join(dir, relative(freshBase, fresh));
    mkdirSync(target, { recursive: true });
    for (const file of readdirSync(fresh)) {
      copyFileSync(join(fresh, file), join(target, `${file}.tmp`));
      renameSync(join(target, `${file}.tmp`), join(target, file));
    }
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
  if (!(await loads(dir, env))) throw new Error(`natives in ${dir} still do not load`);
  return "repaired";
}

// The bridge and the desk load @oh-my-pi/pi-natives from the install that omp's own packages resolve to (often the bun install
// cache), and that copy can lack its .node: the platform package holds the file and nothing copies it in. Probe the import in a
// child (runtime-selected path); on failure copy the missing .node files from the sibling platform package, atomically, and probe again.
export async function bridgeNatives(env: Env = process.env): Promise<"ok" | "repaired"> {
  const omp = Bun.which(env.FM_IMESSAGE_OMP || "omp", { PATH: env.PATH });
  if (!omp) throw new Error("omp is not on PATH");
  const entry = Bun.resolveSync("@oh-my-pi/pi-natives", dirname(realpathSync(omp)));
  const probe = async () => (await run([process.execPath, "-e", `await import(${JSON.stringify(pathToFileURL(entry).href)})`], env, 60_000)).code === 0;
  if (await probe()) return "ok";
  const pkg = dirname(dirname(entry));
  const platform = join(dirname(pkg), basename(pkg).replace(/^pi-natives/, `pi-natives-${process.platform}-${process.arch}`));
  const files = existsSync(platform) ? readdirSync(platform).filter((f) => f.endsWith(".node")) : [];
  if (!files.length) throw new Error(`pi-natives at ${pkg} does not load and ${platform} has no .node to copy`);
  for (const file of files) {
    copyFileSync(join(platform, file), join(dirname(entry), `${file}.tmp`));
    renameSync(join(dirname(entry), `${file}.tmp`), join(dirname(entry), file));
  }
  if (!(await probe())) throw new Error(`pi-natives at ${pkg} still does not load after copying ${files.join(", ")}`);
  return "repaired";
}

// Checks both places pi-natives is loaded from. Returns "ok", "repaired", or throws.
export async function natives(env: Env = process.env): Promise<"ok" | "repaired"> {
  const results = [await ompNatives(env), await bridgeNatives(env)];
  return results.includes("repaired") ? "repaired" : "ok";
}

// Tracks running desk turns so the heartbeat can see one stuck past the deadline.
export class Turns {
  private started = new Map<symbol, number>();
  begin(): () => void {
    const id = Symbol();
    this.started.set(id, Date.now());
    return () => void this.started.delete(id);
  }
  oldestMs(now = Date.now()): number {
    return this.started.size ? now - Math.min(...this.started.values()) : 0;
  }
}

// One alert per failure run: a text through the line when it answers, then an optional out-of-band relay command
// (FM_IMESSAGE_ALERT_RELAY_CMD, invoked as `<cmd...> -- <message>` with no shell), else one status line for Firstmate.
// preferStatus skips fm-imessage (whose exit 0 only means queued) when the transport itself may be down.
export async function alert(env: Env, message: string, key = "selfheal-failed", preferStatus = false) {
  if (!preferStatus) {
    const sent = await run([env.FM_IMESSAGE_SEND || "fm-imessage", "--key", key, "--", message], { ...env, FM_IMESSAGE_WAIT_S: "0" }, 30_000).catch(() => undefined);
    if (sent?.code === 0) return "text";
  }
  const relay = env.FM_IMESSAGE_ALERT_RELAY_CMD?.trim();
  if (relay) {
    const sent = await run([...relay.split(/\s+/), "--", message], env, 30_000).catch(() => undefined);
    if (sent?.code === 0) return "relay";
  }
  const file = env.FM_IMESSAGE_ALERT_STATUS || `${env.FM_HOME || home(env)}/state/imessage-selfheal.status`;
  mkdirSync(join(file, ".."), { recursive: true });
  appendFileSync(file, `failed [at=${Math.floor(Date.now() / 1000)}]: ${message}\n`);
  return "status";
}

// Report a skipped or failed deploy once per outage without blocking unrelated host switches on missing credentials.
export async function onDeployFailed(env: Env = process.env, reason = "unknown reason") {
  const state = loadState(env);
  if (state.deployAlerted) return "suppressed";
  state.deployAlerted = true;
  if (state.alerted) {
    saveState(env, state);
    return "suppressed";
  }
  state.alerted = true;
  saveState(env, state);
  return alert(env, `iMessage deploy stopped: ${reason}`, "deploy-failed", true);
}

// Re-arm deploy outage alerts after a deploy succeeds.
export function onDeployOk(env: Env = process.env) {
  const state = loadState(env);
  if (state.deployAlerted) {
    state.deployAlerted = false;
    saveState(env, state);
  }
}

async function probeBridgeHealth(port: number): Promise<{ up: boolean; reason?: string }> {
  try {
    const res = await fetch(`http://127.0.0.1:${port}/health?transport=1`, {
      headers: { "X-Firstmate": "1" },
      signal: AbortSignal.timeout(5000),
    });
    const text = (await res.text()).trim();
    if (!res.ok) {
      return { up: false, reason: `transport health answered ${res.status}` };
    }
    if (text.startsWith("{")) {
      const data = JSON.parse(text) as { ok?: boolean; transports?: Record<string, { connected?: boolean; lastError?: string }> };
      if (data.ok === false) {
        const down = Object.entries(data.transports || {}).filter(([, t]) => !t.connected).map(([n]) => n);
        return { up: false, reason: down.length ? `disconnected transport: ${down.join(", ")}` : "no connected transport" };
      }
    }
    return { up: true };
  } catch {
    return { up: false, reason: `does not answer /health on port ${port}` };
  }
}

// Periodic check for the bridge outside the slot process: catches skipped deploys and disconnected transports once per outage.
export async function onCheck(env: Env = process.env) {
  const slot = readActive(stateDir(env));
  const port = Number(env.FM_IMESSAGE_PORT || 8765);
  const probe = slot ? await probeBridgeHealth(port) : { up: false, reason: "no active slot is deployed" };
  const state = loadState(env);
  if (probe.up) {
    if (state.checkAlerted || state.alerted) {
      state.checkAlerted = false;
      state.alerted = false;
      saveState(env, state);
    }
    return "ok";
  }
  if (state.alerted || state.checkAlerted || state.deployAlerted) return "suppressed";
  state.checkAlerted = true;
  state.alerted = true;
  saveState(env, state);
  const reason = slot ? `slot ${slot} ${probe.reason}` : probe.reason;
  return alert(env, `iMessage bridge is down: ${reason}`, "check-failed", true);
}

async function alertIfNeeded(env: Env, state: State, exhaustedSlot?: string) {
  if (state.alerted || (!exhaustedSlot && state.fails < 2)) return;
  // A bridge that answers with a connected transport is healed: send nothing and forget the bridge failure.
  const port = Number(env.FM_IMESSAGE_PORT || 8765);
  const probe = await probeBridgeHealth(port);
  if (probe.up) return saveState(env, { ...emptyState(), deployAlerted: state.deployAlerted });
  state.alerted = true;
  saveState(env, state);
  await alert(env, exhaustedSlot ? `iMessage slot ${exhaustedSlot} exhausted its retries; the bridge needs a human`
    : `iMessage self-heal failed ${state.fails} times in a row; the bridge needs a human`, "selfheal-failed", true);
}

// ExecStartPre: count a previous start that never became healthy, then check and repair the natives.
export async function onStart(env: Env = process.env) {
  const state = loadState(env);
  if (state.pending) state.fails++;
  try {
    const result = await natives(env);
    if (result === "repaired") console.log("fm-imessage: pi-natives repaired from the omp binary");
    state.pending = true;
    saveState(env, state);
    await alertIfNeeded(env, state);
  } catch (e) {
    console.error(`fm-imessage: natives check failed: ${e instanceof Error ? e.message : e}`);
    state.fails++;
    state.pending = false;
    saveState(env, state);
    await alertIfNeeded(env, state);
    throw e;
  }
}

// OnFailure: count the exhausted retry budget and alert without resetting the slot's start limit.
async function onFailed(env: Env = process.env) {
  const slot = env.FM_IMESSAGE_SLOT;
  if (!slot || readActive(stateDir(env)) !== slot) return;
  const state = loadState(env);
  state.fails++;
  state.pending = false;
  saveState(env, state);
  await alertIfNeeded(env, state, slot);
}

// The watchdog heartbeat. Does nothing without WatchdogSec= (systemd sets WATCHDOG_USEC), so a hand run is unaffected.
export function heartbeat(o: { env: Env; port: number; turns: Turns; stopping: () => boolean }) {
  const usec = Number(o.env.WATCHDOG_USEC);
  if (!usec) return;
  const deadlineMs = Number(o.env.FM_IMESSAGE_TURN_DEADLINE_MS || 900_000);
  let busy = false;
  const beat = async () => {
    if (busy || o.stopping()) return;
    busy = true;
    try {
      if (o.turns.oldestMs() > deadlineMs) return console.error("fm-imessage: a desk turn is stuck; watchdog heartbeat withheld");
      const answer = await fetch(`http://127.0.0.1:${o.port}/health`, { headers: { "X-Firstmate": "1" }, signal: AbortSignal.timeout(10_000) });
      if (!answer.ok) return console.error(`fm-imessage: /health answered ${answer.status}; watchdog heartbeat withheld`);
      if ((await natives(o.env)) === "repaired") console.log("fm-imessage: pi-natives repaired from the omp binary");
      markHealthy(o.env);
      Bun.spawn(["systemd-notify", "WATCHDOG=1"], { stdout: "ignore", stderr: "ignore" });
    } catch (e) {
      console.error(`fm-imessage: health check failed: ${e instanceof Error ? e.message : e}; watchdog heartbeat withheld`);
    } finally {
      busy = false;
    }
  };
  void beat();
  setInterval(beat, Math.min(60_000, usec / 4000)).unref();
}

if (import.meta.main) {
  const mode = process.argv[2];
  if (mode === "start") await onStart().catch(() => process.exit(1));
  else if (mode === "failed") await onFailed().catch(() => process.exit(1));
  else if (mode === "deploy-failed") await onDeployFailed(process.env, process.argv.slice(3).join(" ") || "unknown reason").catch(() => process.exit(1));
  else if (mode === "deploy-ok") onDeployOk(process.env);
  else if (mode === "check") await onCheck(process.env).catch(() => process.exit(1));
  else throw new Error("usage: selfheal.ts start|failed|deploy-failed <reason>|deploy-ok|check");
}
