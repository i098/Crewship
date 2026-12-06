import { describe, expect, test } from "bun:test";
import { approvalContext, supervisorOnly } from "./desk.ts";
import { deskMayAct } from "./relay.ts";

const request = (text: string) => ({ requestId: "r1", text, firstmate: false, mateEligible: true });

test("a task naming a credential is work for a mate; a bare approval is not", () => {
  const task = "sign in with the stored password and set the spend cap to 200";
  expect(supervisorOnly(task)).toBe(true);
  expect(approvalContext(task)).toBe(false);
  expect(deskMayAct([request(task)])).toBe(true);
  expect(deskMayAct([request("yes go ahead")])).toBe(false);
});

describe("a text that only mentions approve", () => {
  const owner = "??? What the fuck is rachet approve";

  test("the owner question about ratchet approve is not an approval", () => {
    expect(approvalContext(owner)).toBe(false);
    expect(supervisorOnly(owner)).toBe(false);
    expect(deskMayAct([request(owner)])).toBe(true);
  });

  test("a question, a quote or a sentence that names the word is not an approval", () => {
    for (const text of ["what does approve mean?", "approve? what is that", '"approve"', "> approve", "the ratchet needs approval", "he approved it yesterday", "no idea what ratchet approve is"]) {
      expect(approvalContext(text)).toBe(false);
    }
  });

  test("a status ask that quotes the word reaches a mate", () => {
    expect(deskMayAct([request("what's the status of the ratchet approve ask?")])).toBe(true);
  });

  test("a short answer still counts as an approval", () => {
    for (const text of ["approve", "Approved", "approved!", "please approve", "I approve", "approve the ratchet ask", "sounds good, approved", "go", "Go!", "yes", "ok"]) {
      expect(approvalContext(text)).toBe(true);
      expect(deskMayAct([request(text)])).toBe(false);
    }
  });

  test("go inside a sentence is not an approval", () => {
    expect(approvalContext("go check the status of node a")).toBe(false);
  });
});
