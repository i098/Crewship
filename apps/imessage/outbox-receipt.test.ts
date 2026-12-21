import { afterAll, expect, test } from "bun:test";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { logReceipt, Queue, type ReceiptOutcome } from "./outbox.ts";

const root = mkdtempSync(`${tmpdir()}/outbox-receipt-`);
afterAll(() => rmSync(root, { recursive: true, force: true }));

const until = async (check: () => boolean) => {
  const end = Date.now() + 5000;
  while (!check()) {
    if (Date.now() > end) throw new Error("timed out waiting for the queue");
    await Bun.sleep(10);
  }
};

test("the queue reports one delivered and one failed-dead item", async () => {
  const dir = `${root}/queue`;
  const seen: [string, ReceiptOutcome][] = [];
  const queue = new Queue<{ text: string; dead?: boolean }>(dir, "outbox item", async (item) => {
    if (item.dead) throw Object.assign(new Error("gone"), { status: 404 });
  }, 5, undefined, undefined, undefined, (_seq, item, outcome) => seen.push([item.text, outcome]));
  queue.add({ text: "delivered" });
  queue.add({ text: "dead", dead: true });
  await until(() => seen.length === 2);
  expect(seen).toEqual([["delivered", "delivered"], ["dead", "failed-dead"]]);
});

test("the receipt log holds one JSON line per receipt", () => {
  const path = `${root}/outbox-receipts.jsonl`;
  logReceipt(path, { id: "item-1", image: "shot.png", hash: "abc", destination: "iMessage;-;+10000000000", outcome: "delivered", at: 123 });
  logReceipt(path, { id: "item-2", hash: "def", destination: "iMessage;-;+10000000000", outcome: "failed-dead", at: 456 });
  const rows = readFileSync(path, "utf8").trim().split("\n").map((line) => JSON.parse(line));
  expect(rows).toEqual([
    { id: "item-1", image: "shot.png", hash: "abc", destination: "iMessage;-;+10000000000", outcome: "delivered", at: 123 },
    { id: "item-2", hash: "def", destination: "iMessage;-;+10000000000", outcome: "failed-dead", at: 456 },
  ]);
});
