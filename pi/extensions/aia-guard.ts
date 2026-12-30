/**
 * aia-guard — the soft guard of a pi role (docs/pi.md, "Guard").
 *
 * The same rules as the Claude hooks of the engine, as functions: `lint(command)` returns the reason a Bash command is
 * refused, or null. It is a policy layer that stops an unattended session from running into what a person must answer
 * (a dollar-brace inside double quotes) or into habits the owner forbids (rm with a relative path, pkill -f); it is NOT
 * a security boundary — pi runs this extension in-process with full rights and the shell can do anything the user can.
 * Real isolation is the container / bubblewrap / separate user (docs/pi.md, "Gaps").
 *
 * The file is plain TypeScript with erasable types only, so `node` runs it for the table test as well
 * (tests/test_pi_guard.py). Env: AIA_PI_ALLOW — extra directories (colon separated) where write/edit may go besides
 * the role's cwd.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import * as path from "node:path";

export const HINT =
	"A dollar-brace inside double quotes makes the harness stop and ask a person, which blocks an unattended session. " +
	"Rewrite: put the text in single quotes, in a quoted heredoc, or in a file (--body-file); or escape the dollar. " +
	"Use absolute paths with rm.";

export const BACKTICK_HINT =
	"`…` inside double quotes runs the text between the backticks as a command in the shell — a message with `yes` in " +
	"it hangs a session with an endless command substitution. Rewrite: put the text in single quotes, in a quoted " +
	"heredoc, or in a file (--body-file); or escape each backtick as \\` (or use $( … ) for a real command).";

const HEREDOC = /<<(-?)\s*(?:'([^']+)'|"([^"]+)"|\\([A-Za-z_][A-Za-z0-9_]*))/g;

/** Port of aia.bash_lint._without_quoted_heredocs: the bodies of QUOTED heredocs are removed (bash takes them
 *  literally); an unquoted heredoc body is kept — bash expands it. */
export function withoutQuotedHeredocs(cmd: string): string {
	let out = "";
	let i = 0;
	const n = cmd.length;
	while (i < n) {
		HEREDOC.lastIndex = i;
		const m = HEREDOC.exec(cmd);
		if (!m) {
			out += cmd.slice(i);
			break;
		}
		const nl = cmd.indexOf("\n", m.index + m[0].length);
		let end = -1;
		if (nl >= 0) {
			const stripTabs = m[1] === "-";
			const delim = m[2] ?? m[3] ?? m[4];
			let j = nl + 1;
			while (j < n) {
				let e = cmd.indexOf("\n", j);
				if (e < 0) e = n;
				const line = cmd.slice(j, e);
				if ((stripTabs ? line.replace(/^\t+/, "") : line) === delim) {
					end = e < n ? e + 1 : n;
					break;
				}
				if (e >= n) break;
				j = e + 1;
			}
		}
		if (end < 0) {
			out += cmd.slice(i, m.index + m[0].length);
			i = m.index + m[0].length;
			continue;
		}
		out += cmd.slice(i, nl + 1) + " ";
		i = end;
	}
	return out;
}

/** Port of aia.bash_lint.has_brace_in_double_quotes: single quotes, backslash escapes and the bodies of quoted
 *  heredocs are skipped, the body of `$( ... )` is left to the shell. */
export function hasBraceInDoubleQuotes(cmd: string): boolean {
	cmd = withoutQuotedHeredocs(cmd);
	let q: string | null = null;
	let i = 0;
	const n = cmd.length;
	while (i < n) {
		const c = cmd[i];
		if (q === null) {
			if (c === "\\") i += 1;
			else if (c === "'" || c === '"') q = c;
		} else if (q === "'") {
			if (c === "'") q = null;
		} else {
			if (c === "\\") i += 1;
			else if (c === '"') q = null;
			else if (c === "$" && cmd.slice(i + 1, i + 2) === "{") return true;
			else if (c === "$" && cmd.slice(i + 1, i + 2) === "(") {
				let depth = 0;
				i += 1;
				while (i < n) {
					if (cmd[i] === "(") depth += 1;
					if (cmd[i] === ")") depth -= 1;
					if (depth === 0) break;
					i += 1;
				}
			}
		}
		i += 1;
	}
	return false;
}

/** Port of aia.bash_lint.has_backtick_in_double_quotes: a backtick inside double quotes runs the text between
 *  backticks as a command. Single quotes, backslash escapes, quoted heredoc bodies and `$( ... )` are not flagged. */
export function hasBacktickInDoubleQuotes(cmd: string): boolean {
	cmd = withoutQuotedHeredocs(cmd);
	let q: string | null = null;
	let i = 0;
	const n = cmd.length;
	while (i < n) {
		const c = cmd[i];
		if (q === null) {
			if (c === "\\") i += 1;
			else if (c === "'" || c === '"') q = c;
		} else if (q === "'") {
			if (c === "'") q = null;
		} else {
			if (c === "\\") i += 1;
			else if (c === '"') q = null;
			else if (c === "`") return true;
			else if (c === "$" && cmd.slice(i + 1, i + 2) === "(") {
				let depth = 0;
				i += 1;
				while (i < n) {
					if (cmd[i] === "(") depth += 1;
					if (cmd[i] === ")") depth -= 1;
					if (depth === 0) break;
					i += 1;
				}
			}
		}
		i += 1;
	}
	return false;
}

/** `rm` whose path argument is not absolute (an approximation: command words after ; | & ( and at the start). */
export function rmRelative(cmd: string): boolean {
	for (const seg of cmd.split(/[;|&(\n]+/)) {
		const toks = seg.trim().split(/\s+/);
		if (toks[0] !== "rm") continue;
		for (const t of toks.slice(1)) {
			if (t.startsWith("-") || t === "") continue;
			if (!t.startsWith("/") && !t.startsWith("'/") && !t.startsWith('"/')) return true;
		}
	}
	return false;
}

/** `pkill -f` / `pkill --full`: matches every process whose command line mentions the pattern. */
export function pkillFull(cmd: string): boolean {
	return /(^|[;|&(\s])pkill\s+(?:-\w*f\w*|--full)(\s|$)/.test(cmd);
}

export function lint(cmd: string): string | null {
	if (hasBraceInDoubleQuotes(cmd)) return HINT;
	if (hasBacktickInDoubleQuotes(cmd)) return BACKTICK_HINT;
	if (rmRelative(cmd)) return "rm with a relative path is refused: use an absolute path.";
	if (pkillFull(cmd)) return "pkill -f is refused: it kills every process that mentions the pattern; use a pid.";
	return null;
}

/** Soft jail for write/edit: the file must be under the cwd or an AIA_PI_ALLOW directory. */
export function insideJail(file: string, cwd: string, allow: string[]): boolean {
	const abs = path.resolve(cwd, file);
	return [cwd, ...allow].filter(Boolean).some((d) => {
		const r = path.relative(path.resolve(d), abs);
		return r === "" || (!r.startsWith("..") && !path.isAbsolute(r));
	});
}

export default function (pi: ExtensionAPI) {
	pi.on("tool_call", async (event: any, ctx: any) => {
		if (event.toolName === "bash") {
			const why = lint(String(event.input?.command ?? ""));
			if (why) return { block: true, reason: why };
		}
		if (event.toolName === "write" || event.toolName === "edit") {
			const file = String(event.input?.path ?? event.input?.file_path ?? "");
			const allow = (process.env.AIA_PI_ALLOW ?? "").split(":").filter(Boolean);
			if (file && !insideJail(file, ctx?.cwd ?? process.cwd(), allow)) {
				return { block: true, reason: "write/edit outside the role's directory is refused (soft jail)." };
			}
		}
		return undefined;
	});
}
