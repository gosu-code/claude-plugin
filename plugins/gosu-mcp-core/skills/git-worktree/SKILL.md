---
name: git-worktree
description: Create a lightweight git worktree that is ready to use, with all installed dependencies (node_modules, Python virtual environments, vendor, Rust target) carried over through soft links, so nothing has to be re-installed. Use when a task or feature needs an isolated worktree.
---
# git-worktree

This skill provides tools for creating and managing Git worktrees, handling both the setup of a clean environment and synchronization of relevant files (including gitignored or untracked files). The main entrypoint is the Python script `scripts/create_git_worktree.py`.

## Dependencies Are Already Installed

Do NOT run `npm install`, `pnpm install`, `uv sync`, `pip install` or similar after creating a worktree. The dependencies of the main workspace are already available in it.

Install only when:
- the script logs `... may be outdated. Run ...` (the worktree's lockfile differs from the main workspace's): run the command it gives, or
- the dependency directory exists in the main workspace but not in the worktree (the log says `Failed to materialize ...` or `Skipping ...`), or
- your task adds, removes or upgrades a dependency.

Before installing Python packages, activate the worktree's own environment (`source .venv/bin/activate`). If the main workspace's environment is still active, pip, poetry and maturin install into that one.

Installing in the worktree replaces links and does not change the main workspace. Exception: install scripts that patch packages in place (e.g. `patch-package`) write through the links. In such projects run `rm -rf node_modules` in the worktree first; this removes only the links.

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
- PyO3/maturin projects: `maturin develop` in the worktree installs into the worktree's own `.venv`. Run it before relying on the extension module: a carried-over module was built from the main workspace's code.

## Notes
- The new worktree directory will be created in the parent directory specified by `--worktree-parent-dir` (default: cwd's parent directory) and have the name "worktree-agent-no1" (or "worktree-agent-no2" and so on to avoid directory name conflicts)
- The script materializes staged files and a known list of git-ignored files and directories (e.g., node_modules, .env, .venv, vendor, etc.) into the worktree to help fast setup the worktree for development.
- How dependencies are carried over (on macOS/APFS, `clonefile(2)` clones each tree copy-on-write instead):
  - `node_modules`: one soft link per package, also inside `@scope` directories. The `.pnpm`, `.bun` and `.store` package stores are hard-linked, other dot-directories and package manager state files are copied, and `.cache` is skipped. bun projects use hard links instead, because `bun add` can write through package links.
  - `vendor`: one soft link per top-level directory. For Composer, one per package, with real copies of `vendor/composer` and `vendor/bin`. Bundler's `vendor/bundle` is copied.
  - Python virtual environments (any name, detected by `pyvenv.cfg`): real directories with one soft link per file. Script shebangs, `activate` scripts and editable installs are rewritten to the worktree, so it imports its own source code. Git-ignored `.py` and `.so` files next to checked-out code (e.g. a generated `_version.py`) are copied for the same reason.
  - `.env`, `go.work` and `go.work.sum` are copied.
  - With `--worktree`, dependency directories that already exist in that worktree are kept.
- Never edit files inside a dependency directory in place (e.g. to debug a package): the edit goes through the soft link to the main workspace. Delete the link and copy the file or package first.
- The links point to the main workspace. If a package is upgraded or removed there, it changes or breaks in the worktree too; re-install in the worktree in that case.
- Shared tool caches (`.pnpm-store`, `.ruff_cache`, `.mypy_cache`) are real directories whose subdirectories are symlinked to the main workspace.
- Symlinks are created for certain dev-local secrets/settings to avoid copying them into the worktree directory.
- Changing ownership requires appropriate system permissions.
