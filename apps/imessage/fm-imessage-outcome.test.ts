import { afterAll, expect, test } from "bun:test";

// `fm-imessage --outcome` posts to the bridge's /outcome route (the front desk review); a plain text still posts to /send.
const hits: { path: string; body: string }[] = [];
const server = Bun.serve({ port: 0, hostname: "127.0.0.1", async fetch(req) { hits.push({ path: new URL(req.url).pathname, body: await req.text() }); return new Response("queued\n"); } });
afterAll(() => server.stop(true));

const run = async (...args: string[]) => {
  const p = Bun.spawn([`${import.meta.dir}/fm-imessage`, ...args], { env: { PATH: process.env.PATH, FM_IMESSAGE_PORT: String(server.port), FM_IMESSAGE_WAIT_S: "0" }, stdout: "pipe", stderr: "pipe" });
  return { code: await p.exited, err: await new Response(p.stderr).text() };
};

test("--outcome reaches /outcome with the report and keeps its reply options; a plain text still goes to /send", async () => {
  expect((await run("--outcome", "The panel test passed.")).code).toBe(0);
  expect((await run("--outcome", "--reply-id", "p:1", "Done.")).code).toBe(0);
  expect((await run("A plain text.")).code).toBe(0);
  expect(hits.map((h) => h.path)).toEqual(["/outcome", "/outcome", "/send"]);
  expect(hits[0]!.body).toBe("The panel test passed.");
});

test("--outcome with --image sends nothing", async () => {
  hits.length = 0;
  const r = await run("--outcome", "--image", "/nonexistent.png");
  expect(r.code).toBe(2);
  expect(hits).toEqual([]);
});
