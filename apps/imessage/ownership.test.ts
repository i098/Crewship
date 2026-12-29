import { expect, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { ensureStateDir, setActive, stateDir } from "./ownership.ts";
import { loadState } from "./selfheal.ts";

function withTemp(run: (dir: string) => void) {
  const dir = mkdtempSync(join(tmpdir(), "imessage-state-"));
  try {
    run(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test("stateDir accepts absent and owned directories and normalizes trailing slashes", () => {
  withTemp((dir) => {
    const absent = join(dir, "absent");
    expect(stateDir({ STATE_DIRECTORY: `${absent}///` })).toBe(absent);
    expect(existsSync(absent)).toBe(false);
    expect(stateDir({ HOME: `${dir}/` })).toBe(`${dir}/.local/state/fm-imessage`);
    const created = ensureStateDir({ STATE_DIRECTORY: absent });
    expect(created).toBe(absent);
    expect(stateDir({ STATE_DIRECTORY: absent })).toBe(absent);
  });
});

test("stateDir rejects invalid paths without creating them", () => {
  withTemp((dir) => {
    const badStates = [
      "",
      "   ",
      "relative/state",
      "/",
      ` ${dir}/x`,
      `${dir}/x `,
      `${dir}/a/../b`,
      `${dir}/a/./b`,
      `${dir}/bad\nname`,
      `${dir}/bad\rname`,
      `${dir}/bad\0name`,
    ];
    for (const bad of badStates) {
      expect(() => stateDir({ STATE_DIRECTORY: bad })).toThrow(/STATE_DIRECTORY/);
    }
    for (const badHome of ["", "relative", "/", `${dir}/..`]) {
      expect(() => stateDir({ HOME: badHome })).toThrow(/HOME/);
    }
  });
});

test("stateDir, ensureStateDir, setActive, and loadState fail closed on symlink, file, and wrong uid", () => {
  withTemp((dir) => {
    const target = join(dir, "target");
    mkdirSync(target);
    const link = join(dir, "link");
    symlinkSync(target, link);
    const broken = join(dir, "broken");
    symlinkSync(join(dir, "missing"), broken);
    const file = join(dir, "file");
    writeFileSync(file, "x");
    const owned = join(dir, "owned");
    mkdirSync(owned);
    const wrongUid = (process.getuid?.() ?? 0) + 1;

    for (const bad of [link, broken, file]) {
      expect(() => stateDir({ STATE_DIRECTORY: bad })).toThrow();
      expect(() => ensureStateDir({ STATE_DIRECTORY: bad })).toThrow();
      expect(() => setActive(bad, "blue")).toThrow();
      expect(() => loadState({ STATE_DIRECTORY: bad })).toThrow();
    }
    expect(() => stateDir({ STATE_DIRECTORY: owned }, wrongUid)).toThrow(/owned by uid/);
    expect(() => ensureStateDir({ STATE_DIRECTORY: owned }, wrongUid)).toThrow(/owned by uid/);
  });
});
