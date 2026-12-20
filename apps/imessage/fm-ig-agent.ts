// Small local mailbox for the independent Instagram thread agent.
import { appendFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { dirname } from "node:path";

type Command = "ask" | "say" | "status" | "mute" | "note";
const e = process.env;
const dir = e.INSTAGRAM_AGENT_STATE || `${e.HOME ?? ""}/.local/state/instagram-agent`;
const inbox = `${dir}/inbox.jsonl`;
const outbox = `${dir}/outbox.jsonl`;
mkdirSync(dirname(inbox), { recursive: true, mode: 0o700 });
const command = process.argv[2] as Command | undefined;
const text = process.argv.slice(3).join(" ").trim();
if (!command || !["ask", "say", "status", "mute", "note"].includes(command)) {
  console.error("usage: fm-ig-agent ask|say|status|mute|note [text]");
  process.exit(2);
}
if (command === "status") {
  const log = existsSync(`${dir}/agent.log`) ? readFileSync(`${dir}/agent.log`, "utf8").trim().split("\n").slice(-5) : [];
  process.stdout.write(log.join("\n") + (log.length ? "\n" : "agent has no status yet\n"));
} else {
  if (!text) {
    console.error(`${command} needs text`);
    process.exit(2);
  }
  const row = { at: new Date().toISOString(), command, text };
  appendFileSync(inbox, `${JSON.stringify(row)}\n`, { mode: 0o600 });
  process.stdout.write(`queued ${command}\n`);
}
if (existsSync(outbox)) process.stdout.write(readFileSync(outbox, "utf8"));
