"""Exercise the deployed OMP event handlers with synthetic data only."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")


def test_agent_guard_blocks_shared_files_and_strips_private_tool_results():
    subprocess.run(
        ["bun", "-e", r"""
import assert from "node:assert/strict";
import install from "./blueprint/config/omp-secrets.ts";
const handlers = {};
install({on: (event, cb) => handlers[event] = cb});
for (const command of [
  "set -a; . ~/super.env; set +a", "source \"$HOME/super.env\"",
  "cat /home/test/super.env.bak-01", "env", "printenv", "set -o allexport; . .env",
  "cat ~/.config/crewship/credentials/imessage.env", "cat ~/.config/fleet-secrets.env",
]) assert.equal((await handlers.tool_call({toolName:"bash",input:{command}})).block, true);
for (const command of ["env LANG=C date", "git status", "cat README.md"])
  assert.ok(!(await handlers.tool_call({toolName:"bash",input:{command}}))?.block);
assert.equal((await handlers.tool_call({toolName:"read",input:{path:"~/super.env"}})).block, true);
const call = (text, details) => handlers.tool_result({toolName:"bash",content:[{type:"text",text}], details});
const ok = await call("ok",{exitCode:0,trace:{history:["UNRELATED_KEY=fixture"]}});
assert.deepEqual(ok.details,{exitCode:0});
for (const text of ["4242 4242 4242 4242", "4242-4242-4242-4242", "EXAMPLE_API_KEY=hidden-demo",
                    '{"name":"cvc","val":"123"}']) {
 const out = await call(text,{trace:{},echo:text});
 assert.ok(out.content[0].text.includes("REDACTED"));
 assert.ok(!JSON.stringify(out).includes(text));
 assert.deepEqual(out.details,{});
}
assert.ok(!(await call("Build 1234567890123456 completed",{}))?.content);
"""],
        cwd=ROOT,
        check=True,
    )
