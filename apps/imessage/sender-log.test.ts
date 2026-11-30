import { afterAll, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { sendOnce } from "./outbox.ts";
import { alreadySent, logSend, openThreadSenders } from "./sender-log.ts";

const dir = mkdtempSync(`${tmpdir()}/sender-log-`);
afterAll(() => rmSync(dir, { recursive: true, force: true }));
const noon = new Date(2026, 10, 5, 12).getTime();
const day = 86_400_000;
const claim = (o: { key?: string; sender?: string; text: string }, now: number) => {
  if (alreadySent(dir, o, now)) return false;
  logSend(dir, o, now);
  return true;
};

test("the same key and content twice in one day sends once, even as a (repost)", () => {
  expect(claim({ key: "nums", sender: "mate1", text: "Up 4 percent, 120 visits." }, noon)).toBe(true);
  expect(claim({ key: "nums", sender: "main", text: "Up 4 percent, 120 visits." }, noon + 1000)).toBe(false);
  expect(claim({ key: "nums", sender: "mate1", text: "(repost) Up 4  percent, 120 visits." }, noon + 2000)).toBe(false);
});

test("different content on the same key, another key, or the next day goes out", () => {
  expect(claim({ key: "nums", text: "Up 5 percent, 130 visits." }, noon + 3000)).toBe(true);
  expect(claim({ key: "other", text: "Up 4 percent, 120 visits." }, noon + 3000)).toBe(true);
  expect(claim({ key: "nums", text: "Up 4 percent, 120 visits." }, noon + day)).toBe(true);
});

test("an unkeyed text always goes out and is logged", () => {
  expect(claim({ text: "ok" }, noon)).toBe(true);
  expect(claim({ text: "ok" }, noon)).toBe(true);
});

test("a keyless repeat inside 30 minutes is skipped and the reply names the minutes", async () => {
  logSend(dir, { sender: "main", text: "quiet" }, Date.now() - 10 * 60_000);
  const res = sendOnce(dir, { sender: "main", text: "quiet" }, () => new Response("queued"));
  expect(res.status).toBe(200);
  expect(await res.text()).toBe("skipped: the same text went to the owner 10 minutes ago; nothing queued\n");
});

test("a keyless text after 31 minutes goes out", () => {
  logSend(dir, { sender: "main", text: "later" }, Date.now() - 31 * 60_000);
  let sends = 0;
  sendOnce(dir, { sender: "main", text: "later" }, () => (sends++, new Response("queued")));
  expect(sends).toBe(1);
});

test("a keyed text keeps the same-day rule, not the 30-minute one", async () => {
  logSend(dir, { key: "k", sender: "main", text: "keyed" }, Date.now() - 20 * 60_000);
  let sends = 0;
  const res = sendOnce(dir, { key: "k", sender: "main", text: "keyed" }, () => (sends++, new Response("queued")));
  expect(sends).toBe(0);
  expect(await res.text()).toBe("skipped: key k already sent this content to the owner today; nothing queued\n");
});

test("a desk answer is never skipped as a keyless repeat", () => {
  logSend(dir, { sender: "desk", text: "answer" }, Date.now() - 5 * 60_000);
  let sends = 0;
  sendOnce(dir, { sender: "desk", text: "answer" }, () => (sends++, new Response("queued")));
  expect(sends).toBe(1);
});

test("a failed send is not logged, so the retry goes out", () => {
  const o = { key: "retry", text: "Deploy is green." };
  expect(sendOnce(dir, o, () => new Response("muted", { status: 503 })).status).toBe(503);
  expect(sendOnce(dir, o, () => new Response("queued")).status).toBe(200);
  expect(sendOnce(dir, o, () => new Response("queued"))).toHaveProperty("ok", true);
  let sends = 0;
  sendOnce(dir, o, () => (sends++, new Response("queued")));
  expect(sends).toBe(0);
});

test("a photo caption is deduped under its key; a bare photo always sends", () => {
  const caption = { key: "pic", text: "Chart: 120 visits." };
  expect(sendOnce(dir, caption, () => new Response("queued")).status).toBe(200);
  let sends = 0;
  const res = sendOnce(dir, caption, () => (sends++, new Response("queued")));
  expect(sends).toBe(0);
  expect(res.status).toBe(200);
  const dups: boolean[] = [];
  sendOnce(dir, { ...caption, alone: true }, (dup) => (dups.push(dup), new Response("queued")));
  expect(dups).toEqual([true]);
  expect(sendOnce(dir, { key: "pic", text: "" }, () => (sends++, new Response("queued"))).status).toBe(200);
  expect(sends).toBe(1);
});

test("thread senders discard undated legacy IDs and remove the legacy file", () => {
  const legacy = `${dir}/senders.json`;
  writeFileSync(legacy, JSON.stringify([{ id: "sent", sender: "render" }]));
  expect(openThreadSenders(dir).find("sent")).toBeUndefined();
  expect(existsSync(legacy)).toBe(false);
  writeFileSync(legacy, JSON.stringify([{ id: "old-slot", sender: "stars" }]));
  expect(openThreadSenders(dir).find("old-slot")).toBeUndefined();
  expect(existsSync(legacy)).toBe(false);
});

test("thread senders expire after 30 days and a write removes them from disk", () => {
  const state = mkdtempSync(`${dir}/age-`);
  const senders = openThreadSenders(state);
  senders.remember("old", "render", noon);
  senders.remember("recent", "render", noon + day);
  expect(senders.find("old", noon + 30 * day)).toBe("render");
  const later = noon + 30 * day + 1;
  expect(senders.find("old", later)).toBeUndefined();
  senders.remember("new", "render", later);
  const reopened = openThreadSenders(state);
  expect(reopened.find("old", noon)).toBeUndefined();
  expect(reopened.find("recent", later)).toBe("render");
});

test("thread senders retain the latest 5000 records, even in one millisecond", () => {
  const state = mkdtempSync(`${dir}/cap-`);
  const senders = openThreadSenders(state);
  const db = new Database(`${state}/thread-senders.sqlite`);
  db.query(`WITH RECURSIVE seq(i) AS (VALUES(0) UNION ALL SELECT i + 1 FROM seq WHERE i < 4999)
    INSERT INTO thread_sender SELECT 'sent-' || i, 'render', ? FROM seq`).run(noon);
  db.close();
  senders.remember("new", "atlas", noon);
  const reopened = openThreadSenders(state);
  expect(reopened.find("sent-0", noon)).toBeUndefined();
  expect(reopened.find("sent-1", noon)).toBe("render");
  expect(reopened.find("new", noon)).toBe("atlas");
});
