// Table helper for tests/test_pi_guard.py: reads a JSON list of commands on stdin, prints a JSON list of
// {brace, rm, pkill, lint} (lint is the reason or null) from aia-guard.ts. Needs node >= 22.18 (type stripping).
import { hasBraceInDoubleQuotes, hasBacktickInDoubleQuotes, rmRelative, pkillFull, lint } from "./aia-guard.ts";

let raw = "";
for await (const chunk of process.stdin) raw += chunk;
const cmds = JSON.parse(raw);
console.log(JSON.stringify(cmds.map((c) => ({
	brace: hasBraceInDoubleQuotes(c), backtick: hasBacktickInDoubleQuotes(c), rm: rmRelative(c), pkill: pkillFull(c), lint: lint(c),
}))));
