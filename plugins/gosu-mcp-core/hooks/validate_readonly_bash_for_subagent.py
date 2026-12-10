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
"""
Claude Code Hook: Validate Read-Only Bash Commands For Review Subagents

PreToolUse hook for the Bash tool. It only acts when the hook fires inside one of
the subagents listed in READONLY_AGENTS (for example `gosu-mcp-core:gosu-code-reviewer`).
For every other agent and for the main session it exits 0 with no output, so the
normal permission flow applies.

Why a plugin hook and not agent frontmatter: Claude Code ignores the `hooks`
frontmatter field for plugin subagents. Plugin authors must ship hooks in
`hooks/hooks.json`, which fire for the whole session; this script uses the
`agent_type` field of the hook input to scope the rule to the reviewer.

Rules (allow-list):
- Each command in a pipeline / list (`|`, `&&`, `||`, `;`, newline) must be on
  the read-only allow-list (git read commands, grep/rg/find/ls/cat/... ).
- Build, compile, lint, format, test and run commands (go test, make, npm, pytest,
  tsc, eslint, golangci-lint, ...) are denied with a dedicated message.
- Output redirection to files (`>`, `>>`) is denied; `>/dev/null` and `2>&1` are allowed.
- Command substitution (`$(...)`, backticks) and `bash -c`/`eval` are denied because
  they hide the real command.

Denials use PreToolUse JSON output: permissionDecision "deny" + reason, exit 0.
"""

import json
import os
import re
import shlex
import sys

# agent_type values this hook applies to. Plugin subagents report the
# plugin-scoped name; the bare name covers a copy in .claude/agents/.
READONLY_AGENTS = {
    "gosu-mcp-core:gosu-code-reviewer",
    "gosu-code-reviewer",
}

# Commands that only read files or print information.
READONLY_COMMANDS = {
    "cat", "head", "tail", "less", "more", "wc", "cut", "tr", "uniq", "nl", "column",
    "fold", "comm", "diff", "cmp", "grep", "egrep", "fgrep", "rg", "ag", "ls", "tree",
    "file", "stat", "du", "df", "pwd", "cd", "echo", "printf", "which", "type",
    "basename", "dirname", "realpath", "readlink", "date", "true", "false", "test", "[",
    "jq", "yq", "strings", "xxd", "od", "hexdump", "md5", "md5sum", "shasum",
    "sha256sum", "base64", "whoami", "uname", "env", "printenv",
}

# Commands checked with their own argument rules.
CHECKED_COMMANDS = {"git", "find", "sed", "sort", "awk", "gh", "go", "xargs", "command"}

# Build / compile / lint / format / test / run tools. Denied with a dedicated message.
BUILD_TEST_COMMANDS = {
    "make", "gmake", "cmake", "ninja", "bazel", "bazelisk", "just", "task",
    "npm", "npx", "yarn", "pnpm", "pnpx", "bun", "bunx", "deno", "node", "tsx", "ts-node",
    "tsc", "jest", "vitest", "mocha", "ava", "playwright", "cypress",
    "eslint", "prettier", "biome", "oxlint", "stylelint",
    "python", "python3", "pip", "pip3", "pipx", "uv", "uvx", "poetry", "pdm", "hatch",
    "pytest", "py.test", "tox", "nox", "coverage", "ruff", "black", "isort", "flake8",
    "mypy", "pyright", "pylint", "bandit",
    "golangci-lint", "gofmt", "goimports", "gofumpt", "staticcheck", "govulncheck",
    "revive", "gotestsum", "ginkgo", "dlv",
    "cargo", "rustc", "clippy-driver", "rustfmt",
    "mvn", "mvnw", "gradle", "gradlew", "javac", "java", "kotlinc", "sbt", "dotnet", "msbuild",
    "gcc", "g++", "cc", "clang", "clang++", "ld", "swift", "swiftc", "xcodebuild",
    "ruby", "bundle", "rake", "rspec", "rubocop", "php", "composer", "phpunit",
    "docker", "docker-compose", "podman", "kubectl", "terraform", "shellcheck",
}

# Read-only go subcommands (everything else, e.g. build/test/vet/run, is denied).
GO_READONLY = {"doc", "version", "env", "help"}

# Read-only git subcommands that need no extra argument checks.
GIT_READONLY = {
    "status", "diff", "log", "show", "blame", "annotate", "shortlog", "describe",
    "rev-parse", "rev-list", "ls-files", "ls-tree", "ls-remote", "cat-file", "grep",
    "merge-base", "name-rev", "whatchanged", "show-ref", "show-branch", "range-diff",
    "for-each-ref", "count-objects", "check-ignore", "check-attr", "var", "help", "version",
}
GIT_GLOBAL_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
GIT_BRANCH_WRITE_FLAGS = {
    "-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy", "-f", "--force",
    "-u", "--set-upstream-to", "--unset-upstream", "--edit-description", "--track",
    "--no-track", "-t",
}
GIT_BRANCH_LIST_FLAGS = {
    "-l", "--list", "-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose",
    "--show-current", "--contains", "--no-contains", "--merged", "--no-merged",
    "--points-at", "--format", "--sort", "--column", "--no-column", "--color", "--no-color",
}

FIND_WRITE_FLAGS = {
    "-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls",
}
GH_READONLY = {
    "pr": {"view", "diff", "list", "status", "checks"},
    "issue": {"view", "list", "status"},
    "repo": {"view", "list"},
    "run": {"view", "list"},
    "release": {"view", "list"},
    "search": None,  # any search subcommand
    "status": None,
    "auth": {"status"},
}
GH_API_WRITE_FLAGS = {"-f", "-F", "--field", "--raw-field", "--input"}
XARGS_OPTS_WITH_VALUE = {"-I", "-n", "-P", "-L", "-d", "-s", "-E", "-a", "--max-args",
                         "--max-procs", "--delimiter", "--arg-file", "--replace"}

SEPARATORS = {"|", "||", "&&", ";", "&", "(", ")", "|&", ";;"}
SAFE_REDIRECT_TARGETS = {"/dev/null", "/dev/stdout", "/dev/stderr"}

BUILD_TEST_MESSAGE = (
    "Blocked: `{cmd}` is a build/compile/lint/test/run command. gosu-code-reviewer does a "
    "static review only. Do not run it; report the finding with a confidence score and name "
    "the exact command the author should run to confirm it."
)
READONLY_MESSAGE = (
    "Blocked: gosu-code-reviewer may only run read-only Bash commands (read-only git, "
    "grep/rg/find/ls/cat and similar). Reason: {reason}"
)


class Blocked(Exception):
    """Raised when a command is not allowed. `build` marks build/lint/test commands."""

    def __init__(self, reason, build=False):
        super().__init__(reason)
        self.reason = reason
        self.build = build


def tokenize(command):
    """Split a shell command into words and operator tokens."""
    lexer = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def is_operator(token):
    return bool(token) and all(ch in "();<>|&" for ch in token)


def split_segments(tokens):
    """Split tokens into simple commands. Validates redirections on the way."""
    segments, current = [], []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in SEPARATORS:
            if current:
                segments.append(current)
            current = []
        elif is_operator(tok) and ">" in tok:
            target = tokens[i + 1] if i + 1 < len(tokens) else ""
            if tok in (">&", "&>") and target in ("1", "2"):
                pass
            elif target not in SAFE_REDIRECT_TARGETS:
                raise Blocked(f"output redirection `{tok} {target}` writes a file")
            # drop a file-descriptor number written right before the operator (e.g. 2>)
            if current and current[-1].isdigit():
                current.pop()
            i += 1
        elif is_operator(tok) and "<" in tok:
            if tok.startswith("<<"):
                raise Blocked("here-documents are not allowed")
            i += 1  # input redirection: skip the source file
        elif is_operator(tok):
            raise Blocked(f"unsupported shell operator `{tok}`")
        else:
            current.append(tok)
        i += 1
    if current:
        segments.append(current)
    return segments


def strip_env_assignments(words):
    i = 0
    while i < len(words) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[i]):
        i += 1
    return words[i:]


def check_git(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GIT_GLOBAL_OPTS_WITH_VALUE else 1
    if i >= len(args):
        return
    sub, rest = args[i], args[i + 1:]
    if sub in GIT_READONLY:
        if any(a == "--output" or a.startswith("--output=") for a in rest):
            raise Blocked(f"`git {sub} --output` writes a file")
        if sub == "grep" and any(a in ("-O", "--open-files-in-pager") or a.startswith("-O")
                                 for a in rest):
            raise Blocked("`git grep -O` runs a pager program")
        return
    if sub == "branch":
        if any(a in GIT_BRANCH_WRITE_FLAGS or a.split("=")[0] in GIT_BRANCH_WRITE_FLAGS
               for a in rest):
            raise Blocked("`git branch` with a write flag changes branches")
        has_list_flag = any(a.split("=")[0] in GIT_BRANCH_LIST_FLAGS for a in rest)
        if any(not a.startswith("-") for a in rest) and not has_list_flag:
            raise Blocked("`git branch <name>` creates a branch")
        return
    if sub == "tag":
        if rest and not any(a in ("-l", "--list", "-n") or a.startswith("--contains")
                            or a.startswith("--points-at") for a in rest):
            raise Blocked("`git tag` with arguments creates or deletes tags")
        return
    if sub == "remote":
        if rest and rest[0] not in ("-v", "--verbose", "show", "get-url"):
            raise Blocked(f"`git remote {rest[0]}` changes remotes")
        return
    if sub == "config":
        if not any(a in ("--get", "--get-all", "--get-regexp", "--list", "-l") for a in rest):
            raise Blocked("only `git config --get/--list` is allowed")
        return
    if sub in ("stash", "worktree", "reflog", "notes", "submodule"):
        allowed = {"stash": {"list", "show"}, "worktree": {"list"},
                   "reflog": {"show"}, "notes": {"list", "show"},
                   "submodule": {"status", "summary"}}[sub]
        if not rest:
            if sub == "stash":
                raise Blocked("`git stash` without `list`/`show` changes the working tree")
            return
        if rest[0] not in allowed and not (sub == "reflog" and rest[0].startswith("-")):
            raise Blocked(f"`git {sub} {rest[0]}` is not read-only")
        return
    raise Blocked(f"`git {sub}` is not a read-only git command")


def check_gh(args):
    if not args:
        return
    group = args[0]
    if group == "api":
        if any(a in GH_API_WRITE_FLAGS or a.split("=")[0] in GH_API_WRITE_FLAGS for a in args):
            raise Blocked("`gh api` with fields sends a write request")
        for j, a in enumerate(args):
            method = None
            if a in ("-X", "--method") and j + 1 < len(args):
                method = args[j + 1]
            elif a.startswith("--method=") or (a.startswith("-X") and len(a) > 2):
                method = a.split("=", 1)[1] if "=" in a else a[2:]
            if method and method.upper() != "GET":
                raise Blocked(f"`gh api -X {method}` is a write request")
        if any("graphql" == a for a in args):
            raise Blocked("`gh api graphql` can run mutations")
        return
    if group not in GH_READONLY:
        raise Blocked(f"`gh {group}` is not on the read-only gh list")
    allowed = GH_READONLY[group]
    if allowed is not None and (len(args) < 2 or args[1] not in allowed):
        sub = args[1] if len(args) > 1 else ""
        raise Blocked(f"`gh {group} {sub}` is not read-only")


def check_segment(words):
    words = strip_env_assignments(words)
    if not words:
        return
    cmd, args = words[0], words[1:]
    name = os.path.basename(cmd)

    if "/" in cmd and name not in READONLY_COMMANDS and name not in CHECKED_COMMANDS:
        if name in BUILD_TEST_COMMANDS or re.search(r"(test|build|lint|compile|check)", name):
            raise Blocked(name, build=True)
        raise Blocked(f"running scripts or binaries (`{cmd}`) is not allowed")

    if name in BUILD_TEST_COMMANDS:
        raise Blocked(" ".join(words[:2]), build=True)

    if name in READONLY_COMMANDS:
        if name in ("env", "printenv") and args and not all("=" in a or a.startswith("-")
                                                             for a in args):
            raise Blocked("`env <command>` runs another command")
        if name == "rg" and any(a == "--pre" or a.startswith("--pre=") for a in args):
            raise Blocked("`rg --pre` runs a preprocessor command")
        if name == "tree" and "-o" in args:
            raise Blocked("`tree -o` writes a file")
        if name == "yq" and any(a in ("-i", "--inplace") for a in args):
            raise Blocked("`yq -i` edits files in place")
        return

    if name == "git":
        return check_git(args)
    if name == "gh":
        return check_gh(args)
    if name == "go":
        if not args or args[0] not in GO_READONLY:
            raise Blocked(" ".join(words[:2]), build=True)
        if args[0] == "env" and "-w" in args:
            raise Blocked("`go env -w` changes go settings")
        return
    if name == "find":
        bad = [a for a in args if a in FIND_WRITE_FLAGS]
        if bad:
            raise Blocked(f"`find {bad[0]}` runs commands or writes/deletes files")
        return
    if name == "sed":
        for a in args:
            if a == "--in-place" or a.startswith("--in-place=") or (
                a.startswith("-") and not a.startswith("--") and "i" in a[1:]
            ):
                raise Blocked("`sed -i` edits files in place")
        return
    if name == "sort":
        if any(a == "-o" or a.startswith("--output") or (a.startswith("-o") and len(a) > 2)
               for a in args):
            raise Blocked("`sort -o` writes a file")
        return
    if name == "awk":
        program = " ".join(args)
        if re.search(r"system\s*\(|\|\s*getline|print[f]?[^;{}]*>\s*\"", program):
            raise Blocked("awk program runs commands or writes files")
        return
    if name in ("xargs", "command"):
        i = 0
        while i < len(args) and args[i].startswith("-"):
            opt = args[i]
            i += 2 if (name == "xargs" and opt in XARGS_OPTS_WITH_VALUE) else 1
        if name == "command" and args[:1] in (["-v"], ["-V"]):
            return
        return check_segment(args[i:]) if i < len(args) else None

    raise Blocked(f"`{name}` is not on the read-only command list")


def validate_command(command):
    """Return None when the command is read-only, else raise Blocked."""
    if "$(" in command or "`" in command:
        raise Blocked("command substitution (`$(...)` or backticks) is not allowed")
    # eval/exec/source/bash -c/sudo are not on any list, so check_segment blocks them.
    try:
        tokens = tokenize(command)
    except ValueError as exc:
        raise Blocked(f"cannot parse command ({exc})")
    for segment in split_segments(tokens):
        check_segment(segment)


def deny(reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))


def main():
    try:
        data = json.load(sys.stdin)
    except (ValueError, OSError):
        sys.exit(0)  # not our input; never break other agents

    if data.get("agent_type") not in READONLY_AGENTS:
        sys.exit(0)
    if data.get("tool_name") != "Bash":
        sys.exit(0)

    command = (data.get("tool_input") or {}).get("command") or ""
    if not command.strip():
        sys.exit(0)

    try:
        validate_command(command)
    except Blocked as blocked:
        if blocked.build:
            deny(BUILD_TEST_MESSAGE.format(cmd=blocked.reason))
        else:
            deny(READONLY_MESSAGE.format(reason=blocked.reason))
    sys.exit(0)


if __name__ == "__main__":
    main()
