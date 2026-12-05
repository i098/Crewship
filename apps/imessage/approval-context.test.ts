import { expect, test } from "bun:test";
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
