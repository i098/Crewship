/**
 * ratchet-omp: host rules and the skill-discovery gate for every omp session.
 *
 * 1. Rules. Before each bash, write and edit call, send the call as Claude
 *    PreToolUse JSON to the pinned `ratchet` binary, with the rules repo
 *    ~/.config/ratchet-host as cwd. deny and ask block; a warn note goes to the
 *    agent after the result. Ratchet errors fail open, and each one is logged.
 * 2. Skill gate. In each session, and again after each user message, bash, edit,
 *    write, eval, task and ast_edit stay blocked until the agent calls
 *    skill_check and reads each named skill with `read skill://<name>`.
 *    Subagents have their own session, so they have their own gate.
 *
 * One switch for both: ~/.config/ratchet-host/MODE holds "enforce" or "warn".
 * Log: ~/.local/state/ratchet/omp.jsonl. Details and rollback: README.md here.
 */
import { spawnSync } from "node:child_process";
import { appendFileSync, mkdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";

const RULES = join(homedir(), ".config/ratchet-host");
const BIN = join(homedir(), ".local/bin/ratchet");
const LOG_DIR = join(homedir(), ".local/state/ratchet");
const GATED: Record<string, true> = { bash: true, edit: true, write: true, eval: true, task: true, ast_edit: true };

// Agents may approve their own ask calls (owner order 2026-12-03); each approve/wrong/demote call is logged.
const APPROVE_CMD = /\bratchet\b[\s\S]{0,120}?\b(?:approve|wrong|demote)\b/;

type Input = Record<string, unknown>;
interface Ctx {
	cwd: string;
	sessionManager?: { getSessionId?(): string };
}
interface ToolCall {
	toolName?: string;
	input?: Input;
}
interface Result {
	block?: boolean;
	reason?: string;
	input?: Input;
	additionalContext?: string;
}
interface Api {
	zod: { object(s: object): unknown; array(t: unknown): unknown; string(): { optional(): unknown } };
	on(event: "tool_call", h: (e: ToolCall, ctx: Ctx) => Result | undefined): void;
	on(event: "input", h: (e: unknown, ctx: Ctx) => undefined): void;
	getActiveTools(): string[];
	registerTool(def: {
		name: string;
		label: string;
		loadMode: "essential";
		approval: "read";
		description: string;
		parameters: unknown;
		execute(id: string, p: { matched: string[]; none_reason?: string }, s: unknown, u: unknown, ctx: Ctx): Promise<{ content: { type: "text"; text: string }[] }>;
	}): void;
}

type RatchetCall = { tool_name: string; tool_input: Input };
const pendingAsk = new Map<string, RatchetCall[]>();
const APPROVE = "ratchet approve";

function log(entry: Record<string, unknown>): void {
	try {
		mkdirSync(LOG_DIR, { recursive: true });
		appendFileSync(join(LOG_DIR, "omp.jsonl"), `${JSON.stringify({ ts: new Date().toISOString(), ...entry })}\n`);
	} catch {}
}

function enforcing(): boolean {
	try {
		return readFileSync(join(RULES, "MODE"), "utf8").trim() !== "warn";
	} catch {
		return true;
	}
}

const sid = (ctx: Ctx) => ctx.sessionManager?.getSessionId?.() ?? "unknown";

// ---------- rules ----------

// Ratchet ignores absolute paths outside its repo, so send them root-relative ("home/u/x").
const rel = (cwd: string, p: string) => resolve(cwd, p).replace(/^\/+/, "");
const isFile = (p: unknown): p is string => typeof p === "string" && p !== "" && !p.includes("://");

/** Claude-shaped calls for one omp call: one for bash, one per file path for write/edit. */
function claudeCalls(tool: string, input: Input, cwd: string): RatchetCall[] {
	if (tool === "bash" && typeof input.command === "string") return [{ tool_name: "Bash", tool_input: { command: input.command } }];
	if (tool === "write" && isFile(input.path)) return [{ tool_name: "Write", tool_input: { file_path: rel(cwd, input.path), content: "" } }];
	if (tool === "edit" && typeof input.input === "string") {
		const paths = new Set<string>();
		for (const m of input.input.matchAll(/^\[([^\]\n]+?)#[0-9A-Fa-f]{4}\]|^MV\s+"?([^"\n]+)"?$/gm)) {
			const p = (m[1] ?? m[2] ?? "").trim();
			if (isFile(p)) paths.add(rel(cwd, p));
		}
		return [...paths].map(p => ({ tool_name: "Edit", tool_input: { file_path: p, old_string: "", new_string: "" } }));
	}
	return [];
}

function ratchet(session: string, call: RatchetCall): { decision?: string; reason?: string; note?: string } | undefined {
	const r = spawnSync(BIN, ["hook", "PreToolUse", "--harness", "claude"], {
		cwd: RULES,
		input: JSON.stringify({ session_id: session, hook_event_name: "PreToolUse", ...call, cwd: RULES }),
		encoding: "utf8",
		timeout: 5000,
	});
	if (r.error || r.status !== 0) {
		log({ session, event: "ratchet_error", error: String(r.error ?? `exit ${r.status}: ${r.stderr}`).slice(0, 500) });
		return undefined;
	}
	if (!r.stdout.trim()) return {};
	try {
		const o = JSON.parse(r.stdout) as { hookSpecificOutput?: { permissionDecision?: string; permissionDecisionReason?: string }; systemMessage?: string };
		return { decision: o.hookSpecificOutput?.permissionDecision, reason: o.hookSpecificOutput?.permissionDecisionReason, note: o.systemMessage };
	} catch {
		log({ session, event: "ratchet_error", error: `bad JSON: ${r.stdout.slice(0, 300)}` });
		return undefined;
	}
}

function checkRules(e: ToolCall, ctx: Ctx, enforce: boolean): Result | undefined {
	const session = sid(ctx);
	const asks: RatchetCall[] = [];
	const notes: string[] = [];
	for (const call of claudeCalls(e.toolName ?? "", e.input ?? {}, ctx.cwd)) {
		const v = ratchet(session, call);
		if (!v) continue; // fail open; logged
		if (v.note) notes.push(v.note);
		if (v.decision !== "deny" && v.decision !== "ask") continue;
		let reason = v.reason ?? "ratchet: blocked";
		if (v.decision === "ask") reason += `\n  To approve this call once, run \`${APPROVE}\` as a separate bash call. Then retry.`;
		log({ session, event: v.decision, enforce, tool: call.tool_name, reason: reason.split("\n")[1] ?? reason });
		if (enforce && v.decision === "deny") {
			pendingAsk.delete(session);
			return { block: true, reason };
		}
		if (enforce) asks.push(call);
		notes.push(enforce ? reason : `[ratchet warn mode, would ${v.decision}] ${reason}`);
	}
	if (asks.length) {
		pendingAsk.set(session, asks);
		return { block: true, reason: notes.join("\n") };
	}
	return notes.length ? { additionalContext: notes.join("\n") } : undefined;
}

const shellWord = (s: string) => `'${s.replaceAll("'", "'\\''")}'`;

// `ratchet approve`, then optional plain arguments (the ask text, --ttl, --uses), then an optional
// `2>&1` and one output filter. Any other shell syntax is no approve. The arguments are ignored: the
// approval always covers exactly the pending call, so the stored approval is the same with or without them.
const APPROVE_RE = /^ratchet approve(?:[ \t]+[^\n|;&<>`$()\\]*)?(?<merge>[ \t]+2>&1)?(?:[ \t]*\|[ \t]*(?<pipe>(?:tail|head|cat)(?:[ \t]+-?[\w=]+)*))?[ \t]*$/;

/** One scoped `ratchet approve` CLI line per unwaived ask of the pending calls, or a deny Result. Throws if ratchet fails. */
function approveCommands(calls: RatchetCall[]): string[] | Result {
	const commands: string[] = [];
	for (const { tool_name, tool_input } of calls) {
		const write = tool_name !== "Bash";
		const subject = String(write ? tool_input.file_path : tool_input.command);
		const out = spawnSync(BIN, ["try", "--json", write ? "--write" : "--", subject], {
			cwd: RULES, encoding: "utf8", timeout: 5000,
		});
		if (out.error || out.status !== 0) throw out.error ?? new Error(`ratchet try exited with status ${out.status}`);
		const { decision, findings } = JSON.parse(out.stdout) as {
			decision: string;
			findings: { level: string; rule_id: string; observed: string; waived: boolean }[];
		};
		if (decision === "deny") return { block: true, reason: "Ratchet now denies this call. A one-shot approval cannot remove the deny." };
		for (const f of findings) {
			if (f.level !== "ask" || f.waived) continue;
			commands.push([BIN, "approve", "--rule", f.rule_id, write ? "--write" : "--", write ? subject : f.observed].map(shellWord).join(" "));
		}
	}
	return commands;
}

function approve(e: ToolCall, ctx: Ctx): Result | undefined {
	const command = e.input?.command;
	const m = typeof command === "string" ? APPROVE_RE.exec(command.trim()) : null;
	if (e.toolName !== "bash" || !m) return;
	const session = sid(ctx);
	const calls = pendingAsk.get(session);
	if (!calls) return { block: true, reason: "Ratchet has no pending ask in this session." };
	let commands: string[] | Result;
	try {
		commands = approveCommands(calls);
	} catch (error) {
		log({ session, event: "ratchet_error", error: String(error).slice(0, 500) });
		return { block: true, reason: "Ratchet could not check the pending ask. No approval was added." };
	}
	if (!Array.isArray(commands)) return commands;
	pendingAsk.delete(session);
	if (!commands.length) return { block: true, reason: "Ratchet no longer asks for this call. Retry it." };
	// The pinned hook rejects self-approval. Pass only scoped one-shot CLI arguments to bash.
	const tail = `${m.groups?.merge ? " 2>&1" : ""}${m.groups?.pipe ? ` | ${m.groups.pipe}` : ""}`;
	return { input: { ...e.input, command: `(cd ${shellWord(RULES)} && ${commands.join(" && ")})${tail}` } };
}

function logApprovals(e: ToolCall, ctx: Ctx): void {
	const tool = e.toolName ?? "";
	if (tool !== "bash" && tool !== "eval") return;
	const text = Object.values(e.input ?? {}).filter(v => typeof v === "string").join("\n");
	if (APPROVE_CMD.test(text)) log({ session: sid(ctx), event: "agent_approve", tool, input: text.slice(0, 300) });
}

// ---------- skill gate ----------

interface Gate {
	declared: boolean;
	pending: Set<string>;
	read: Set<string>;
	noted: boolean;
}
const gates = new Map<string, Gate>();
function gate(ctx: Ctx): Gate {
	const id = sid(ctx);
	let g = gates.get(id);
	if (!g) gates.set(id, (g = { declared: false, pending: new Set(), read: new Set(), noted: false }));
	return g;
}

/** A read skill path ("name/file.md") covers a declared name or its sub-path. */
const covers = (path: string, name: string) => path === name || path.startsWith(`${name}/`);

// Declare in tool_call, not in execute: tool_call runs in call order, so a gated call in the same batch already sees it.
function declareSkills(e: ToolCall, g: Gate, ctx: Ctx): Result | undefined {
	const raw = e.input?.matched;
	let list: unknown = raw;
	if (typeof raw === "string") {
		try {
			list = JSON.parse(raw);
		} catch {
			list = [raw];
		}
	}
	const names = [...new Set((Array.isArray(list) ? list : []).map(n => String(n).trim().replace(/^skill:\/\//, "")).filter(Boolean))];
	const none = String(e.input?.none_reason ?? "").trim();
	if (names.length === 0 && !none) return { block: true, reason: "skill_check: name the matched skills, or pass matched: [] with a none_reason." };
	g.declared = true;
	g.pending = new Set(names.filter(n => ![...g.read].some(r => covers(r, n))));
	log({ session: sid(ctx), event: "skill_check", matched: names, none_reason: none || undefined });
	return undefined;
}

function checkGate(e: ToolCall, ctx: Ctx, enforce: boolean, tools: () => string[]): Result | undefined {
	const g = gate(ctx);
	const path = e.input?.path;
	if (e.toolName === "read" && typeof path === "string" && path.startsWith("skill://")) {
		const p = path.slice("skill://".length).replace(/:[^/]*$/, ""); // "skill://name/f.md:10" -> "name/f.md"
		g.read.add(p);
		for (const n of g.pending) if (covers(p, n)) g.pending.delete(n);
		return undefined;
	}
	if (e.toolName === "skill_check") return declareSkills(e, g, ctx);
	if (!GATED[e.toolName ?? ""] || (g.declared && g.pending.size === 0)) return undefined;
	if (e.toolName === "bash" && /^\s*skill_check\b[^;&|]*$/.test(String(e.input?.command ?? ""))) return undefined; // tool-command form
	if (!tools().includes("skill_check")) return undefined; // restricted child without extension tools
	const reason = g.declared
		? `Skill gate: read each skill you named, then retry: ${[...g.pending].map(n => `skill://${n}`).join(", ")}`
		: "Skill gate: call skill_check first. Name the skills from the index or a cat-* router that match this task and read each with `read skill://<name>`, or pass matched: [] with a none_reason.";
	log({ session: sid(ctx), event: "gate_closed", enforce, tool: e.toolName });
	if (enforce) return { block: true, reason };
	if (g.noted) return undefined;
	g.noted = true;
	return { additionalContext: `[skill gate warn mode] ${reason}` };
}

export default function ratchetOmp(pi: Api): void {
	const z = pi.zod;
	const tools = () => {
		try {
			return pi.getActiveTools();
		} catch {
			return [];
		}
	};

	pi.registerTool({
		name: "skill_check",
		label: "Skill check",
		loadMode: "essential", // a native tool, not only a bash/eval tool command
		approval: "read",
		description:
			"Skill gate. Before the first bash/edit/write/eval/task call after each user message, name the skills that match the task (from the skills index or a cat-* router), then read each with read skill://<name>. If none applies, pass matched: [] and a short none_reason.",
		parameters: z.object({ matched: z.array(z.string()), none_reason: z.string().optional() }),
		async execute(_id, _p, _s, _u, ctx) {
			const pending = [...gate(ctx).pending].map(n => `skill://${n}`);
			const text = pending.length ? `Gate opens after you read: ${pending.join(", ")}` : "Gate open.";
			return { content: [{ type: "text", text }] };
		},
	});

	pi.on("input", (_e, ctx) => {
		gates.delete(sid(ctx));
		return undefined;
	});

	pi.on("tool_call", (e, ctx) => {
		logApprovals(e, ctx);
		const enforce = enforcing();
		const blocked = checkGate(e, ctx, enforce, tools);
		if (blocked?.block) return blocked;
		const approval = approve(e, ctx);
		if (approval) return approval;
		const rules = checkRules(e, ctx, enforce);
		if (rules?.block) return rules;
		const context = [blocked?.additionalContext, rules?.additionalContext].filter(Boolean).join("\n");
		return context ? { additionalContext: context } : undefined;
	});
}
