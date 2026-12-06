import { describe, expect, test } from "bun:test";
import { approvalContext, guardedText } from "./desk.ts";
import { deskMayAct, relayNotice } from "./relay.ts";

const request = (text: string) => ({ requestId: "r1", text, firstmate: false, mateEligible: true });

test("a task naming a credential is work for a mate; a bare approval is not", () => {
  const task = "sign in with the stored password and set the spend cap to 200";
  expect(approvalContext(task)).toBe(false);
  expect(deskMayAct([request(task)])).toBe(true);
  expect(deskMayAct([request("yes go ahead")])).toBe(false);
});

describe("guardedText", () => {
  const held = "Protected context requires Firstmate.";
  const mask = (text: string) => text.replaceAll("hunter2", "[REDACTED]");

  test("a text with one credential word and a secret value passes with the value masked", () => {
    const out = guardedText("rotate the api key, the old one is hunter2", mask, held);
    expect(out).toBe("rotate the api key, the old one is [REDACTED]");
    expect(out).not.toContain("hunter2");
  });

  test("the owner notice masks the value and keeps the rest of the text", () => {
    const notice = relayNotice({ id: "web-mate", home: "/srv/x", scope: "s" }, ["the password is hunter2"], mask);
    expect(notice).toBe("Sent to web mate: the password is [REDACTED]");
  });

  test("a text that asks for an approval or a decision with a credential is held whole", () => {
    for (const text of ["deploy it with the api key hunter2", "approve the merge, token hunter2", "should we delete the secret hunter2?"]) {
      expect(guardedText(text, mask, held)).toBe(held);
    }
    expect(relayNotice({ id: "web-mate", home: "/srv/x", scope: "s" }, ["deploy it with the api key hunter2"], mask)).toBe("Sent to web mate: (held back, it may be sensitive)");
  });

  test("a text with no credential word is unchanged", () => {
    expect(guardedText("fix the footer on the pricing page", mask, held)).toBe("fix the footer on the pricing page");
  });
});

describe("a text that only mentions approve", () => {
  const owner = "??? What the fuck is rachet approve";

  test("the owner question about ratchet approve is not an approval", () => {
    expect(approvalContext(owner)).toBe(false);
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
