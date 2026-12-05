import { expect, test } from "bun:test";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, expect, test } from "bun:test";
import { describePlaces, digest, insideAny, isUrgent, loadHeld, loadPlaces, metersBetween, parseQuietCommand, saveHeld, savePlaces } from "./quiet-places.ts";

const dir = mkdtempSync(join(tmpdir(), "quiet-places-"));
afterAll(() => rmSync(dir, { recursive: true, force: true }));
const PLACE = { name: "class", lat: 1.5, lon: 2.5, radiusM: 100 };

test("quiet place commands parse from a leading phrase", () => {
  expect(parseQuietCommand("quiet place add class")).toEqual({ kind: "add", name: "class" });
  expect(parseQuietCommand("Quiet Place ADD meeting room.")).toEqual({ kind: "add", name: "meeting room" });
  expect(parseQuietCommand("quiet place add class!")).toEqual({ kind: "add", name: "class" });
  expect(parseQuietCommand("quiet places")).toEqual({ kind: "list" });
  expect(parseQuietCommand("quiet place list")).toEqual({ kind: "list" });
  expect(parseQuietCommand("QUIET PLACES")).toEqual({ kind: "list" });
  expect(parseQuietCommand("quiet place remove class")).toEqual({ kind: "remove", name: "class" });
  expect(parseQuietCommand("quiet place remove class.")).toEqual({ kind: "remove", name: "class" });
});

test("non-commands and nameless commands do not parse", () => {
  expect(parseQuietCommand("quiet place add")).toBeNull();
  expect(parseQuietCommand("quiet place remove")).toBeNull();
  expect(parseQuietCommand("can you add a quiet place for me")).toBeNull();
  expect(parseQuietCommand("the quiet places are nice")).toBeNull();
  expect(parseQuietCommand("")).toBeNull();
});

test("a command name is capped at 40 characters", () => {
  const name = "x".repeat(80);
  expect(parseQuietCommand(`quiet place add ${name}`)).toEqual({ kind: "add", name: name.slice(0, 40) });
});

test("urgent is a leading word, not a substring", () => {
  for (const t of ["urgent", "Urgent: the server is down", "urgent!", "urgent call me", "  urgent"]) expect(isUrgent(t), t).toBeTrue();
  for (const t of ["not urgent", "urgently", "xurgent", "a urgent", "URGENTLY"]) expect(isUrgent(t), t).toBeFalse();
});

test("metersBetween measures degrees and returns zero for the same point", () => {
  expect(metersBetween({ latitude: 1.5, longitude: 2.5 }, { latitude: 1.5, longitude: 2.5 })).toBe(0);
  expect(metersBetween({ latitude: 1.5, longitude: 2.5 }, { latitude: 1.501, longitude: 2.5 })).toBeGreaterThan(100);
  expect(metersBetween({ latitude: 1.5, longitude: 2.5 }, { latitude: 1.5004, longitude: 2.5 })).toBeLessThan(60);
});

test("insideAny matches only within the radius", () => {
  expect(insideAny([PLACE], { latitude: 1.5004, longitude: 2.5 })).toEqual(PLACE);
  expect(insideAny([PLACE], { latitude: 1.501, longitude: 2.5 })).toBeUndefined();
  expect(insideAny([], { latitude: 1.5, longitude: 2.5 })).toBeUndefined();
});

test("places persist and a corrupt or missing file reads as empty", () => {
  expect(loadPlaces(dir)).toEqual([]);
  savePlaces(dir, [PLACE]);
  expect(loadPlaces(dir)).toEqual([PLACE]);
  savePlaces(dir, []);
  expect(loadPlaces(dir)).toEqual([]);
  writeFileSync(join(dir, "quiet-places.json"), "not json");
  expect(loadPlaces(dir)).toEqual([]);
});

test("held texts persist and invalid rows are dropped", () => {
  expect(loadHeld(dir)).toEqual([]);
  const held = [{ id: "p1", at: 1, text: "hi", place: "class" }];
  saveHeld(dir, held);
  expect(loadHeld(dir)).toEqual(held);
  writeFileSync(join(dir, "held.json"), JSON.stringify([{ id: "bad", at: "not a number", text: 3, place: "" }, { id: "p2", at: 2, text: "bye", place: "class" }]));
  expect(loadHeld(dir)).toEqual([{ id: "p2", at: 2, text: "bye", place: "class" }]);
  saveHeld(dir, []);
  expect(loadHeld(dir)).toEqual([]);
});

test("the digest is one short text with time, place and count", () => {
  const held = [
    { id: "p1", at: Date.parse("2026-11-29T09:12:00Z"), text: "can you send the notes", place: "class" },
    { id: "p2", at: Date.parse("2026-11-29T09:20:00Z"), text: "where are we meeting", place: "class" },
  ];
  const out = digest(held, "Europe/Paris");
  expect(out).toContain("10:12 AM GMT+1");
  expect(out).toContain("While you were in class, 2 texts came in:");
  expect(out).toContain("can you send the notes");
  expect(out).toContain("where are we meeting");
  expect(out).toContain("Reply to any of them to act on it.");
  expect(digest([held[0]!], "UTC")).toContain("1 text came in");
  const long = digest([{ ...held[0]!, text: "x".repeat(200) }], "UTC");
  expect(long).toContain(`${"x".repeat(80)}…`);
});

test("list shows places or an invite when empty", () => {
  expect(describePlaces([PLACE])).toBe("class · 100 m");
  expect(describePlaces([])).toContain("quiet place add");
});
