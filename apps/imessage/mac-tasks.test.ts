import { expect, test } from "bun:test";
import { parseMacCommand, runMac, stepHome, type MacState } from "./mac-tasks.ts";

test("commands parse", () => {
  expect(parseMacCommand("mac task add sign the form")).toEqual({ kind: "add", text: "sign the form" });
  expect(parseMacCommand("Mac task done #2.")).toEqual({ kind: "done", id: 2 });
  expect(parseMacCommand("mac tasks")).toEqual({ kind: "list" });
  expect(parseMacCommand("mac task add")).toBeNull();
  expect(parseMacCommand("my mac tasks are many")).toBeNull();
});

test("replaying an add after it was saved returns the original task", () => {
  const command = { kind: "add", text: "sign the form" } as const;
  const first = runMac([], command, "photon:message");
  const replay = runMac(first.tasks, command, "photon:message");
  expect(replay.reply).toBe(first.reply);
  expect(replay.tasks).toEqual(first.tasks);
});

test("done closes an open task once and ids are not reused", () => {
  let t = runMac([], { kind: "add", text: "a" }).tasks;
  t = runMac(t, { kind: "add", text: "b" }).tasks;
  t = runMac(t, { kind: "done", id: 2 }).tasks;
  expect(runMac(t, { kind: "done", id: 2 }).reply).toContain("No open");
  expect(runMac(t, { kind: "add", text: "c" }).tasks.at(-1)?.id).toBe(3);
});

test("arrival at home sends one list; empty list and first fix send nothing", () => {
  const tasks = [{ id: 1, text: "sign the form", done: false }, { id: 2, text: "old", done: true }];
  let s: MacState = { tasks };
  expect(stepHome(s, true).send).toBeUndefined(); // first fix at home: only recorded
  s = stepHome(s, false).state;
  const arrive = stepHome(s, true);
  expect(arrive.send).toContain("1. sign the form");
  expect(arrive.send).not.toContain("old");
  expect(stepHome(arrive.state, true).send).toBeUndefined(); // still home: no second message
  expect(stepHome({ tasks: [{ id: 1, text: "x", done: true }], atHome: false }, true).send).toBeUndefined();
});
