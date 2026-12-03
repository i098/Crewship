import { expect, test } from "bun:test";
import { clockIn, zoneFor } from "./zone.ts";

test("the nearest city gives the zone; far from every city gives none", () => {
  expect(zoneFor({ latitude: 35.7, longitude: 139.7 })).toBe("Asia/Tokyo");
  expect(zoneFor({ latitude: 40.8, longitude: -74.0 })).toBe("America/New_York");
  expect(zoneFor({ latitude: 0, longitude: -30 })).toBeUndefined(); // mid-ocean
});

test("the clock names the zone beside the time", () => {
  const t = Date.UTC(2026, 0, 15, 17, 5);
  expect(clockIn(t, "America/Los_Angeles")).toBe("9:05 AM PST");
  expect(clockIn(t, "Asia/Tokyo")).toBe("2:05 AM GMT+9");
});
