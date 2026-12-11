import { afterEach, expect, test } from "bun:test";
import { chmodSync, existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createDelegator } from "./desk-delegate.ts";
import { sendMateTask } from "./relay.ts";

const dirs: string[] = [];
afterEach(() => { for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true }); });

// A stand-in for fm-send.sh with its fire-and-forget contract: one record per delivery id, a repeat lands on it.
// `lose` names the first call's fault: "after" writes the record and exits 1 (receipt lost), "before" exits 1 with no record (killed).
function fixture(lose?: "after" | "before") {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-send-"));
  dirs.push(dir);
  const script = join(dir, "fm-send.sh");
  writeFileSync(script, `#!/bin/sh
dir=${dir}
[ "$2" = --fire-and-forget ] || exit 2
echo x >> "$dir/calls"
first=$([ "$(wc -l < "$dir/calls")" = 1 ] && echo 1)
[ "$first$LOSE" = 1before ] && exit 1
[ -e "$dir/record-$3" ] || printf '%s' "$4" > "$dir/record-$3"
[ "$first$LOSE" = 1after ] && exit 1
exit 0
`);
  chmodSync(script, 0o700);
  const spawn = (text: string, delivery: string) => Bun.spawn([script, "mate1", "--fire-and-forget", delivery, text], { env: { ...process.env, LOSE: lose ?? "" } });
  const records = () => readdirSync(dir).filter((n) => n.startsWith("record-")).map((n) => readFileSync(join(dir, n), "utf8"));
  const calls = () => (existsSync(join(dir, "calls")) ? readFileSync(join(dir, "calls"), "utf8").trim().split("\n").length : 0);
  return { spawn, records, calls, dir };
}

test("a confirmed send delivers once and is not repeated", async () => {
  const f = fixture();
  expect(await sendMateTask(f.spawn, "task-1", "check the repo")).toBe(true);
  expect(f.calls()).toBe(1);
  expect(f.records()).toEqual(["check the repo"]);
});

for (const fault of ["after", "before"] as const) {
  test(`a receipt lost ${fault === "after" ? "after the record was written" : "before any record was written"} is recovered with one record`, async () => {
    const f = fixture(fault);
    expect(await sendMateTask(f.spawn, "task-1", "check the repo")).toBe(true);
    expect(f.calls()).toBe(2);
    expect(f.records()).toEqual(["check the repo"]);
  });
}

test("the desk reports no failed receipt when the first receipt is lost and the retry lands", async () => {
  const f = fixture("after");
  const receipt = Promise.withResolvers<boolean>();
  const reports: string[][] = [];
  const mate = { id: "mate1", home: "/fleet/mate1", scope: "repo checks" };
  const delegate = createDelegator<string>({
    answerDir: join(f.dir, "tasks"), waitMs: 50, pollMs: 10, stopping: () => false, muted: () => false, safe: (t) => t, listed: () => true,
    held: () => false, helper: async () => undefined, log: () => {},
    send: async (_target, id, text) => sendMateTask(f.spawn, id, text),
    report: (parts) => void reports.push(parts),
  });
  delegate(mate, "check the repo", "chat-1", ["m1"], receipt.resolve);
  expect(await receipt.promise).toBe(true);
  expect(f.records()).toHaveLength(1);
  expect(reports.flat().join(" ")).not.toContain("verify");
});
