/**
 * Thin main chat: the primary Firstmate session coordinates, and subagents do the work.
 *
 * Why: a main chat that edits, browses, scrapes and restarts things gets slow and
 * loses track of the owner. A written rule did not stop that, so this blocks the call.
 *
 * Opt in per home with `touch <home>/config/thin-main`; a number in the file sets the
 * budget of direct tool calls per owner message (default 6). Remove the file to switch
 * off. `/direct` lifts the guard for one turn. Subagents, workers, second mates and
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
}

const DEFAULT_BUDGET = 6;
// Firstmate starts every message it types into a session with this (bin/fm-operational-input.sh).
const OPERATIONAL_MARK = "\u2063";
const BLOCKED = "Thin main chat: give this to a subagent with the task tool.";

// Hand-off, waiting, asking, memory and watcher tools: the main chat's own job.
const FREE_TOOLS = new Set([
	"task", "wait", "ask", "todo", "skill_check", "retain", "recall", "reflect", "memory_edit", "unii_zoom",
	"fm_watch_arm_omp", "think", "goal", "checkpoint", "rewind", "context_notes", "new_context",
]);
const LOOK_TOOLS = new Set(["read", "grep", "glob", "find"]);
// Commands that supervise or remember (free), and commands that only look (counted).
const COORDINATE = new Set(["tasks-axi", "quota-axi", "skill_check", "retain", "recall", "reflect", "memory_edit", "unii_zoom"]);
const LOOK = new Set([
	"ls", "cat", "head", "tail", "wc", "grep", "rg", "pwd", "date", "echo", "printf", "stat", "file", "which",
	"basename", "dirname", "realpath", "readlink", "cut", "tr", "jq", "column", "true", "false", "test", "[",
]);
const GIT_LOOK = new Set([
	"status", "log", "diff", "show", "rev-parse", "rev-list", "ls-files", "blame", "merge-base", "describe",
	"cat-file", "shortlog", "grep", "for-each-ref",
]);

/**
 * The words of each command on a shell line, or undefined when the line holds
 * something this cannot follow: a substitution, a subshell, a heredoc, or a
 * redirect that writes a file.
 */
export function splitCommands(line: string): string[][] | undefined {
	const commands: string[][] = [];
	let words: string[] = [];
	let word: string | undefined;
	const endWord = () => {
		if (word !== undefined) words.push(word);
		word = undefined;
	};
	const endCommand = () => {
		endWord();
		if (words.length) commands.push(words);
		words = [];
	};
	const add = (text: string) => (word = (word ?? "") + text);
	for (let i = 0; i < line.length; i++) {
		const c = line[i];
		if (c === "'") {
			const end = line.indexOf("'", i + 1);
			if (end < 0) return undefined;
			add(line.slice(i + 1, end));
			i = end;
		} else if (c === '"') {
			add("");
			for (i++; line[i] !== '"'; i++) {
				if (i >= line.length || line[i] === "`" || line.startsWith("$(", i)) return undefined;
				add(line[i] === "\\" ? (line[++i] ?? "") : line[i]);
			}
		} else if (c === "\\") {
			const next = line[++i] ?? "";
			if (next !== "\n") add(next);
		} else if (c === "`" || c === "(" || c === ")" || line.startsWith("$'", i)) {
			return undefined;
		} else if (c === "#" && word === undefined) {
			while (i + 1 < line.length && line[i + 1] !== "\n") i++;
		} else if (c === ">" || c === "<") {
			// Allowed: read from a file, copy a file descriptor, or discard output.
			const redirect = /^(?:>&[12](?![\w./-])|>>?[ \t]*\/dev\/null(?![\w./-])|<(?![<>&(]))/.exec(line.slice(i));
			if (!redirect) return undefined;
			if (/^\d$/.test(word ?? "")) word = undefined;
			endWord();
			i += redirect[0].length - 1;
		} else if (c === ";" || c === "&" || c === "|" || c === "\n") {
			endCommand();
		} else if (c === " " || c === "\t") {
			endWord();
		} else {
			add(c);
		}
	}
	endCommand();
	return commands;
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

function commandVerdict(words: string[], roots: string[]): Verdict {
	let i = 0;
	while (/^FM_[A-Z0-9_]*=/.test(words[i] ?? "")) i++;
	if (words[i] === "timeout" && /^\d+[smh]?$/.test(words[i + 1] ?? "")) i += 2;
	const [name, ...args] = words.slice(i);
	if (name === undefined) return "free"; // only FM_ assignments
	if (/^(\.\/)?bin\/fm-[\w-]+\.sh$/.test(name)) return "free";
	if (roots.some((root) => name.startsWith(`${root}/bin/`) && /^fm-[\w-]+\.sh$/.test(name.slice(root.length + 5)))) return "free";
	if (COORDINATE.has(name) || (name === "ratchet" && args[0] === "approve")) return "free";
	if (name === "git") return looksOnlyGit(args) ? "direct" : "blocked";
	if (name === "gh" || name === "gh-axi") {
		const [noun, verb] = args;
		const looks =
			noun === "search" ||
			(noun === "auth" && verb === "status") ||
			(/^(pr|issue|run|repo|release|workflow)$/.test(noun ?? "") && /^(view|list|diff|checks|status)$/.test(verb ?? ""));
		return looks ? "direct" : "blocked";
	}
	if (name === "rg" && args.some((a) => a.startsWith("--pre"))) return "blocked";
	return LOOK.has(name) ? "direct" : "blocked";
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

function verdict(tool: string, input: Input, cwd: string, home: string): Verdict {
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
	if (tool === "bash") {
		const commands = splitCommands(String(input.command ?? ""));
		const roots = [cwd, home];
		const each = commands?.map((words) => commandVerdict(words, roots));
		if (!each || each.includes("blocked")) return "blocked";
		return each.includes("direct") ? "direct" : "free";
	}
	return "blocked";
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

	function guard(tool: string, input: Input, ctx: Ctx): { block: true; reason: string } | undefined {
		if (ctx.agent?.kind === "sub" || ctx.hasUI === false) return;
		const cwd = ctx.cwd ?? process.cwd();
		const home = resolve(process.env.FM_HOME || process.env.FM_ROOT_OVERRIDE || cwd);
		let setting: string;
		try {
			setting = readFileSync(join(process.env.FM_CONFIG_OVERRIDE || join(home, "config"), "thin-main"), "utf8").trim();
		} catch {
			return; // not opted in
		}
		// Only a session in a firstmate checkout can be the primary, and a second mate is not.
		if (!existsSync(join(cwd, "bin", "fm-wake-drain.sh")) || existsSync(join(home, ".fm-secondmate-home"))) return;
		const owner = ctx.agent ? lockOwner(process.env.FM_STATE_OVERRIDE || join(home, "state")) : "unknown";
		if (owner === "other") return;
		if (owner === "unknown") return warnOnce(ctx, "no live session lock says which session this is");
		if (override === "now") return;

		const kind = verdict(tool, input, cwd, home);
		if (kind === "blocked") return { block: true, reason: BLOCKED };
		if (kind === "free") return;
		const budget = /^\d+$/.test(setting) ? Number(setting) : DEFAULT_BUDGET;
		if (used >= budget) {
			return {
				block: true,
				reason: `Thin main chat: ${budget} direct tool calls since the last owner message, so answer the owner now or give this to a subagent with the task tool.`,
			};
		}
		used++;
		return;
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
