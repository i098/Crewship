#!/usr/bin/env bun
// The only install path for the iMessage bridge (docs/imessage.md#rolling-deploys). Starts the staged build as a
// standby slot beside the running one, gates the cutover on its health check, hands the line over, confirms one
// outbox pass, and rolls back to the old slot on any failure.
//   imessage-deploy.ts            roll the build in <dir>/stage out (run it as `bun ~/.local/bin/imessage-deploy.ts`)
//   imessage-deploy.ts needed     exit 3 when the staged build and units differ from the last deployed ones, or no slot is recorded
//   imessage-deploy.ts follow     the front unit's process: boot, then follow the slot until it stops or exhausts its retries
//   imessage-deploy.ts stop-all   stop every slot unless a deploy is running (the front unit's ExecStop)
//   imessage-deploy.ts recover    reset the active slot's start limit, start it, then start the front
// Env: FM_IMESSAGE_DIR (required), STATE_DIRECTORY, FM_IMESSAGE_PORT (8765), FM_IMESSAGE_NEXT_PORT (8766),
// FM_DEPLOY_SYSTEMCTL (systemctl; a program with optional leading arguments, split on whitespace, then --user is added), FM_DEPLOY_CGROUP_FILE (/proc/self/cgroup),
// FM_DEPLOY_SOURCE_DIR (git worktree of the staged build; default: the dir of this file).
import {
  appendFileSync,
  chmodSync,
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  renameSync,
  rmSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { holdLock, readActive, setActive } from "./ownership.ts";

const env = process.env;
const DIR =
  env.FM_IMESSAGE_DIR ||
  (() => {
    throw new Error("imessage-deploy: FM_IMESSAGE_DIR is not set");
  })();
const STATE = env.STATE_DIRECTORY || `${env.HOME}/.local/state/fm-imessage`;
const PORT = Number(env.FM_IMESSAGE_PORT || 8765);
const NEXT = Number(env.FM_IMESSAGE_NEXT_PORT || 8766);
const SYSTEMCTL = (env.FM_DEPLOY_SYSTEMCTL || "systemctl").trim().split(/\s+/);
const FRONT = "fm-imessage.service";
const GATE_MS = Number(env.FM_DEPLOY_GATE_MS || 420_000);
const OWN_MS = Number(env.FM_DEPLOY_OWN_MS || 120_000);
const BACK_MS = Number(env.FM_DEPLOY_BACK_MS || 420_000);
const SETTLE_MS = Number(env.FM_DEPLOY_SETTLE_MS || 120_000);

const say = (line: string) => console.log(`imessage-deploy: ${line}`);
const unit = (slot: string) => `fm-imessage@${slot}.service`;
async function sc(...args: string[]) {
  const proc = Bun.spawn([...SYSTEMCTL, "--user", ...args], {
    stdout: "pipe",
    stderr: "pipe",
  });
  const [out, code] = await Promise.all([
    new Response(proc.stdout).text(),
    proc.exited,
  ]);
  return { out: out.trim(), code };
}
const active = async (name: string) =>
  (await sc("is-active", "--quiet", name)).code === 0;
// The bridge from before slots is the front unit's own process: it is live when the main port answers /health while no slot
// unit runs and no active file names a slot. The front unit's follow process never answers /health. After a rollback it is the slot "legacy".
const slotUp = async () =>
  (
    await Promise.all(["blue", "green", "legacy"].map((s) => active(unit(s))))
  ).some(Boolean);
const legacyRunning = async () =>
  (await active(unit("legacy"))) ||
  (readActive(STATE) === undefined &&
    !(await slotUp()) &&
    (await get(PORT, "/health")).ok);
const get = (port: number, path: string, method = "GET") =>
  fetch(`http://127.0.0.1:${port}${path}`, {
    method,
    headers: { "X-Firstmate": "1" },
    signal: AbortSignal.timeout(40_000),
  }).then(
    async (r) => ({ ok: r.ok, body: (await r.text()).trim() }),
    () => ({ ok: false, body: "no answer" }),
  );

// A unit that is still starting is not gone; one that failed, stopped, or waits to restart is.
const gone = async (name: string) =>
  /^(failed|inactive)$|auto-restart/m.test(
    (await sc("show", name, "-p", "ActiveState", "-p", "SubState", "--value"))
      .out,
  );

// A slot that is starting or waiting to restart is not down yet: wait for it to settle, then ask whether it serves.
async function serving(slot: string) {
  const end = Date.now() + SETTLE_MS;
  while (
    Date.now() < end &&
    (await sc("show", unit(slot), "-p", "ActiveState", "--value")).out.split(
      "\n",
    )[0] === "activating"
  )
    await Bun.sleep(Number(env.FM_DEPLOY_POLL_MS || 3000));
  return active(unit(slot));
}

// Polls `check` until it passes, the unit is gone, or the time is up. Returns the last answer.
async function until(
  ms: number,
  check: () => Promise<{ ok: boolean; body: string }>,
  slot: string,
): Promise<{ ok: boolean; body: string }> {
  const end = Date.now() + ms;
  let last = { ok: false, body: "timed out" };
  while (Date.now() < end) {
    last = await check();
    if (last.ok) return last;
    if (await gone(unit(slot)))
      return { ok: false, body: `${unit(slot)} stopped: ${last.body}` };
    await Bun.sleep(Number(env.FM_DEPLOY_POLL_MS || 3000));
  }
  return last;
}

function install(slot: string) {
  const stage = `${DIR}/stage`;
  if (!existsSync(`${stage}/bridge.ts`))
    throw new Error(`no staged build in ${stage}`);
  rmSync(`${DIR}/${slot}`, { recursive: true, force: true });
  // Dereference symlinks so a read-only Nix store stage becomes a writable slot directory.
  cpSync(stage, `${DIR}/${slot}`, { recursive: true, dereference: true });
  chmodSync(`${DIR}/${slot}`, 0o755);
  copyModules(`${DIR}/${slot}`);
}

// Each slot owns its node_modules, so an SDK upgrade in <dir> reaches only the slot installed after it and a rollback keeps the old SDK.
function copyModules(slotDir: string) {
  cpSync(`${DIR}/node_modules`, `${slotDir}/node_modules`, {
    recursive: true,
    dereference: true,
  });
}

// The files from before slots live in <dir> itself; keep a copy as the rollback target of the first rolling install.
function snapshotLegacy() {
  if (existsSync(`${DIR}/legacy/bridge.ts`)) return;
  rmSync(`${DIR}/legacy.tmp`, { recursive: true, force: true });
  mkdirSync(`${DIR}/legacy.tmp`, { recursive: true });
  for (const e of readdirSync(DIR, { withFileTypes: true })) {
    if (e.isFile() && /\.(ts|yml)$/.test(e.name))
      cpSync(`${DIR}/${e.name}`, `${DIR}/legacy.tmp/${e.name}`);
    if (e.isDirectory() && e.name === "ste-vale")
      cpSync(`${DIR}/${e.name}`, `${DIR}/legacy.tmp/${e.name}`, {
        recursive: true,
      });
  }
  copyModules(`${DIR}/legacy.tmp`);
  rmSync(`${DIR}/legacy`, { recursive: true, force: true });
  renameSync(`${DIR}/legacy.tmp`, `${DIR}/legacy`);
}

// Probe items a failed deploy left in the outbox would only confuse the next bridge.
function dropProbes() {
  const dir = `${STATE}/outbox`;
  if (!existsSync(dir)) return;
  for (const f of readdirSync(dir).filter((n) => n.endsWith(".json"))) {
    try {
      if (JSON.parse(readFileSync(`${dir}/${f}`, "utf8")).probe)
        unlinkSync(`${dir}/${f}`);
    } catch {}
  }
}

async function rollback(
  cur: string,
  target: string,
  why: string,
): Promise<never> {
  say(`FAILED: ${why}; rolling back to ${cur}`);
  await stopSlot(target);
  setActive(STATE, cur);
  dropProbes();
  if ((await slotState(cur)) !== "failed") await sc("start", unit(cur));
  const back = await until(BACK_MS, () => get(PORT, "/health"), cur);
  await sc("start", FRONT);
  say(
    back.ok
      ? `${cur} serves again; the failed build is ${target}`
      : `${cur} did not answer /health after the rollback: ${back.body}`,
  );
  process.exit(1);
}

// With no slot serving there is nothing to protect and no standby to gate: start the new slot as the owner. If it does not
// come up, the previous slot is put back.
async function startUngated(
  cur: string | undefined,
  prior: string | undefined,
  target: string,
) {
  const restore = cur && (await slotState(cur)) !== "failed" ? cur : undefined;
  if (restore) await sc("stop", unit(restore));
  if (!prior) await sc("stop", FRONT);
  setActive(STATE, target);
  await sc("start", unit(target));
  const up = await until(BACK_MS, () => get(PORT, "/health"), target);
  if (up.ok) return finish(cur, target);
  await stopSlot(target);
  if (cur) setActive(STATE, cur);
  else rmSync(`${STATE}/active`, { force: true });
  if (restore) await sc("start", unit(restore));
  await sc("start", FRONT);
  throw new Error(`${target} did not answer /health: ${up.body}`);
}

async function deploy() {
  mkdirSync(STATE, { recursive: true, mode: 0o700 });
  const lock = await holdLock(`${STATE}/deploy.lock`, 900_000);
  if (!lock) throw new Error("another imessage-deploy holds the lock");
  const prior = readActive(STATE);
  const cur = prior ?? ((await legacyRunning()) ? "legacy" : undefined);
  const live =
    cur === "legacy" ? await legacyRunning() : cur ? await serving(cur) : false;
  const target = cur === "blue" ? "green" : "blue";
  if (cur === "legacy") snapshotLegacy();
  await stopSlot(target);
  install(target);
  say(`staged ${target}; serving slot: ${live ? cur : "none"}`);

  if (!live) return startUngated(cur, prior, target);

  setActive(STATE, cur!); // the new slot starts as standby
  await sc("start", unit(target));
  const gate = await until(GATE_MS, () => get(NEXT, "/ready"), target);
  if (!gate.ok) {
    await stopSlot(target);
    say(
      `FAILED: health gate of ${target}: ${gate.body}; ${cur} was not touched`,
    );
    if (prior === undefined) rmSync(`${STATE}/active`, { force: true });
    process.exit(1);
  }
  say(`${target} passed the gate: ${gate.body}`);

  setActive(STATE, target); // the handover: the old slot stops, the new one takes the lock, the port and the outbox
  await stopSlot(cur!);
  if (cur === "legacy") await sc("stop", FRONT);
  const own = await until(OWN_MS, () => get(PORT, "/health"), target);
  if (!own.ok)
    return rollback(
      cur!,
      target,
      `${target} did not take the line: ${own.body}`,
    );
  const probe = await get(PORT, "/probe", "POST");
  if (!probe.ok)
    return rollback(cur!, target, `${target} probe: ${probe.body}`);
  say(`${target} confirmed one outbox pass`);
  await finish(cur, target);
}

// After the line is handed over, the old slot dir is copied beside itself and the deploy is recorded. The next deploy replaces the old
// slot's dir, so the copy is the way back; nothing here deletes an older copy. A failure here must not undo a deploy that serves the line.
function keep(cur: string | undefined, target: string) {
  const attempt = (what: string, run: () => void) => {
    try {
      run();
    } catch (e) {
      say(`WARNING: could not ${what}: ${e instanceof Error ? e.message : e}`);
    }
  };
  attempt("keep a copy of the old slot", () => {
    if (!cur || !existsSync(`${DIR}/${cur}`)) return;
    const stamp = new Date()
      .toISOString()
      .replace(/[-:]/g, "")
      .replace("T", "-")
      .slice(0, 15);
    cpSync(`${DIR}/${cur}`, `${DIR}/${cur}.bak-${stamp}`, {
      recursive: true,
      verbatimSymlinks: true,
    });
  });
  attempt("record this deploy", () => {
    let commit = "none"; // not a git worktree, or no git on the host
    try {
      const git = Bun.spawnSync(
        [
          "git",
          "-C",
          env.FM_DEPLOY_SOURCE_DIR || import.meta.dir,
          "rev-parse",
          "HEAD",
        ],
        { stderr: "ignore" },
      );
      if (git.exitCode === 0) commit = git.stdout.toString().trim();
    } catch {}
    const bridge = new Bun.CryptoHasher("sha256")
      .update(readFileSync(`${DIR}/${target}/bridge.ts`))
      .digest("hex");
    appendFileSync(
      `${STATE}/deploys.jsonl`,
      JSON.stringify({
        time: new Date().toISOString(),
        slot: target,
        commit,
        bridge_sha256: bridge,
      }) + "\n",
    );
  });
}

async function finish(cur: string | undefined, target: string) {
  writeFileSync(`${STATE}/deployed.tmp`, await buildHash());
  renameSync(`${STATE}/deployed.tmp`, `${STATE}/deployed`);
  await sc("start", FRONT);
  keep(cur, target);
  say(`${target} serves the line`);
}

// What a deploy rolls out: the staged files, the rendered units and the installed SDK version. A failed deploy leaves the record unchanged,
// so the next apply sees the difference and tries again.
async function buildHash() {
  const hash = new Bun.CryptoHasher("sha256");
  const add = (dir: string, prefix = "") => {
    for (const e of readdirSync(dir, { withFileTypes: true }).sort((a, b) =>
      a.name.localeCompare(b.name),
    )) {
      const full = `${dir}/${e.name}`;
      const st = statSync(full);
      if (st.isDirectory()) add(full, `${prefix}${e.name}/`);
      else if (st.isFile())
        hash.update(`${prefix}${e.name}\0`).update(readFileSync(full));
    }
  };
  add(`${DIR}/stage`);
  const units = env.FM_DEPLOY_UNIT_DIR || `${env.HOME}/.config/systemd/user`;
  for (const f of ["fm-imessage.service", "fm-imessage@.service"])
    if (existsSync(`${units}/${f}`)) hash.update(readFileSync(`${units}/${f}`));
  const sdk = `${DIR}/node_modules/spectrum-ts/package.json`;
  if (existsSync(sdk)) hash.update(readFileSync(sdk));
  return hash.digest("hex");
}

async function needed() {
  const slot = readActive(STATE);
  const recorded = existsSync(`${STATE}/deployed`)
    ? readFileSync(`${STATE}/deployed`, "utf8").trim()
    : "";
  const same = slot && recorded === (await buildHash());
  say(
    same
      ? `${slot} runs the staged build`
      : "the staged build is not deployed yet",
  );
  process.exit(same ? 0 : 3);
}

async function follow() {
  await boot();
  for (;;) {
    await Bun.sleep(Number(env.FM_DEPLOY_FOLLOW_MS || 5000));
    const lock = await holdLock(`${STATE}/deploy.lock`, 0);
    if (!lock) continue; // a deploy is moving the line
    try {
      const slot = readActive(STATE);
      const state = slot ? await slotState(slot) : "";
      if (!state || state === "failed" || state === "inactive") {
        say(`no slot serves the line (active: ${slot ?? "none"})`);
        // 78 keeps the front down: a failed slot spent its start limit and no slot was ever installed, so only `recover` or a deploy helps.
        // A stopped slot needs only a front restart: boot starts it.
        return state === "inactive" ? 1 : 78;
      }
    } finally {
      lock.release();
    }
  }
}

async function slotState(slot: string) {
  const { code, out } = await sc(
    "show",
    unit(slot),
    "-p",
    "ActiveState",
    "--value",
  );
  if (code !== 0)
    throw new Error(`cannot read ${unit(slot)} state (systemctl exit ${code})`);
  return out.split("\n", 1)[0];
}

async function stopSlot(slot: string) {
  if ((await slotState(slot)) !== "failed") await sc("stop", unit(slot));
}

async function boot() {
  const slot = readActive(STATE);
  if (!slot) return;
  if ((await slotState(slot)) === "inactive") await sc("start", unit(slot));
}

async function recover() {
  const lock = await holdLock(`${STATE}/deploy.lock`, 10_000);
  if (!lock) throw new Error("another imessage-deploy holds the lock");
  try {
    const slot = readActive(STATE);
    if (!slot) throw new Error("no active slot to recover");
    for (const [action, name] of [
      ["reset-failed", unit(slot)],
      ["start", unit(slot)],
      ["start", FRONT],
    ] as const) {
      const { code } = await sc(action, name);
      if (code !== 0)
        throw new Error(`cannot ${action} ${name} (systemctl exit ${code})`);
    }
  } finally {
    lock.release();
  }
}

async function stopAll() {
  const lock = await holdLock(`${STATE}/deploy.lock`, 10_000);
  if (!lock) return; // follow holds the lock for a few ms per poll; a deploy holds it for minutes and owns the units
  try {
    for (const slot of ["blue", "green", "legacy"]) await stopSlot(slot);
  } finally {
    lock.release();
  }
}

// Stopping a bridge unit kills its whole cgroup (KillMode=mixed on a slot, the default on the front): a deploy that runs inside it dies with it and leaves the line down.
function refuseInsideBridgeUnit() {
  const file = env.FM_DEPLOY_CGROUP_FILE || "/proc/self/cgroup";
  const unitName = /(?:^|\/)(fm-imessage(?:@[^/]+)?\.service)(?:\/|$)/m.exec(
    readFileSync(file, "utf8"),
  )?.[1];
  if (!unitName) return;
  say(
    `refused: this process runs inside ${unitName}, and a deploy stops that unit and kills itself; run it outside the bridge units, for example with systemd-run --user --scope`,
  );
  process.exit(1);
}

const mode = process.argv[2];
if (mode === "follow")
  process.exit(
    await follow().catch((e) => {
      say(e.message);
      return 1;
    }),
  );
else if (mode === "needed") await needed();
else if (mode === "stop-all") await stopAll();
else if (mode === "recover") {
  await recover();
  process.exit(0);
} else if (mode === undefined) {
  refuseInsideBridgeUnit();
  await deploy().then(
    () => process.exit(0),
    (e) => {
      say(`FAILED: ${e instanceof Error ? e.message : e}`);
      process.exit(1);
    },
  );
} else
  throw new Error(
    "usage: bun ~/.local/bin/imessage-deploy.ts [needed|follow|stop-all|recover] (FM_DEPLOY_SYSTEMCTL: systemctl program with optional leading arguments)",
  );
