// Who owns the line (docs/imessage.md#rolling-deploys). A slot bridge (FM_IMESSAGE_SLOT) owns the inbound loop and the
// outbox only while its slot is named in $STATE/active, it holds the exclusive flock $STATE/owner.lock, and the main
// port is free. Until then it is standby: it serves GET /ready and /health on the second port and nothing else.
import { lstatSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { homedir } from "node:os";

type Env = Record<string, string | undefined>;
const currentUid = () => (typeof process.getuid === "function" ? process.getuid() : undefined);

function validateStatePath(raw: string, label: string): string {
  if (!raw || raw.trim() !== raw || /[\0\r\n]/.test(raw) || !raw.startsWith("/")) {
    throw new Error(`fm-imessage: ${label} must be an absolute path`);
  }
  const segments = raw.split("/");
  if (segments.includes("..") || segments.includes(".")) {
    throw new Error(`fm-imessage: ${label} must not contain relative segments`);
  }
  const normalized = raw.replace(/\/+/g, "/").replace(/\/$/, "");
  if (!normalized) throw new Error(`fm-imessage: ${label} must not be '/'`);
  return normalized;
}

export function checkStateDir(dir: string, expectedUid = currentUid(), requireExists = false): string {
  let st;
  try {
    st = lstatSync(dir);
  } catch (e) {
    if (!requireExists && (e as NodeJS.ErrnoException).code === "ENOENT") return dir;
    throw new Error(`fm-imessage: cannot inspect state directory ${dir}: ${e instanceof Error ? e.message : e}`);
  }
  if (st.isSymbolicLink()) throw new Error(`fm-imessage: state directory ${dir} must not be a symlink`);
  if (!st.isDirectory()) throw new Error(`fm-imessage: state directory ${dir} must be a directory`);
  if (expectedUid !== undefined && st.uid !== expectedUid) {
    throw new Error(`fm-imessage: state directory ${dir} is owned by uid ${st.uid}, expected ${expectedUid}`);
  }
  return dir;
}

export function stateDir(env: Env = process.env, expectedUid = currentUid()): string {
  if (Object.prototype.hasOwnProperty.call(env, "STATE_DIRECTORY") && env.STATE_DIRECTORY !== undefined) {
    return checkStateDir(validateStatePath(env.STATE_DIRECTORY, "STATE_DIRECTORY"), expectedUid);
  }
  const base = validateStatePath(env.HOME ?? homedir(), "HOME");
  return checkStateDir(`${base}/.local/state/fm-imessage`, expectedUid);
}

export function ensureStateDir(env: Env = process.env, expectedUid = currentUid()): string {
  const dir = stateDir(env, expectedUid);
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  return checkStateDir(dir, expectedUid, true);
}

const activeFile = (state: string) => `${state}/active`;

export function readActive(state: string): string | undefined {
  try { return readFileSync(activeFile(state), "utf8").trim() || undefined; } catch { return undefined; }
}

export function setActive(state: string, slot: string) {
  const dir = checkStateDir(validateStatePath(state, "STATE_DIRECTORY"));
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  checkStateDir(dir, currentUid(), true);
  writeFileSync(`${activeFile(dir)}.tmp`, `${slot}\n`, { mode: 0o600 });
  renameSync(`${activeFile(dir)}.tmp`, activeFile(dir));
}

// Holds `file` exclusively until release() or the holder dies: flock runs a cat that ignores SIGTERM and ends when its
// stdin closes, so a crashed or stopping bridge keeps the lock until the process is really gone. Resolves null on timeout;
// waitMs 0 tries once.
export async function holdLock(file: string, waitMs = Infinity): Promise<{ release(): void } | null> {
  const proc = Bun.spawn(["flock", "-x", ...(waitMs === 0 ? ["-n"] : []), file, "sh", "-c", 'trap "" TERM; echo held; exec cat'], { stdin: "pipe", stdout: "pipe", stderr: "inherit" });
  const reader = proc.stdout.getReader();
  const got = await Promise.race([reader.read().then((r) => !!r.value), ...(waitMs === 0 || waitMs === Infinity ? [] : [Bun.sleep(waitMs).then(() => false)])]);
  if (!got) {
    proc.kill("SIGKILL");
    return null;
  }
  return { release: () => { proc.stdin.end(); } };
}

export async function portFree(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const probe = createServer().once("error", () => resolve(false)).listen(port, "127.0.0.1", () => probe.close(() => resolve(true)));
  });
}
