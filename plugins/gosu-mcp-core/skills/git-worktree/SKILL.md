---
name: git-worktree
description: Utility tool to create new git worktrees with proper setup for development environments. Automates creation, copying, symlinking, and ownership management for smooth developer onboarding or isolated task/feature work.
---
# git-worktree

This skill provides tools for creating and managing Git worktrees, handling both the setup of a clean environment and synchronization of relevant files (including gitignored or untracked files). The main entrypoint is the Python script `scripts/create_git_worktree.py`.

## Key Features
- Create a new git worktree, or initialize a worktree at a target location
- Generate or customize branch names from task prompts
- Copy over selected git-ignored files and directories (e.g., node_modules, .env, .venv, vendor, etc.)
- Seed Rust `target` directories so the worktree does not recompile every dependency
- Create symbolic links for local settings (e.g., .claude/settings.local.json)
- Optionally copy staged, modified, or untracked files into the new worktree
- Change the worktree directory owner (if needed, e.g., for VSCode agents)
- Run environment-specific checks to verify the new worktree's integrity (git, go, npm, cargo, etc.)

## Requirements
- Python 3.x
- `git` CLI
- sudo/root access for chown (if using --agent-user)

## Usage

```bash
python3 scripts/create_git_worktree.py [prompt words ...] [--branch BRANCH | --worktree WORKTREE_DIR] [--base-branch BASE_BRANCH] [--agent-user USER] [--no-copy-staged] [--copy-modified] [--copy-untracked] [--cargo-target {auto,copy,skip}] [--worktree-parent-dir DIR] [--verbose]
```

### Main Arguments
- `prompt` (positional, optional): Task description, used to generate the branch name (e.g., "fix login bug in auth module").
### Named Arguments (optional)
- `--branch`: Branch name for new worktree (overrides prompt-based naming)
- `--base-branch`: Base branch to create the new worktree from (local or remote). If not specified, worktree is created from current HEAD. Examples: `develop`, `origin/main`, `release-1.0`
- `--worktree`: Use an _existing_ worktree directory path instead of creating a new one
- `--agent-user`: The OS user to set as owner of new worktree dir (for agent that run with a separate OS user)
- `--no-copy-staged`: Prevents copying staged files into the new worktree (default = copy staged files)
- `--copy-modified`: Also copy modified-but-not-staged files
- `--copy-untracked`: Also copy untracked files
- `--cargo-target`: How to seed Rust `target` directories (default = `auto`)
  - `auto`: copy-on-write clone where the filesystem supports it, otherwise a real copy if it is at most 2 GiB
  - `copy`: same as `auto`, without the size limit
  - `skip`: start with an empty `target`
- `--worktree-parent-dir`: The parent dir in which to place the new worktree dir
- `--verbose`, `-v`: Enable debug/verbose logging

### Example Usages

```bash
# Create a new worktree with a branch name based on the prompt
python3 scripts/create_git_worktree.py feature add user auth --agent-user vscode --copy-untracked

# Create with explicit branch and copy all types of files
python3 scripts/create_git_worktree.py --branch feat/apply-fixes --copy-modified --copy-untracked

# Create worktree from a different base branch
python3 scripts/create_git_worktree.py implement new API --branch feature/new-api --base-branch develop

# Create worktree from remote branch
python3 scripts/create_git_worktree.py hotfix critical bug --branch hotfix/security-patch --base-branch origin/release-1.0

# Rust project with a very large target dir: copy it anyway
python3 scripts/create_git_worktree.py refactor parser --cargo-target copy

# Use an existing worktree dir created earlier
python3 scripts/create_git_worktree.py "apply patch" --worktree /workspaces/worktree-agent-no1

```

### Claude Code Hook Mode

The plugin registers this script as the `WorktreeCreate` and `WorktreeRemove` hook (see `hooks/hooks.json`). You do not need to call this mode yourself.

```bash
python3 scripts/create_git_worktree.py --claude-hook < hook_payload.json
```

- `--claude-hook`: Read the hook JSON payload from stdin. All other arguments are ignored.
- `WorktreeCreate`: creates the worktree next to the repository root of the payload `cwd` and prints the absolute worktree path as the only stdout line. Logs go to stderr.
- `WorktreeRemove`: removes the worktree at the payload `worktree_path` (uncommitted changes included). Its `agent/*` branch is deleted only when it has no commits of its own; otherwise the branch is kept.
- The main worktree, locked worktrees and directories that are not registered worktrees are never removed.
- Exit code is 1 on any failure.

### Troubleshooting

- If failed to create git worktree, try to invoke the script again with different arguments based on the error message you see.
- Do not attempt more than 3 times; if it still fails after 3 attempts, STOP and ask the user to create git worktree manually. (use `AskUserQuestion` tool)

## Worktree Verification

- Always verify the new worktree exist by run `git worktree list` to ensure the worktree is actually created (regardless of whether the script output say success or not)
- Run `git status` inside the new worktree to check for active branch is correctly set to [branch_name].

### Additional Verification
- Verify worktree is setup properly by run the following bash command in the worktree directory based on the tech-stack of the current project:
  - `go mod verify` if this is a Go project to ensure all dependencies are downloaded and valid.
  - `go work sync` if this Go project is setup as a Go workspace with `go.work` file.
  - `npm list` if this is a Node.js project to ensure all dependencies are installed.
  - `pnpm dedupe --check` if this this Node.js project is using `pnpm`
  - `python -m pip freeze -r requirements.txt` if this is a Python project contain a requirements file.
  - `uv tree` if this Python project  is using `uv`

  - `cargo fetch --locked` then `cargo check --workspace --locked` if this is a Rust project, run in the directory that contains `Cargo.toml`. Expect the workspace's own crates to be rebuilt; dependencies should be reused. Omit `--locked` if the project has no `Cargo.lock`.

## Rust Projects

Cargo projects are detected at the repo root and in subdirectories.

- `target/` is cloned or copied, never symlinked or hard-linked: cargo rewrites files in it in place, so sharing would affect builds in the main workspace. Without copy-on-write support, `incremental/` caches are left out.
- `target/` is not seeded when: a cargo build is running in it, it is over the 2 GiB limit of `auto`, `--cargo-target skip` or `--worktree` is used, `CARGO_TARGET_DIR` or `CARGO_BUILD_TARGET_DIR` is set, or the worktree has no matching `Cargo.toml`. The log states the reason.
- Cargo builds in the main workspace wait while `target/` is being copied.
- `build.target-dir` in `.cargo/config.toml` is not evaluated. Use `--cargo-target skip` if the project sets it.
- Do NOT share one `CARGO_TARGET_DIR` between worktrees: cargo compares modification times, so it can run code built from another worktree. Set a separate directory per worktree.
- Untracked or git-ignored `Cargo.lock`, `.cargo/config.toml` and `rust-toolchain(.toml)` files are brought over. They are independent copies, and a version that already exists in the worktree is kept.
- Staged, modified and untracked files are independent copies in Rust repos (never hard links), because `cargo fmt` rewrites files in place.
- After seeding, source files in the worktree get a new modification time so that cargo always rebuilds the workspace crates from the worktree's own sources.
- `path` dependencies that point outside the repo with a relative path resolve only if the worktree has the same parent directory as the repo (the default).
- If a seeded build fails with paths of the main workspace in the error (some build scripts store absolute paths), run `cargo clean` in the worktree and build again.
- PyO3/maturin projects: do NOT run `maturin develop` in the worktree while its `.venv` contains symlinks to the main workspace, as it would install into the main `.venv`. Create a separate virtual environment first.

## Notes
- The new worktree directory will be created in the parent directory specified by `--worktree-parent-dir` (default: cwd's parent directory) and have the name "worktree-agent-no1" (or "worktree-agent-no2" and so on to avoid directory name conflicts)
- The script materializes staged files and a known list of git-ignored files and directories (e.g., node_modules, .env, .venv, vendor, etc.) into the worktree to help fast setup the worktree for development.
- Dependency trees (`node_modules`, `.venv`, `vendor`) use the fastest available strategy, in order:
  1. `clonefile(2)` on macOS/APFS — clones the whole tree copy-on-write in one syscall; worktree edits never leak back to the main workspace.
  2. Per-package symlinks (e.g. Linux, where clone is unsupported) — each top-level package dir is symlinked to the main workspace (O(packages) instead of O(files)). Dot-entries like `.bin` and `.pnpm` are hard-linked instead, and `.cache` is skipped. Caveat: an in-place write inside a symlinked package (e.g. `pip uninstall` in `.venv`) reaches the main workspace — treat dep trees as read-mostly in the worktree.
  3. `cp -al` hard links, then a plain copy as final fallbacks.
- Shared tool caches (`.pnpm-store`, `.ruff_cache`, `.mypy_cache`) are symlinked to the main workspace.
- Symlinks are created for certain dev-local secrets/settings to avoid copying them into the worktree directory.
- Changing ownership requires appropriate system permissions.
