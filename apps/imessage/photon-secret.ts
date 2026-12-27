import { readFileSync } from "node:fs";

export function photonProjectSecret(env: Record<string, string | undefined>): string {
  const directory = env.CREDENTIALS_DIRECTORY;
  if (!directory) throw new Error("fm-imessage: PHOTON_PROJECT_SECRET is missing: CREDENTIALS_DIRECTORY is not set");
  const path = `${directory}/photon-project-secret`;
  let secret: string;
  try {
    secret = readFileSync(path, "utf8");
  } catch (e) {
    if ((e as NodeJS.ErrnoException).code === "ENOENT") throw new Error(`fm-imessage: PHOTON_PROJECT_SECRET is missing: credential file ${path} does not exist`);
    throw new Error(`fm-imessage: PHOTON_PROJECT_SECRET is unreadable: credential file ${path} could not be read`);
  }
  secret = secret.trim();
  if (!secret) throw new Error(`fm-imessage: PHOTON_PROJECT_SECRET is empty: credential file ${path} is empty`);
  return secret;
}
