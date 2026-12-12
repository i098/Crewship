// The desk's omp children run as transient systemd user services that cannot reach the bridge: no write access to the live
// slots, `stage/` or the unit files, no deploy tool, no path to the user manager (so no `systemctl --user`), and no way to
// gain privileges. Each desk process keeps its own work: the state directory stays writable, and the network and the model
// credentials (passed by name from the bridge environment) are unchanged. Off unless the slot unit sets FM_IMESSAGE_DESK_SANDBOX=1.
// Env: FM_IMESSAGE_DIR (the bridge root: slots and stage/), FM_IMESSAGE_DEPLOY_TOOL, STATE_DIRECTORY, XDG_RUNTIME_DIR, FM_IMESSAGE_SLOT.
type Env = Record<string, string | undefined>;
export type Run = { argv: string[]; env: Env };

// Control commands only need local process and user-session settings.
export function controlEnv(env: Env): Env {
  const names = ["PATH", "HOME", "USER", "LANG", "TMPDIR", "FM_HOME", "XDG_CONFIG_HOME",
    "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XDG_STATE_HOME", "FAKE_DIR"];
  return Object.fromEntries(names.filter(name => env[name] !== undefined).map(name => [name, env[name]]));
}

function need(env: Env, name: string): string {
  const value = env[name];
  if (!value) throw new Error(`desk sandbox: ${name} is not set`);
  if (/\s/.test(value)) throw new Error(`desk sandbox: ${name} must not contain whitespace`); // the property value is a space-separated list
  return value;
}

// The `Name=value` systemd properties of one desk process. `maxSec` ends a process whose caller has gone away at its own timeout.
export function sandboxProperties(env: Env, maxSec?: number): string[] {
  const root = need(env, "FM_IMESSAGE_DIR");
  const runtime = need(env, "XDG_RUNTIME_DIR");
  const home = need(env, "HOME");
  const state = env.STATE_DIRECTORY || `${home}/.local/state/fm-imessage`;
  const units = `${env.XDG_CONFIG_HOME || `${home}/.config`}/systemd/user`;
  return [
    "NoNewPrivileges=yes",
    "PrivateTmp=yes",
    `ReadOnlyPaths=${root} -${units}`,
    `ReadWritePaths=${state}`,
    // The user manager answers on its private socket and on the user bus; without both, systemctl --user and systemd-run --user fail.
    `InaccessiblePaths=-${need(env, "FM_IMESSAGE_DEPLOY_TOOL")} -${runtime}/systemd -${runtime}/bus`,
    `InaccessiblePaths=-${home}/super.env -${home}/.config/crewship/credentials -${home}/.config/fleet-secrets.env -${home}/.ssh`,
    ...(env.FM_IMESSAGE_SLOT ? [`BindsTo=fm-imessage@${env.FM_IMESSAGE_SLOT}.service`] : []), // the desk stops with its slot, as it did in the slot's cgroup
    ...(maxSec ? [`RuntimeMaxSec=${Math.ceil(maxSec)}`] : []),
  ];
}

// `bridge` is the bridge's own environment, `env` the child's. The child gets only `env`, by name: no value appears in an argv.
export function sandboxed(bridge: Env, argv: string[], env: Env, o: { cwd?: string; maxSec?: number } = {}): Run {
  if (bridge.FM_IMESSAGE_DESK_SANDBOX !== "1") return { argv, env };
  const names = Object.keys(env).filter((name) => env[name] !== undefined);
  return {
    argv: ["systemd-run", "--user", "--quiet", "--pipe", "--wait", "--collect",
      ...names.flatMap((name) => ["-E", name]), ...(o.cwd ? [`--working-directory=${o.cwd}`] : []),
      ...sandboxProperties(bridge, o.maxSec).flatMap((property) => ["-p", property]), `--unit=fm-desk-${crypto.randomUUID()}`, "--", ...argv],
    env: { ...env, XDG_RUNTIME_DIR: bridge.XDG_RUNTIME_DIR, DBUS_SESSION_BUS_ADDRESS: bridge.DBUS_SESSION_BUS_ADDRESS ?? env.DBUS_SESSION_BUS_ADDRESS }, // systemd-run needs them to reach the manager
  };
}

// Killing the systemd-run client does not stop a service that no longer reads its stdin (an omp -p that has its prompt), so a kill
// of the child also signals its unit, with the same signal. `argv` is what `sandboxed` returned; an unsandboxed argv is left alone.
export function killsUnit<T extends Bun.Subprocess>(proc: T, argv: string[]): T {
  const unit = argv.slice(0, argv.indexOf("--")).find((arg) => arg.startsWith("--unit="))?.slice("--unit=".length);
  if (!unit) return proc;
  const killClient = proc.kill.bind(proc);
  (proc as { kill: unknown }).kill = (signal?: NodeJS.Signals | number) => {
    Bun.spawn(["systemctl", "--user", "kill", `--signal=${signal ?? "SIGTERM"}`, unit], { stdout: "ignore", stderr: "ignore" });
    killClient(signal);
  };
  return proc;
}
