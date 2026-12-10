#!/usr/bin/env python3
# ------------------- LICENSE -------------------
# Copyright (C) 2025 gosu-code 0xgosu@gmail.com

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.

# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.

# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

# Source: http://opensource.org/licenses/AGPL-3.0
# ------------------- LICENSE -------------------
"""Unit tests for plugins/gosu-mcp-core/hooks/validate_readonly_bash_for_subagent.py"""

import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
HOOK = os.path.join(ROOT, "plugins", "gosu-mcp-core", "hooks", "validate_readonly_bash_for_subagent.py")
REVIEWER = "gosu-mcp-core:gosu-code-reviewer"


def run_hook(command, agent_type=REVIEWER, tool_name="Bash"):
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool_name,
               "tool_input": {"command": command}}
    if agent_type is not None:
        payload["agent_type"] = agent_type
    proc = subprocess.run([sys.executable, HOOK], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=10)
    return proc.returncode, proc.stdout.strip()


def decision(command, **kwargs):
    code, out = run_hook(command, **kwargs)
    assert code == 0, f"hook exited {code}"
    if not out:
        return None, ""
    spec = json.loads(out)["hookSpecificOutput"]
    return spec["permissionDecision"], spec.get("permissionDecisionReason", "")


ALLOWED = [
    "git status",
    "git diff main...HEAD -- pkg/foo.go",
    "git --no-pager log --oneline -20",
    "git -C sub show HEAD:README.md",
    "git branch --show-current",
    "git branch -a",
    "git config --get remote.origin.url",
    "git stash list",
    "grep -rn 'func Foo' pkg/ | head -20",
    "rg -n TODO --type go 2>/dev/null",
    "find . -name '*.go' -not -path './vendor/*'",
    "ls -la && cat go.mod",
    "wc -l pkg/*.go | sort -n | tail -5",
    "sed -n '1,40p' main.go",
    "awk '{print $1}' file.txt",
    "cd pkg && git diff",
    "git log -p -- a.go 2>&1 | head -100",
    "gh pr view 12 --json title,body",
    "gh pr diff 12",
    "gh api repos/o/r/pulls/12/comments",
    "find . -name '*.py' | xargs grep -n import",
    "go doc fmt.Println",
    "jq '.name' package.json",
]

BUILD_TEST = [
    "go test ./...",
    "go build ./cmd/app",
    "go vet ./...",
    "make test",
    "make lint",
    "npm test",
    "npm run build",
    "npx tsc --noEmit",
    "yarn lint",
    "pytest -q tests/",
    "python -m pytest",
    "python3 -m py_compile a.py",
    "golangci-lint run",
    "gofmt -l .",
    "eslint src/",
    "ruff check .",
    "mypy src",
    "tsc -p .",
    "cargo build",
    "./gradlew test",
    "git status && go test ./pkg/...",
    "cd web && npm run lint",
]

DENIED = [
    "rm -rf build",
    "git commit -m x",
    "git push origin main",
    "git checkout -b feature",
    "git branch new-branch",
    "git branch -D old",
    "git stash",
    "git reset --hard",
    "git diff --output=out.patch",
    "echo hi > file.txt",
    "cat a >> b",
    "sed -i 's/a/b/' file.go",
    "find . -name '*.tmp' -delete",
    "find . -exec rm {} \\;",
    "touch new.txt",
    "mkdir out",
    "cp a b",
    "tee out.txt",
    "echo $(rm -rf x)",
    "echo `whoami`",
    "bash -c 'ls'",
    "sh script.sh",
    "eval ls",
    "sudo ls",
    "./scripts/deploy.sh",
    "curl -X POST https://example.com",
    "gh pr merge 12",
    "gh pr comment 12 -b hi",
    "gh api -X POST repos/o/r/issues",
    "gh api repos/o/r/issues -f title=x",
    "find . | xargs rm",
    "sort -o out.txt in.txt",
    "awk '{system(\"rm x\")}' f",
    "cat <<EOF > f",
]


class TestValidateReadonlyBash(unittest.TestCase):
    def test_allowed_commands(self):
        for cmd in ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertEqual(decision(cmd)[0], None)

    def test_build_test_commands_denied(self):
        for cmd in BUILD_TEST:
            with self.subTest(cmd=cmd):
                verdict, reason = decision(cmd)
                self.assertEqual(verdict, "deny")
                self.assertIn("build/compile/lint/test/run", reason)

    def test_write_commands_denied(self):
        for cmd in DENIED:
            with self.subTest(cmd=cmd):
                self.assertEqual(decision(cmd)[0], "deny")

    def test_other_agents_not_affected(self):
        for agent in (None, "Explore", "gosu-mcp-core:gosu-test-runner"):
            with self.subTest(agent=agent):
                self.assertEqual(decision("go test ./...", agent_type=agent)[0], None)

    def test_bare_agent_name_enforced(self):
        self.assertEqual(decision("make build", agent_type="gosu-code-reviewer")[0], "deny")

    def test_non_bash_tool_ignored(self):
        self.assertEqual(decision("rm -rf x", tool_name="Read")[0], None)

    def test_invalid_json_input_is_ignored(self):
        proc = subprocess.run([sys.executable, HOOK], input="not json",
                              capture_output=True, text=True, timeout=10)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
