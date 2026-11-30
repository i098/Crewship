import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, expect, test } from "bun:test";
import { commuteBrief, destinationPlaces, detectTrip, loadCommute, renderBrief, saveCommute } from "./commute.ts";

const dir = mkdtempSync(join(tmpdir(), "commute-"));
afterAll(() => rmSync(dir, { recursive: true, force: true }));

const HOME = { name: "home", lat: 1.5, lon: 2.5, radiusM: 100 };
const OFFICE = { name: "office", lat: 1.8, lon: 2.8, radiusM: 100 };
const OTHER = { name: "gym", lat: 5, lon: 5, radiusM: 100 };

test("destinationPlaces keeps only places named home or office", () => {
  expect(destinationPlaces([HOME, OFFICE, OTHER])).toEqual([HOME, OFFICE]);
  expect(destinationPlaces([OTHER])).toEqual([]);
  expect(destinationPlaces([{ ...HOME, name: "Home" }, { ...OFFICE, name: "OFFICE" }])).toEqual([
    { ...HOME, name: "Home" },
    { ...OFFICE, name: "OFFICE" },
  ]);
});

test("detectTrip needs a meaningfully closer fix outside the place", () => {
  const far = { latitude: 41, longitude: -74 };
  const closer = { latitude: 40.9, longitude: -73.9 };
  expect(detectTrip(far, closer, [HOME])).toEqual(HOME);
  // A few meters closer is jitter, not a trip.
  expect(detectTrip({ latitude: 41, longitude: -74 }, { latitude: 40.9999, longitude: -73.9999 }, [HOME])).toBeUndefined();
  // The margin grows with the fixes' reported error.
  expect(detectTrip({ latitude: 41, longitude: -74, accuracy: 200 }, { latitude: 40.9999, longitude: -73.9999, accuracy: 200 }, [HOME])).toBeUndefined();
  // Moving away is not a trip.
  expect(detectTrip(closer, far, [HOME])).toBeUndefined();
  // Already inside the place is not a new trip.
  expect(detectTrip({ latitude: 40.9, longitude: -73.9 }, { latitude: 1.5001, longitude: 2.5001 }, [HOME])).toBeUndefined();
});

test("detectTrip picks the destination gained on most", () => {
  const prev = { latitude: 0, longitude: 0 };
  const now = { latitude: 1, longitude: 0 }; // 111 km east
  const home = { name: "home", lat: 2, lon: 0, radiusM: 100 }; // 111 km closer
  const office = { name: "office", lat: 5, lon: 5, radiusM: 100 }; // ~74 km closer
  expect(detectTrip(prev, now, [home, office])).toEqual(home);
});

test("the commute state persists and a corrupt file reads empty", () => {
  expect(loadCommute(dir)).toEqual({});
  const state = { fix: { latitude: 1, longitude: 2, at: 3, accuracy: 5 }, trip: { place: "home", sentAt: 0 }, lastBriefAt: 5 };
  saveCommute(dir, state);
  expect(loadCommute(dir)).toEqual(state);
  writeFileSync(join(dir, "commute.json"), "not json");
  expect(loadCommute(dir)).toEqual({});
});

function homeWith(contents: Record<string, string>): string {
  const home = mkdtempSync(join(dir, "home-"));
  mkdirSync(join(home, "state"));
  for (const [name, body] of Object.entries(contents)) writeFileSync(join(home, "state", name), body);
  return home;
}

test("commuteBrief lists open decisions and finished work since the last card", () => {
  const home = homeWith({
    "alpha.status": "done [at=101]: PR https://github.com/i098/Crewship/pull/1507\n",
    "beta.status": "needs-decision [at=200]: which option for the fallback file=/home/secret/path.txt\n",
    "gamma.status": "done [at=50]: older work, before the last card\n",
    "delta.status": "needs-decision [at=150]: first ask\nresolved [at=151]: answered\n",
  });
  const b = commuteBrief(home, 100);
  expect(b.finished).toEqual(["alpha: PR https://github.com/i098/Crewship/pull/1507"]);
  // gamma is before `since`; delta resolved, so it is not open.
  expect(b.decisions).toEqual(["beta: needs-decision: which option for the fallback file="]);
  expect(b.decisions[0]).not.toContain("/home/secret");
});

test("a keyed decision stays open until its own resolved line", () => {
  const home = homeWith({
    "one.status": "needs-decision [at=1] [key=alpha]: pick a\nneeds-decision [at=2] [key=beta]: pick b\nresolved [key=alpha] [at=3]: answered\n",
  });
  const b = commuteBrief(home, 0);
  expect(b.decisions).toEqual(["one: needs-decision: pick b"]);
});

test("finished work sorts newest first and caps the card", () => {
  const home = homeWith({
    "a.status": "done [at=1]: first\n",
    "b.status": "done [at=2]: second\n",
    "c.status": "done [at=3]: third\n",
  });
  const b = commuteBrief(home, 0);
  expect(b.finished).toEqual([
    "c: third",
    "b: second",
    "a: first",
  ]);
});

test("commuteBrief tolerates a missing home and a corrupt status file", () => {
  expect(commuteBrief(join(dir, "nope"), 0)).toEqual({ decisions: [], finished: [] });
  const home = homeWith({ "bad.status": "\u0000not utf8" });
  expect(commuteBrief(home, 0)).toEqual({ decisions: [], finished: [] });
});

test("renderBrief shapes one card with both sections", () => {
  const out = renderBrief({ decisions: ["beta: needs-decision: which option"], finished: ["alpha: PR https://github.com/i098/Crewship/pull/1507"] });
  expect(out).toContain("Commute brief");
  expect(out).toContain("Open decisions:");
  expect(out).toContain("- beta: needs-decision: which option");
  expect(out).toContain("Finished work since the last brief:");
  expect(out).toContain("- alpha: PR https://github.com/i098/Crewship/pull/1507");
  const empty = renderBrief({ decisions: [], finished: [] });
  expect(empty).toContain("- none");
});
