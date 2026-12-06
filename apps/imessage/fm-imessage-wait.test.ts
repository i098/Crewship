import { expect, test } from "bun:test";

// Pick a port that nothing listens on: bind, read the port, close the listener.
const closedPort = async (): Promise<number> => {
  const server = Bun.serve({ port: 0, hostname: "127.0.0.1", fetch: () => new Response() });
  const port = server.port;
  server.stop(true);
  return port;
};

test("fm-imessage prints a waiting line while retrying against a bridge that does not answer", async () => {
  const run = Bun.spawn([`${import.meta.dir}/fm-imessage`, "probe"], {
    env: { PATH: process.env.PATH, FM_IMESSAGE_PORT: String(await closedPort()), FM_IMESSAGE_WAIT_S: "3" },
    stdout: "pipe", stderr: "pipe" });
  // Real wall-clock delay on purpose: the script prints the waiting line only
  // while it retries, so the test must stop it mid-retry; fake timers cannot
  // drive a subprocess.
  await Bun.sleep(2000);
  run.kill();
  const err = await new Response(run.stderr).text();
  expect(err).toContain("the bridge does not answer, waiting (");
});

test("fm-imessage ends with the curl status and the curl error when the wait window ends", async () => {
  const run = Bun.spawn([`${import.meta.dir}/fm-imessage`, "probe"], {
    env: { PATH: process.env.PATH, FM_IMESSAGE_PORT: String(await closedPort()), FM_IMESSAGE_WAIT_S: "1" },
    stdout: "pipe", stderr: "pipe" });
  expect(await run.exited).toBe(7);
  const err = await new Response(run.stderr).text();
  expect(err).toContain("curl: (7)");
});
