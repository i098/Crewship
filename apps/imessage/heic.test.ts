import { expect, test } from "bun:test";
import { describe } from "./desk.ts";
import { decodeHeic } from "./heic.ts";

// An attachment saved at /a/<id>-<name>; `runs` records each decode process the note starts.
async function note(name: string, fail = false) {
  const runs: string[][] = [];
  const run = async (cmd: string[]) => {
    runs.push(cmd);
    if (fail) throw new Error("pillow_heif missing");
  };
  const text = await describe({ type: "attachment", name } as never, "m1", async (_c, id) => `/a/${id}-${name}`,
    async () => ({ text: "", seconds: 0 }), undefined, (path) => decodeHeic(path, run));
  return { text, runs };
}

test("a HEIC photo starts one decode and the note names the JPEG", async () => {
  const { text, runs } = await note("IMG_1325.heic");
  expect(runs).toHaveLength(1);
  expect(runs[0]!.slice(-2)).toEqual(["/a/m1-IMG_1325.heic", "/a/m1-IMG_1325.heic.jpg"]);
  expect(text).toContain("/a/m1-IMG_1325.heic.jpg");
  expect(text).not.toMatch(/IMG_1325\.heic[^.]/);
});

test("a .heif name is decoded too", async () => {
  expect((await note("photo.HEIF")).runs).toHaveLength(1);
});

test("a failed decode keeps the HEIC path and says the decode failed", async () => {
  const { text, runs } = await note("IMG_1325.heic", true);
  expect(runs).toHaveLength(1);
  expect(text).toContain("/a/m1-IMG_1325.heic;");
  expect(text).toContain("decode to a JPEG failed");
  expect(text).not.toContain(".jpg");
});

test("a JPEG or PNG attachment starts no decode", async () => {
  for (const name of ["a.jpg", "b.PNG"]) {
    const { text, runs } = await note(name);
    expect(runs).toHaveLength(0);
    expect(text).toBe(`(sent an attachment, saved for Firstmate at /a/m1-${name})`);
  }
});
