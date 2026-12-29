import { expect, test } from "bun:test";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { photonProjectSecret } from "./photon-secret.ts";

const SECRET = "fixture-photon-credential";
const DECOY = "env-secret-must-not-be-read";

function withDir(run: (dir: string) => void) {
  const dir = mkdtempSync(join(tmpdir(), "photon-secret-"));
  try {
    run(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test("reads the Photon project secret from the credential directory", () => {
  withDir((dir) => {
    writeFileSync(join(dir, "photon-project-secret"), `${SECRET}\n`);
    expect(photonProjectSecret({ CREDENTIALS_DIRECTORY: dir, PHOTON_PROJECT_SECRET: DECOY })).toBe(SECRET);
  });
});

test("a missing credential file stops start without printing a secret", () => {
  withDir((dir) => {
    let message = "";
    try {
      photonProjectSecret({ CREDENTIALS_DIRECTORY: dir, PHOTON_PROJECT_SECRET: DECOY });
    } catch (error) {
      message = (error as Error).message;
    }
    expect(message).toContain("PHOTON_PROJECT_SECRET is missing");
    expect(message).toContain("does not exist");
    expect(message).not.toContain(DECOY);
  });
});

test("an empty credential file stops start without printing a secret", () => {
  withDir((dir) => {
    writeFileSync(join(dir, "photon-project-secret"), "\n");
    let message = "";
    try {
      photonProjectSecret({ CREDENTIALS_DIRECTORY: dir });
    } catch (error) {
      message = (error as Error).message;
    }
    expect(message).toContain("PHOTON_PROJECT_SECRET is empty");
    expect(message).toContain("is empty");
  });
});

test("a missing credential directory stops start", () => {
  let message = "";
  try {
    photonProjectSecret({ PHOTON_PROJECT_SECRET: DECOY });
  } catch (error) {
    message = (error as Error).message;
  }
  expect(message).toContain("PHOTON_PROJECT_SECRET is missing");
  expect(message).toContain("CREDENTIALS_DIRECTORY is not set");
  expect(message).not.toContain(DECOY);
});

test("reads the credential name from FM_IMESSAGE_PHOTON_CRED_NAME and rejects invalid names", () => {
  withDir((dir) => {
    writeFileSync(join(dir, "custom-photon.cred"), `${SECRET}\n`);
    expect(photonProjectSecret({ CREDENTIALS_DIRECTORY: dir, FM_IMESSAGE_PHOTON_CRED_NAME: "custom-photon.cred" })).toBe(SECRET);
    for (const bad of ["", "../secret", "a/b", ".hidden"]) {
      expect(() => photonProjectSecret({ CREDENTIALS_DIRECTORY: dir, FM_IMESSAGE_PHOTON_CRED_NAME: bad })).toThrow(/invalid FM_IMESSAGE_PHOTON_CRED_NAME/);
    }
  });
});
