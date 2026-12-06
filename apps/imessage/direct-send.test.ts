import { expect, test } from "bun:test";
import { BODY_MAX, directSend, type SendFailure } from "./direct-send.ts";

const TOKEN = "s3cret-token-for-tests";
const HOUR = 3_600_000;

function setup(token: string | undefined, fail?: SendFailure) {
  const sent: { text: string; image?: string }[] = [];
  const logs: string[] = [];
  const clock = { at: Date.UTC(2026, 11, 6, 12) };
  const handle = directSend({ token, now: () => clock.at, log: (l) => logs.push(l),
    send: async (text, image) => { if (fail) return fail; sent.push({ text, image }); } });
  const call = (body: unknown, auth: string | null = `Bearer ${TOKEN}`) => handle(new Request("http://127.0.0.1:8765/send-direct", {
    method: "POST", headers: auth === null ? {} : { authorization: auth }, body: typeof body === "string" ? body : JSON.stringify(body) }));
  return { sent, logs, clock, call };
}

test("a wrong, missing or malformed token answers 404 and sends nothing", async () => {
  const { sent, logs, call } = setup(TOKEN);
  for (const auth of [null, "", `Bearer ${TOKEN}x`, "Bearer wrong", TOKEN, `bearer ${TOKEN}`, `Basic ${TOKEN}`, `Bearer  ${TOKEN}`]) {
    expect((await call({ text: "Main session is down." }, auth)).status).toBe(404);
  }
  expect(sent).toEqual([]);
  expect(logs).toHaveLength(8);
  expect(logs.join("\n")).not.toContain(TOKEN);
});

test("an unset or empty variable answers 404 even with a header", async () => {
  for (const token of [undefined, ""]) {
    const { sent, logs, call } = setup(token);
    expect((await call({ text: "Main session is down." }, "Bearer ")).status).toBe(404);
    expect((await call({ text: "Main session is down." })).status).toBe(404);
    expect(sent).toEqual([]);
    expect(logs).toEqual([]);
  }
});

test("a valid request sends one cleaned text and logs one line without the text", async () => {
  const { sent, logs, call } = setup(TOKEN);
  const res = await call({ text: "The main session is dead: see /home/me/state/x.log for details.", image: "/tmp/a.png" });
  expect(res.status).toBe(200);
  expect(sent).toEqual([{ text: "The main session is dead: see for details.", image: "/tmp/a.png" }]);
  expect(logs).toHaveLength(1);
  expect(logs[0]).toContain("len=42");
  expect(logs[0]).toContain("result=200");
  expect(logs[0]).not.toContain("dead");
});

test("a malformed, oversized, status-line or empty body answers 400 and sends nothing", async () => {
  const { sent, call } = setup(TOKEN);
  const bad = ["not json", "[]", "null", { text: 5 }, { text: "hi", image: 5 }, {}, { text: "  " },
    { text: "x".repeat(BODY_MAX) }, { text: "cf-some-task: working on it\n\nkey=abc done" }];
  for (const body of bad) expect((await call(body)).status).toBe(400);
  expect(sent).toEqual([]);
});

test("the sixth send in an hour answers 429, and the window slides", async () => {
  const { sent, clock, call } = setup(TOKEN);
  for (let i = 0; i < 5; i++) {
    expect((await call({ text: `Alarm ${i}.` })).status).toBe(200);
    clock.at += 60_000;
  }
  expect((await call({ text: "Alarm 5." })).status).toBe(429);
  expect(sent).toHaveLength(5);
  clock.at += HOUR - 5 * 60_000;
  expect((await call({ text: "Alarm 6." })).status).toBe(200);
  expect(sent).toHaveLength(6);
});

test("a send that fails does not use up the hourly limit", async () => {
  const { call } = setup(TOKEN, { status: 503, error: "muted" });
  for (let i = 0; i < 7; i++) expect((await call({ text: "Alarm." })).status).toBe(503);
});

test("parallel requests cannot pass the limit together", async () => {
  const { sent, call } = setup(TOKEN);
  const codes = (await Promise.all(Array.from({ length: 8 }, (_, i) => call({ text: `Alarm ${i}.` })))).map((r) => r.status);
  expect(codes.filter((c) => c === 200)).toHaveLength(5);
  expect(codes.filter((c) => c === 429)).toHaveLength(3);
  expect(sent).toHaveLength(5);
});
