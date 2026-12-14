// Latest published version per component. One request per component, cached on disk.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs"
import { HOME, type Component, type Source } from "./components.ts"

export const CACHE_MS = 30 * 60_000 // unauthenticated GitHub allows 60 requests/hour; 23 are api.github.com
const CACHE_DIR = `${process.env.XDG_CACHE_HOME ?? `${HOME}/.cache`}/fleet-health`
const CACHE_FILE = `${CACHE_DIR}/latest.json`
const RETRY_MS = 5 * 60_000
// Optional: a token in the environment lifts the 60 requests/hour unauthenticated GitHub limit. Never read from files.
const TOKEN = process.env.GITHUB_TOKEN ?? process.env.GH_TOKEN
const GAP_MS = 300

// limit: set when the newest release is not the one compared (it has no archive for this host)
export type Latest = { version: string | null; at: number; error?: string; limit?: string }
export type Cache = Record<string, Latest>

export const loadCache = (): Cache => {
  try {
    return existsSync(CACHE_FILE) ? JSON.parse(readFileSync(CACHE_FILE, "utf8")) : {}
  } catch {
    return {}
  }
}

const getJson = async (url: string) => {
  const response = await fetch(url, { headers: { "user-agent": "crewship-fleet-health", accept: "application/json", ...(TOKEN && new URL(url).host === "api.github.com" ? { authorization: `Bearer ${TOKEN}` } : {}) }, signal: AbortSignal.timeout(15_000) })
  if (!response.ok) throw new Error(`HTTP ${response.status} ${new URL(url).host}`)
  return response.json() as Promise<any>
}
const parts = (v: string) => v.split(/[.-]/).map(n => parseInt(n, 10) || 0)
export function compare(a: string, b: string) {
  const [baseA, ...preA] = a.replace(/^\D+/, "").split(/-(.*)/), [baseB, ...preB] = b.replace(/^\D+/, "").split(/-(.*)/)
  const x = parts(baseA), y = parts(baseB)
  for (let i = 0; i < Math.max(x.length, y.length); i++) if ((x[i] ?? 0) !== (y[i] ?? 0)) return (x[i] ?? 0) - (y[i] ?? 0)
  const sa = preA[0], sb = preB[0]
  if (!sa || !sb) return sa ? -1 : sb ? 1 : 0
  const p = sa.split("."), q = sb.split(".")
  for (let i = 0; i < Math.max(p.length, q.length); i++) {
    if (p[i] === undefined || q[i] === undefined) return p[i] === undefined ? -1 : 1
    const d = /^\d+$/.test(p[i]) && /^\d+$/.test(q[i]) ? Number(p[i]) - Number(q[i]) : p[i].localeCompare(q[i])
    if (d) return d
  }
  return 0
}
export type Comparison = "up to date" | "outdated" | "custom" | "unknown"
// The state of an installed component against its latest release; custom builds are never outdated.
export const classify = (have: string, latest: string | null, custom?: RegExp): Comparison =>
  custom?.test(have) ? "custom" : latest === null ? "unknown" : compare(have, latest) >= 0 ? "up to date" : "outdated"
const newest = (versions: string[]) => versions.reduce((a, b) => (compare(a, b) >= 0 ? a : b))

const ARCH: Record<string, string> = { x64: "x86_64", arm64: "aarch64" }
export const hostArch = () => ARCH[process.arch] ?? process.arch

// The newest non-draft release with an asset matching the filter; `limit` says so when a newer release lacks one.
export function pickRelease(releases: any[], prefix: string, asset: string, arch = hostArch()): { version: string | null; limit?: string } {
  const live = releases.filter(r => !r.draft)
  const want = asset.replace("{arch}", arch)
  const version = (r: any) => String(r.tag_name).slice(prefix.length)
  const hit = live.find(r => (r.assets ?? []).some((a: any) => String(a.name).includes(want)))
  if (!hit) return { version: null }
  return live[0] === hit ? { version: version(hit) } : { version: version(hit), limit: `newest release ${version(live[0])} has no ${arch} archive` }
}

async function fetchLatest(source: Source): Promise<{ version: string | null; limit?: string }> {
  if (source.kind === "github" && source.asset) return pickRelease(await getJson(`https://api.github.com/repos/${source.repo}/releases?per_page=30`), source.prefix ?? "", source.asset)
  return { version: await fetchVersion(source) }
}

async function fetchVersion(source: Source): Promise<string | null> {
  switch (source.kind) {
    case "github": {
      const api = `https://api.github.com/repos/${source.repo}/releases`
      const release = source.prerelease ? (await getJson(`${api}?per_page=10`)).find((r: any) => !r.draft) : await getJson(`${api}/latest`)
      return release ? String(release.tag_name).slice((source.prefix ?? "").length) : null
    }
    case "npm":
      return (await getJson(`https://registry.npmjs.org/${source.pkg}/latest`)).version
    case "pypi":
      return (await getJson(`https://pypi.org/pypi/${source.pkg}/json`)).info.version
    case "rex":
      return (await getJson("https://blob.superlogical.com/api/releases/rex/stable")).version
    case "node":
      return newest((await getJson("https://nodejs.org/dist/index.json")).map((r: any) => r.version)).replace(/^v/, "")
    case "rustup": {
      const toml = await (await fetch("https://static.rust-lang.org/rustup/release-stable.toml", { signal: AbortSignal.timeout(15_000) })).text()
      return toml.match(/^version = '([0-9.]+)'$/m)?.[1] ?? null
    }
    case "forgejo": {
      const releases = await getJson("https://codeberg.org/api/v1/repos/forgejo/forgejo/releases?draft=false&pre-release=false&limit=50")
      return newest(releases.map((r: any) => r.tag_name)).replace(/^v/, "")
    }
    case "head":
      return String((await getJson(`https://api.github.com/repos/${source.repo}/commits/HEAD`)).sha).slice(0, 7)
  }
}

const save = (cache: Cache) => {
  try {
    mkdirSync(CACHE_DIR, { recursive: true })
    writeFileSync(CACHE_FILE, JSON.stringify(cache))
  } catch {}
}

// Fetches only entries older than CACHE_MS, one at a time; a failure keeps the old value and retries after RETRY_MS.
export async function refreshLatest(list: Component[], cache: Cache, onUpdate: () => void): Promise<void> {
  const now = Date.now()
  for (const c of list) {
    const hit = cache[c.name]
    if (hit && now - hit.at < (hit.error ? RETRY_MS : CACHE_MS)) continue
    try {
      cache[c.name] = { ...(await fetchLatest(c.source)), at: Date.now() }
    } catch (e) {
      cache[c.name] = { version: hit?.version ?? null, at: Date.now(), error: (e as Error).message }
    }
    save(cache)
    onUpdate()
    await Bun.sleep(GAP_MS)
  }
}
