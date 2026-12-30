# gosu-mcp-core

Core plugin providing essential development workflow tools and integrations with the Gosu MCP server for Claude Code.

## Overview

The gosu-mcp-core plugin extends Claude Code with specialized AI agents, GitHub PR utilities, and git worktree management capabilities. It provides a comprehensive set of development workflow automation tools designed to enhance productivity and code quality.

## Features

- **3 Specialized AI Agents** for code review, test and lint execution, and dynamic prompt-driven tasks
- **GitHub PR Utilities** for automated review comment handling
- **Git Worktree Tools** for isolated development environments
- **Safety Hooks** to prevent dangerous operations
- **MCP Server Integration** providing GitHub API access and embedded workflows

## Installation

1. Add the Gosu marketplace to Claude Code:
```
/plugin marketplace add gosu-code/claude-plugin
```

2. Install the gosu-mcp-core plugin:
```
/plugin install gosu-mcp-core@gosu-code
```

3. Restart Claude Code

4. Install and configure the Gosu MCP server:
```
/gosu-mcp-core:install-gosu-model-context-protocol
```

## Prerequisites

- **Native gosu MCP binaries**: Bundled with the plugin and installed by the MCP setup command
- **GitHub CLI (`gh`)**: Required for GitHub authentication (`gh auth login`)
- **Python 3.x**: Required for skill scripts
- **Bash**: Required for shell scripts
- **unzip**: Required to extract the bundled native binaries during installation

## Components

### Agents

Specialized AI sub-agents that handle specific development tasks:

#### gosu-code-reviewer

Reviews Python, Go, TypeScript, Java, Kotlin, and Rust source code for best practices, code quality, and completeness.

**Usage:**
```
Review my TypeScript service class in src/services/user.service.ts for best practices
```

**When to use:**
- After implementing new functionality
- When reviewing test files
- To ensure code follows best practices and idioms

**Universal linter:** when the `list_lint_rules` MCP tool is available (it is when `~/.gosu/settings.json` has `"enable_universal_linter": true` and the provider's API key is set) and returns at least one enabled rule for a language of the files under review, the agent also scans those files with the `universal_lint` MCP tool, verifies the findings and includes the confirmed ones in its review. Supported languages: Go, TypeScript, Python, Java, Kotlin and Rust. The linter sends the code of these files to the configured provider (TypeSafe or Gemini). The agent may correct an existing rule when it causes wrong results (for example, make its description more precise) and reports every change. It never adds, removes or disables rules. The rules in `~/.gosu/rules.json` apply to all your projects; `.gosu/rules.json` and `.gosu/settings.json` in a project are merged over the files in `~/.gosu` and take precedence. API keys can be stored in `~/.gosu/.env` or in `.gosu/.env` of the project.

#### gosu-test-runner

Executes test scripts, test suites, integration tests, e2e tests and lint checks, then analyzes failed test cases and lint errors.

**Usage:**
```
Run the tests in test/integration and check if anything broke
```

**When to use:**
- After code changes to verify functionality
- When debugging failing tests or lint errors
- To get comprehensive test execution reports

#### dynamic

A flexible agent that adapts to various tasks based on user instructions and can use different system prompts dynamically.

**Usage:**
```
Use dynamic subagent with prompt ID "code-reviewer" to review the pkg/otel module
```

**When to use:**
- When explicitly instructed by the user
- For specialized tasks with specific prompt requirements

### Skills

Reusable capabilities that extend Claude Code's functionality:

#### github-pr-utils

Utility scripts for GitHub pull request review comment management, specifically for handling bot-generated review feedback.

**Features:**
- Fetch bot-authored review comments
- Reply to review threads programmatically
- Resolve conversations automatically
- Filter by resolution and outdated status
- Include diff context for comments

**Requirements:**
- `gh` CLI version 2.60+
- `jq` CLI version 1.6+
- GitHub CLI authentication

**Common Commands:**
```bash
# Fetch all bot comments
scripts/get_pr_bot_review_comments.sh owner repo 123

# Fetch unresolved comments
scripts/get_pr_bot_review_comments.sh \
  --exclude-resolved \
  owner repo 123

# Fetch comments with specific users
scripts/get_pr_bot_review_comments.sh \
  --include-github-user dependabot,renovate \
  owner repo 123

# Reply to a comment
scripts/reply_pr_review_comments_thread.sh \
  --body "Fixed in latest commit" \
  owner repo 2451122234

# Reply and resolve thread
scripts/reply_pr_review_comments_thread.sh \
  --body "Done!" \
  --thread-id PRRT_kwDODds1es5e2SRi \
  --resolve-thread \
  owner repo 2451122234
```

#### git-worktree

Utility tool to create new git worktrees with proper setup for development environments, including file synchronization and ownership management.

**Features:**
- Create new worktrees with auto-generated or custom branch names
- Carry over installed dependencies (node_modules, Python virtual environments, vendor) through soft links, no re-install needed
- Warn when the worktree's lockfile differs from the main workspace's
- Copy local files (.env, go.work)
- Seed Rust `target` directories so dependencies are not recompiled (`--cargo-target auto|copy|skip`)
- Symlink local settings
- Copy staged, modified, or untracked files
- Change worktree ownership for agent workflows
- Environment verification checks

**Requirements:**
- Python 3.x
- `git` CLI
- sudo/root access (if using --agent-user)

**Common Commands:**
```bash
# Create worktree from task prompt
python3 scripts/create_git_worktree.py feature add user auth \
  --copy-untracked

# Create with explicit branch
python3 scripts/create_git_worktree.py \
  --branch feat/fix-bug \
  --copy-modified

# Create for agent workflow
python3 scripts/create_git_worktree.py "apply fixes" \
  --agent-user vscode

# Use existing worktree directory
python3 scripts/create_git_worktree.py "implement feature" \
  --worktree /path/to/worktree
```

### Commands

#### install-gosu-model-context-protocol

Installs and configures the Gosu MCP server using bundled native binaries and GitHub CLI authentication.

**Usage:**
```
/gosu-mcp-core:install-gosu-model-context-protocol
```

**Process:**
1. Verifies GitHub CLI authentication status
2. Detects the local OS and CPU architecture
3. Installs the matching native binary to `~/.gosu/gosu-mcp-server`
4. Configures Claude Code integration
5. Verifies successful connection

**Requirements:**
- GitHub CLI authenticated (`gh auth login`)
- `unzip` installed

### Hooks

#### block_dangerous_tool_usages

A safety hook that runs before Read, Edit, MultiEdit, Write, and Bash tool executions to prevent dangerous operations.

**Triggered by:** PreToolUse and PermissionRequest events
**Purpose:** Protect against accidental file operations or command executions that could cause data loss or security issues

**Protected branches:** Force push (`--force`, `-f`, `--force-with-lease`) and branch deletion are blocked only on important branches: `main`, `master`, `trunk`, `dev`, `develop`, `development`, `staging`, `stage`, `uat`, `prod`, `production`, `release`, `stable`, and any `release/*` or `releases/*` branch. Other branches (e.g. feature branches) can be force-pushed and deleted. A force push that does not name a branch is checked against the current branch.

#### git-worktree (WorktreeCreate / WorktreeRemove)

Makes Claude Code use the `git-worktree` skill script whenever it needs a worktree (`claude --worktree`, or a subagent with `isolation: worktree`).

**Triggered by:** WorktreeCreate and WorktreeRemove events
**Command:** `skills/git-worktree/scripts/create_git_worktree.py --claude-hook`

**On WorktreeCreate:**
- Creates `worktree-agent-noN` next to the repository root (also when Claude's current directory is a subdirectory or another worktree)
- Creates a new `agent/<name>` branch from the current HEAD
- Copies staged files and known git-ignored files (`node_modules`, `.env`, `.venv`, Rust `target`, ...) into the worktree

**On WorktreeRemove:**
- Removes the worktree directory, including uncommitted changes in it
- Deletes the worktree's `agent/*` branch only when it has no commits of its own. A branch with commits that no other branch, remote branch or tag contains is kept
- Never removes the main worktree, a locked worktree, or a directory that is not a registered worktree

**Notes:**
- This hook replaces Claude Code's default worktree logic, so `.worktreeinclude` is not used
- Claude Code does not run plugin WorktreeCreate hooks when `--worktree` is combined with `--tmux`

## Usage Examples

### Example 1: Complete Code Review Workflow

```
1. "Implement the UserService class in src/services/user.service.py"
   [Claude implements the code]

2. "Now review the implementation for best practices"
   [gosu-code-reviewer agent automatically activates and reviews]

3. [Apply suggested improvements]

4. "Run the tests to verify everything works"
   [gosu-test-runner agent executes tests and reports results]
```

### Example 2: GitHub PR Review Automation

```bash
# Get all unresolved bot feedback
scripts/get_pr_bot_review_comments.sh \
  --exclude-resolved \
  --exclude-outdated \
  gosu-code gosu-mcp-server 123 > bot_comments.json

# Process each comment
cat bot_comments.json | jq -r '.[].comment.databaseId' | while read id; do
  scripts/reply_pr_review_comments_thread.sh \
    --body "Addressed in commit abc123" \
    gosu-code gosu-mcp-server "$id"
done
```

### Example 3: Isolated Feature Development

```bash
# Create isolated environment for new feature
python3 scripts/create_git_worktree.py feature add payment integration \
  --copy-untracked

# Verify worktree setup
cd ../worktree-agent-no1
git status
go mod verify  # for Go projects
npm list       # for Node.js projects
cargo check --workspace --locked  # for Rust projects
```

## Troubleshooting

### MCP Server Connection Issues

**Problem:** MCP server not connecting after installation

**Solutions:**
1. Check GitHub authentication: `gh auth status`
2. Verify MCP server status: `claude mcp list`
3. Restart Claude Code
4. Try manual run: `GITHUB_PERSONAL_ACCESS_TOKEN=$(gh auth token) ~/.gosu/gosu-mcp-server stdio`

**Problem:** GitHub tools fail with an authentication error after some hours

`gh` replaces its token every few hours, and the server reads it only when it starts. Reconnect `gosu` with `/mcp`, or restart Claude Code. If that does not help, the server was registered by a version before 1.0.49, which stored a fixed token: run `/gosu-mcp-core:install-gosu-model-context-protocol --update` once.

### MacOS Security Restrictions

**Problem:** MacOS blocks the server from running due to quarantine or codesign issues ("killed" error)

**Solutions:**
Run the following commands to ensure the binary is allowed to run on Mac:
```bash
xattr -d com.apple.quarantine ~/.gosu/gosu-mcp-server
codesign --force --deep --sign - ~/.gosu/gosu-mcp-server
```

### Agent Not Activating

**Problem:** Specialized agents don't respond to requests

**Solutions:**
1. Ensure MCP server is connected (see above)
2. Restart Claude Code after plugin installation
3. Try explicit agent invocation in your request
4. Check if your request matches the agent's use cases

### Script Permission Errors

**Problem:** Python or bash scripts fail with permission denied

**Solutions:**
1. Make scripts executable: `chmod +x scripts/*.py scripts/*.sh`
2. Use explicit Python interpreter: `python3 scripts/create_git_worktree.py`
3. Check file ownership and permissions

### GitHub PR Utils Authentication

**Problem:** PR utils scripts fail with authentication errors

**Solutions:**
1. Login to GitHub CLI: `gh auth login`
2. Verify authentication: `gh auth status`
3. Check token scopes include repo access
4. Ensure you have write access to the repository

### Git Worktree Creation Failures

**Problem:** Worktree creation fails or produces errors

**Solutions:**
1. Verify you're in a git repository
2. Check target directory doesn't already exist
3. Ensure branch name is valid (no special characters)
4. Try without `--agent-user` flag first
5. Don't attempt more than 3 times - ask user for manual creation

## License

Licensed under AGPL-3.0. See the LICENSE file for details.
