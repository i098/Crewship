import { expect, test } from "bun:test";
import { parseErrandCommand, reminder, runErrand, stepErrands } from "./errands.ts";

const STORE = { name: "store", lat: 1, lon: 2, radiusM: 100 };
const NEAR = { latitude: 1.0003, longitude: 2 }; // about 33 m away
const FAR = { latitude: 1.01, longitude: 2 };

test("commands parse, with an optional radius", () => {
  expect(parseErrandCommand("errand add buy milk at store")).toEqual({ kind: "add", text: "buy milk", place: "store" });
  expect(parseErrandCommand("Errand add buy milk at the store within 250 m.")).toEqual({ kind: "add", text: "buy milk", place: "the store", radiusM: 250 });
  expect(parseErrandCommand("errand done 3")).toEqual({ kind: "done", id: 3 });
  expect(parseErrandCommand("errands")).toEqual({ kind: "list" });
  expect(parseErrandCommand("errand add buy milk")).toBeNull();
});

test("an errand needs a tagged place", () => {
  expect(runErrand([], [STORE], { kind: "add", text: "x", place: "mall" }).errands).toEqual([]);
  expect(runErrand([], [STORE], { kind: "add", text: "x", place: "STORE" }).errands[0]?.place).toBe("store");
});

test("an add preserves 'at' in the task and uses the longest tagged suffix", () => {
  const cmd = parseErrandCommand("errand add pick up order at 5 at store within 120 m.")!;
  const long = { ...STORE, name: "5 at store" };
  expect(runErrand([], [STORE], cmd).errands[0]).toMatchObject({ text: "pick up order at 5", place: "store", radiusM: 120 });
  expect(runErrand([], [STORE, long], cmd).errands[0]).toMatchObject({ text: "pick up order", place: "5 at store" });
});

test("the add fix detects an arrival before the first poll, even after re-tagging", () => {
  const cmd = { kind: "add", text: "buy milk", place: "store" } as const;
  const outside = runErrand([], [STORE], cmd, FAR).errands;
  const retagged = { ...STORE, name: "STORE" };
  expect(stepErrands(outside, [retagged], NEAR).send.map((e) => e.id)).toEqual([1]);
  const inside = runErrand([], [STORE], cmd, NEAR).errands;
  expect(stepErrands(inside, [STORE], NEAR).send).toEqual([]);
});

test("entering the radius sends once per visit; closed errands send nothing", () => {
  let e = runErrand([], [STORE], { kind: "add", text: "buy milk", place: "store" }).errands;
  e = runErrand(e, [STORE], { kind: "add", text: "mail parcel", place: "store" }).errands;
  let step = stepErrands(e, [STORE], NEAR); // first fix inside: recorded only
  expect(step.send).toEqual([]);
  step = stepErrands(step.errands, [STORE], FAR);
  step = stepErrands(step.errands, [STORE], NEAR);
  expect(step.send.map((x) => x.id)).toEqual([1, 2]);
  expect(step.send.map(reminder)).toEqual([
    "You are near store. Errand 1: buy milk",
    "You are near store. Errand 2: mail parcel",
  ]);
  expect(stepErrands(step.errands, [STORE], NEAR).send).toEqual([]); // same visit
  const closed = runErrand(stepErrands(step.errands, [STORE], FAR).errands, [STORE], { kind: "done", id: 1 }).errands;
  expect(stepErrands(closed, [STORE], NEAR).send.map((x) => x.id)).toEqual([2]);
});

test("a per-errand radius overrides the place radius", () => {
  const e = runErrand([], [STORE], { kind: "add", text: "x", place: "store", radiusM: 10 }).errands;
  const out = stepErrands(stepErrands(e, [STORE], FAR).errands, [STORE], NEAR);
  expect(out.send).toEqual([]);
});
