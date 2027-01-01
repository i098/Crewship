/**
 * Thin main chat: the primary Firstmate session coordinates and looks things up,
 * and leads and workers do the work.
 *
 * Why: a main chat that edits, browses, scrapes and restarts things gets slow and
 * loses track of the owner. A written rule did not stop that, so this blocks the call.
 * Quick read-only lookups stay, or every small question would cost a subagent.
 *
 * Opt in per home with `touch <home>/config/thin-main`. In that file, a number sets
 * how many lookups per owner message pass without a reminder (default 15), and any
 * other line names one more tool to allow. Remove the file to switch off.
 * `/direct` lifts the guard for one turn. Subagents, workers, second mates and
 * other omp sessions are not touched, and when the session lock cannot say which
 * session this is, every call runs and the owner sees one notice.
 *
 * A seatbelt, not a barrier: it reads the command text, so a script on the allow
 * list can still do anything. See docs/omp.md#thin-main-chat.
 */
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join, resolve, sep } from "node:path";

interface Ctx {
	cwd?: string;
	hasUI?: boolean;
	agent?: { kind?: string };
	ui?: { notify?: (message: string, level: "info" | "warning") => void };
	hasPendingMessages?: () => boolean;
}
type Input = Record<string, unknown>;
/** The fields read from omp's tool_call, input and agent_end events. */
interface Event {
	toolName?: string;
	input?: Input;
	text?: string;
	source?: string;
	willContinue?: boolean;
}
interface Api {
	on(event: string, handler: (event: Event, ctx: Ctx) => unknown): void;
	registerCommand(name: string, command: { description: string; handler: (args: string, ctx: Ctx) => void }): void;
	sendUserMessage(text: string, options?: { deliverAs?: "steer" }): unknown;
	getAllTools(): Array<{ name: string; mcpToolName?: string; mcpReadOnlyHint?: boolean }>;
}

/** `free` never counts, `direct` is a counted lookup, `blocked` never runs. */
type Verdict = "free" | "direct" | "blocked";
type Tool = ReturnType<Api["getAllTools"]>[number];

const DEFAULT_BUDGET = 15;
// Firstmate starts every message it types into a session with this (bin/fm-operational-input.sh).
const OPERATIONAL_MARK = "\u2063";
const BLOCKED = "Thin main chat: give this to a lead (bin/fm-send.sh) or a worker (bin/fm-spawn.sh).";

// An MCP tool reads when its own name starts like a read or its server marks it
// read-only, and no part of the name says it changes something.
const READ_VERB = /^(get|list|search|find|read)([_-]|$)/;
const WRITE_VERB = /(^|[_-])(create|delete|update|add|remove|send|buy|login|learn|feedback)([_-]|$)/;
// The sed scripts that only print: `p`, `12,40p`, `/from/,/to/p`, joined by `;`.
const ADDRESS = String.raw`(?:\d+|\$|\/(?:[^\/\\\n]|\\.)*\/)`;
const PRINT = String.raw`(?:${ADDRESS}(?:,\+?${ADDRESS})?)?p`;
const SED_PRINT = new RegExp(`^${PRINT}(?:;${PRINT})*$`);

// Hand-off, waiting, asking, memory and watcher tools: the main chat's own job.
const FREE_TOOLS = new Set([
	"task", "wait", "ask", "todo", "skill_check", "retain", "recall", "reflect", "memory_edit", "unii_zoom",
	"fm_watch_arm_omp", "think", "goal", "checkpoint", "rewind", "context_notes", "new_context",
]);
const LOOK_TOOLS = new Set(["read", "grep", "glob", "find"]);
// Commands that supervise or remember (free; `web_search` counts on its own tool_call),
// and commands that only look (counted).
const COORDINATE = new Set([
	"tasks-axi", "quota-axi", "skill_check", "retain", "recall", "reflect", "memory_edit", "unii_zoom", "web_search",
]);
const LOOK = new Set([
	"ls", "cat", "head", "tail", "wc", "grep", "pwd", "date", "echo", "printf", "stat", "file", "which",
	"basename", "dirname", "realpath", "readlink", "cut", "tr", "jq", "column", "true", "false", "test", "[",
]);
const GIT_LOOK = new Set([
	"status", "log", "diff", "show", "rev-parse", "rev-list", "ls-files", "blame", "merge-base", "describe",
	"cat-file", "shortlog", "grep", "for-each-ref",
]);

// One token of a shell line. What no branch matches (a substitution, a subshell, a
// heredoc, a redirect that writes a file) makes the whole line unreadable.
const TOKEN =
	/(?<end>[;&|\n])|(?<space>[ \t])|(?<redirect>>&[12](?![\w./-])|>>?[ \t]*\/dev\/null(?![\w./-])|<(?![<>&(]))|'(?<single>[^']*)'|"(?<double>(?:[^"\\`$]|\\[\s\S]|\$(?!\())*)"|\\(?<escaped>[\s\S])|(?<plain>(?:[^ \t\n;&|<>()'"\\`$]|\$(?!['(]))+)/y;

/** The words of each command on a shell line, or undefined when it cannot be read. */
export function splitCommands(line: string): string[][] | undefined {
	const commands: string[][] = [[]];
	let word: string | undefined;
	const endWord = () => {
		if (word !== undefined) commands[commands.length - 1].push(word);
		word = undefined;
	};
	for (TOKEN.lastIndex = 0; TOKEN.lastIndex < line.length; ) {
		const token = TOKEN.exec(line)?.groups;
		if (!token) return undefined;
		const { end, space, redirect, single, double, escaped, plain } = token;
		if (plain?.startsWith("#") && word === undefined) {
			const newline = line.indexOf("\n", TOKEN.lastIndex);
			TOKEN.lastIndex = newline < 0 ? line.length : newline;
		} else if (end || space || redirect) {
			if (redirect && /^\d$/.test(word ?? "")) word = undefined; // the `2` of `2>`
			endWord();
			if (end) commands.push([]);
		} else if (escaped !== "\n") {
			word = (word ?? "") + (plain ?? single ?? double?.replace(/\\([\s\S])/g, "$1") ?? escaped);
		}
	}
	endWord();
	return commands.filter((words) => words.length > 0);
}

function looksOnlyGit(args: string[]): boolean {
	let i = 0;
	while (args[i] === "-C" || args[i] === "--no-pager") i += args[i] === "-C" ? 2 : 1;
	const [sub, ...rest] = args.slice(i);
	// These write a file or start another program.
	if (rest.some((a) => /^--(out|open|ext)/.test(a) || (sub === "grep" && /^-[A-Za-z]*O/.test(a)))) return false;
	if (sub === "branch") return rest.every((a) => /^(--show-current|--all|--list|-a|-r|-v|-vv)$/.test(a));
	if (sub === "remote") return rest.every((a) => a === "-v");
	if (sub === "worktree") return rest[0] === "list";
	return GIT_LOOK.has(sub);
}

function looksOnlyGh([noun, verb]: string[]): boolean {
	if (noun === "search") return true;
	if (noun === "auth") return verb === "status";
	return /^(pr|issue|run|repo|release|workflow)$/.test(noun ?? "") && /^(view|list|diff|checks|status)$/.test(verb ?? "");
}

/** Commands whose arguments decide whether they only look. */
const BY_ARGS = new Map<string, (args: string[]) => boolean>([
	["git", looksOnlyGit],
	["gh", looksOnlyGh],
	["gh-axi", looksOnlyGh],
	// The next three can run a program or write a file through an argument.
	["rg", (args) => !args.some((a) => /^--(pre|hostname-bin)/.test(a))],
	["find", (args) => !args.some((a) => /^-(delete|exec|execdir|ok|okdir|fls|fprint0?|fprintf)$/.test(a))],
	["sed", ([flag, script, ...files]) => flag === "-n" && SED_PRINT.test(script ?? "") && !files.some((f) => f.startsWith("-"))],
]);

/** Supervision, memory and hand-off commands: the main chat's own job, never counted. */
function coordinates(name: string, args: string[], roots: string[]): boolean {
	if (COORDINATE.has(name)) return true;
	if (name === "ratchet") return args[0] === "approve";
	// `share` publishes, `export` writes a file, `setup` and `update` install.
	if (name === "lavish-axi") return !args.some((a) => /^(share|export|setup|update)$/.test(a));
	const root = roots.find((dir) => name.startsWith(`${dir}/`));
	return /^(\.\/)?bin\/fm-[\w-]+\.sh$/.test(root ? name.slice(root.length + 1) : name);
}

function commandVerdict(words: string[], roots: string[], mayRead: (tool: string) => boolean): Verdict {
	let i = 0;
	while (/^FM_[A-Z0-9_]*=/.test(words[i] ?? "")) i++;
	if (words[i] === "timeout" && /^\d+[smh]?$/.test(words[i + 1] ?? "")) i += 2;
	const [name, ...args] = words.slice(i);
	if (name === undefined || coordinates(name, args, roots)) return "free"; // or only FM_ assignments
	// An MCP tool run as a command raises its own tool_call too, and that one counts it.
	if (name.startsWith("mcp__")) return mayRead(name) ? "free" : "blocked";
	const looks = BY_ARGS.get(name)?.(args) ?? LOOK.has(name);
	return looks ? "direct" : "blocked";
}

/** `path` with symlinks resolved as far as it exists, so a link cannot lead out of the notes. */
function real(path: string): string {
	try {
		return realpathSync(path);
	} catch {
		const parent = dirname(path);
		return parent === path ? path : join(real(parent), basename(path));
	}
}

/** True for a file in the home's private notes: data/ or state/. */
function isNote(path: string, cwd: string, home: string): boolean {
	if (!path || /^[a-z][\w+.-]*:\/\//i.test(path)) return false;
	const target = real(resolve(cwd, path.replace(/^~(?=\/|$)/, homedir())));
	const notes = [
		process.env.FM_DATA_OVERRIDE || join(home, "data"),
		process.env.FM_STATE_OVERRIDE || join(home, "state"),
	];
	return notes.some((dir) => target.startsWith(real(dir) + sep));
}

/** Every file an edit call touches is a note. An unknown edit shape is not. */
function editsNotes(input: Input, note: (path: string) => boolean): boolean {
	if (typeof input.input !== "string") return false;
	const targets: string[] = [];
	for (const raw of input.input.split("\n")) {
		const line = raw.trim();
		if (line.startsWith("[")) {
			const header = /^\[(.+)#\w+\]$/.exec(line);
			if (!header) return false;
			targets.push(header[1]);
		}
		const move = /^MV\s+(["']?)(.+)\1$/.exec(line);
		if (move) targets.push(move[2]);
	}
	return targets.length > 0 && targets.every(note);
}

/** A shell line is as restricted as its most restricted command. */
function shellVerdict(line: string, roots: string[], mayRead: (tool: string) => boolean): Verdict {
	const each = splitCommands(line)?.map((words) => commandVerdict(words, roots, mayRead));
	if (!each || each.includes("blocked")) return "blocked";
	return each.includes("direct") ? "direct" : "free";
}

function verdict(tool: string, input: Input, cwd: string, home: string, mayRead: (tool: string) => boolean): Verdict {
	if (FREE_TOOLS.has(tool)) return "free";
	const note = (path: string) => isNote(path, cwd, home);
	const path = typeof input.path === "string" ? input.path : "";
	if (LOOK_TOOLS.has(tool)) {
		// Notes, skills and other agents' results are how the main chat follows its work.
		const own = path.split(";").every((p) => /^(skill|agent|history|proc|local|artifact|memory|rule):\/\//.test(p) || note(p));
		return own ? "free" : "direct";
	}
	if (tool === "web_search") return "direct";
	if (tool === "write") return /^(out|agent|proc|local):\/\//.test(path) || note(path) ? "free" : "blocked";
	if (tool === "edit") return editsNotes(input, note) ? "free" : "blocked";
	if (tool === "bash") return shellVerdict(String(input.command ?? ""), [cwd, home], mayRead);
	return mayRead(tool) ? "direct" : "blocked";
}

/** An MCP tool that only reads, by its server's mark or its own name. */
function readsOnly(tool: Tool | undefined): boolean {
	const name = tool?.mcpToolName;
	if (name === undefined || WRITE_VERB.test(name)) return false;
	return tool?.mcpReadOnlyHint === true || READ_VERB.test(name);
}

function parentOf(pid: number): number {
	const stat = readFileSync(`/proc/${pid}/stat`, "utf8");
	return Number(stat.slice(stat.lastIndexOf(")") + 2).split(" ")[1]);
}

/**
 * Who holds the home's session lock: this process or a parent of it (`primary`),
 * another live session (`other`), or nobody readable (`unknown`).
 */
function lockOwner(state: string): "primary" | "other" | "unknown" {
	try {
		const lock = Number(readFileSync(join(state, ".lock"), "utf8").trim());
		if (!Number.isInteger(lock) || lock <= 1) return "unknown";
		for (let pid = process.pid, i = 0; pid > 1 && i < 8; pid = parentOf(pid), i++) {
			if (pid === lock) return "primary";
		}
		process.kill(lock, 0); // throws when the lock is stale
		return "other";
	} catch {
		return "unknown";
	}
}

export default function thinMain(pi: Api) {
	if (process.env.FM_TASK_ID) return; // a crewmate or scout
	// Per instance: omp binds this factory again for every subagent session.
	let used = 0;
	let override: "next" | "now" | undefined;
	let warned = false;

	function warnOnce(ctx: Ctx, why: string): void {
		if (warned) return;
		warned = true;
		ctx.ui?.notify?.(`Thin main chat is NOT guarding this session: ${why}. All tools run.`, "warning");
	}

	/** The lines of `config/thin-main` when this is the session to guard. */
	function optedIn(ctx: Ctx, cwd: string, home: string): string[] | undefined {
		if (ctx.agent?.kind === "sub" || ctx.hasUI === false) return;
		let setting: string;
		try {
			setting = readFileSync(join(process.env.FM_CONFIG_OVERRIDE || join(home, "config"), "thin-main"), "utf8");
		} catch {
			return; // not opted in
		}
		// Only a session in a firstmate checkout can be the primary, and a second mate is not.
		if (!existsSync(join(cwd, "bin", "fm-wake-drain.sh")) || existsSync(join(home, ".fm-secondmate-home"))) return;
		const owner = ctx.agent ? lockOwner(process.env.FM_STATE_OVERRIDE || join(home, "state")) : "unknown";
		if (owner === "unknown") warnOnce(ctx, "no live session lock says which session this is");
		return owner === "primary" ? setting.split("\n").map((line) => line.trim()) : undefined;
	}

	function guard(tool: string, input: Input, ctx: Ctx) {
		const cwd = ctx.cwd ?? process.cwd();
		const home = resolve(process.env.FM_HOME || process.env.FM_ROOT_OVERRIDE || cwd);
		const lines = optedIn(ctx, cwd, home);
		if (!lines || override === "now") return;

		// The owner's own list first, then the read-only rule.
		const mayRead = (name: string) => lines.includes(name) || readsOnly(pi.getAllTools().find((t) => t.name === name));
		const kind = verdict(tool, input, cwd, home, mayRead);
		if (kind === "blocked") return { block: true, reason: BLOCKED };
		if (kind === "free") return;
		const budget = Number(lines.find((line) => /^\d+$/.test(line)) ?? DEFAULT_BUDGET);
		if (++used <= budget) return;
		// A reminder, never a block: the owner wants quick lookups to stay.
		return {
			additionalContext: `Thin main chat reminder: ${used} lookups since the last owner message (reminder above ${budget}). Answer the owner, or give the rest to a lead (bin/fm-send.sh) or a worker (bin/fm-spawn.sh).`,
		};
	}

	pi.on("tool_call", (event, ctx) => {
		try {
			return guard(String(event.toolName ?? ""), event.input ?? {}, ctx);
		} catch (error) {
			// omp blocks a call whose handler throws; this guard must never lock the owner out.
			warnOnce(ctx, `the check failed (${error instanceof Error ? error.message : String(error)})`);
			return undefined;
		}
	});

	// Typed or RPC input is the owner's, except what Firstmate types for itself.
	pi.on("input", (event) => {
		const text = String(event.text ?? "");
		if (event.source === "extension" || text.startsWith(OPERATIONAL_MARK) || /^\/direct(\s|$)/.test(text)) return;
		used = 0;
		override = override === "next" ? "now" : undefined;
	});

	pi.on("agent_end", (event, ctx) => {
		if (override === "now" && !event.willContinue && !ctx.hasPendingMessages?.()) override = undefined;
	});

	pi.registerCommand("direct", {
		description: "Thin main chat: allow direct tool use for one turn",
		handler: (args, ctx) => {
			const message = args.trim();
			override = message ? "now" : "next";
			if (message) used = 0;
			ctx.ui?.notify?.(`Thin main chat is off for ${message ? "this turn" : "your next message"} only.`, "info");
			if (message) pi.sendUserMessage(message, { deliverAs: "steer" });
		},
	});
}
