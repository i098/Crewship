import { expect, test } from "bun:test";
import { HYSTERESIS_MS, ZoneFollower, tzLookup, zoned } from "./zone.ts";

const HOME = "America/Los_Angeles";
const MIN = 60_000;
// The fix carries its zone in the test; the lookup reads it back.
const seq = (...zones: (string | undefined)[]) => {
  const list = [...zones];
  let last: string | undefined;
  return new ZoneFollower(HOME, async () => { last = list.shift(); return last ? { latitude: 1, longitude: 1 } : undefined; }, () => last!);
};

test("an unknown location, or a failed read, shows the home zone", async () => {
  const f = seq(undefined);
  expect(await f.refresh(0)).toBe(HOME);
  const broken = new ZoneFollower(HOME, async () => { throw new Error("fm-location failed"); });
  expect(await broken.refresh(0)).toBe(HOME);
});

test("a new zone shows only after a second read of it, 10 minutes after the first", async () => {
  const f = seq("Europe/Paris", "Europe/Paris", "Europe/Paris");
  expect(await f.refresh(0)).toBe(HOME);
  expect(await f.refresh(HYSTERESIS_MS - MIN)).toBe(HOME); // too soon
  expect(await f.refresh(HYSTERESIS_MS)).toBe("Europe/Paris");
});

test("a weak fix that flips between zones never changes the shown zone", async () => {
  const f = seq("Europe/Paris", HOME, "Europe/Paris", "Asia/Tokyo", "Europe/Paris");
  for (let i = 0; i < 5; i++) expect(await f.refresh(i * 20 * MIN)).toBe(HOME);
});

test("the way back to the home zone also needs two reads", async () => {
  const f = seq("Europe/Paris", "Europe/Paris", undefined, undefined);
  await f.refresh(0); await f.refresh(HYSTERESIS_MS);
  expect(await f.refresh(20 * MIN)).toBe("Europe/Paris");
  expect(await f.refresh(30 * MIN)).toBe(HOME);
});

// tz-lookup lives beside the deployed bridge, not in the repo.
const installed = await import("tz-lookup").then(() => true, () => false);
test.skipIf(!installed)("known coordinates give their zone", async () => {
  expect(await tzLookup(48.8566, 2.3522)).toBe("Europe/Paris");
  expect(await tzLookup(37.7749, -122.4194)).toBe("America/Los_Angeles");
});

test("a zone change moves only the display: the same instant reads as two clock times", () => {
  const at = Date.UTC(2026, 11, 5, 18, 0);
  expect(zoned(at, HOME)).toBe("10:00 AM PST");
  expect(zoned(at, "Europe/Paris")).toBe("7:00 PM GMT+1");
});
