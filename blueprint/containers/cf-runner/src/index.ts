import { Container, getContainer } from "@cloudflare/containers";

// One container per job. The entrypoint runs the JIT runner once, so the container stops
// when the job ends; sleepAfter only bounds a container whose runner never got a job.
export class Runner extends Container {
  sleepAfter = "3h";
  async launch(jit: string) {
    await this.start({ envVars: { JITCONFIG: jit } });
  }
}

interface Env {
  RUNNER: DurableObjectNamespace<Runner>;
  DISPATCH_TOKEN: string;
}

type SubtleWithTimingSafeEqual = SubtleCrypto & {
  timingSafeEqual?: (a: BufferSource, b: BufferSource) => boolean;
};

const encoder = new TextEncoder();

// Hash both values to fixed 32-byte digests so timingSafeEqual never throws on
// length mismatch and response timing does not leak DISPATCH_TOKEN's length.
async function constantTimeEqual(a: string, b: string): Promise<boolean> {
  const [digestA, digestB] = await Promise.all([
    crypto.subtle.digest("SHA-256", encoder.encode(a)),
    crypto.subtle.digest("SHA-256", encoder.encode(b)),
  ]);
  const subtle = crypto.subtle as SubtleWithTimingSafeEqual;
  if (typeof subtle.timingSafeEqual === "function") {
    return subtle.timingSafeEqual(digestA, digestB);
  }
  const bytesA = new Uint8Array(digestA);
  const bytesB = new Uint8Array(digestB);
  let diff = 0;
  for (let i = 0; i < bytesA.length; i++) {
    diff |= bytesA[i] ^ bytesB[i];
  }
  return diff === 0;
}

export default {
  async fetch(req: Request, env: Env) {
    if (!env.DISPATCH_TOKEN) return new Response("not configured", { status: 503 });
    const auth = req.headers.get("authorization") ?? "";
    if (!(await constantTimeEqual(auth, `Bearer ${env.DISPATCH_TOKEN}`))) {
      return new Response("unauthorized", { status: 401 });
    }
    const url = new URL(req.url);
    const id = url.searchParams.get("id");
    if (!id) return new Response("id required", { status: 400 });
    const box = getContainer(env.RUNNER, id);
    if (url.pathname === "/start" && req.method === "POST") {
      await box.launch((await req.json<{ jit: string }>()).jit);
      return Response.json({ started: id });
    }
    return new Response("not found", { status: 404 });
  },
};
