// A HEIC photo is a grid of 512x512 tiles. ffmpeg reads only the first tile, so a reader that opens the HEIC sees a
// thumbnail. The bridge decodes the whole image to a JPEG once, here, and the note names the JPEG. Free of spectrum-ts.

export const isHeic = (name: string) => /\.hei[cf]$/i.test(name);

// pillow-heif is not in the system python; uv gives it to this one call without installing it on the host.
const SCRIPT = "import sys, pillow_heif; pillow_heif.open_heif(sys.argv[1]).to_pillow().convert('RGB').save(sys.argv[2], quality=92)";

// The path of the full-size JPEG made from the HEIC at `path`. `run` throws when the command fails or runs out of time.
export async function decodeHeic(path: string, run: (cmd: string[]) => Promise<void>): Promise<string> {
  const jpeg = `${path}.jpg`;
  await run(["uv", "run", "--no-project", "--quiet", "--with", "pillow-heif", "python3", "-c", SCRIPT, path, jpeg]);
  return jpeg;
}
