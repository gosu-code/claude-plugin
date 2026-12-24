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
Git Worktree Creation Script
This script creates git worktrees with proper setup for development environments.
It handles file copying, symlink creation, and ownership management.
Usage:
    python3 create_git_worktree.py clean up todos comment --branch branch_name --agent-user vscode
    python3 create_git_worktree.py refactor API errors --worktree /workspaces/worktree-agent-no1 --agent-user vscode
"""

import argparse
import ctypes
import fcntl
import json
import os
import pwd
import shlex
import subprocess
import sys
import shutil
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote
import re

# Set up logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# libSystem handle for clonefile(2), resolved once at import (macOS only);
# None means unavailable. Eager init avoids a benign-but-untidy double-load
# race now that materialization runs on a thread pool.
_LIBSYSTEM = None
if sys.platform == 'darwin':
    try:
        _LIBSYSTEM = ctypes.CDLL('/usr/lib/libSystem.dylib', use_errno=True)
        _LIBSYSTEM.clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
        _LIBSYSTEM.clonefile.restype = ctypes.c_int
    except (OSError, AttributeError):
        _LIBSYSTEM = None


def _try_clonefile(src, dst):
    """Clone ``src`` to ``dst`` with a single clonefile(2) syscall (macOS/APFS).

    clonefile clones an entire directory hierarchy copy-on-write in one
    syscall. The kernel still walks the tree, but the CoW clone is
    dramatically cheaper than per-file link/copy from userspace. Unlike
    hard links, the clone is fully independent — in-place writes in the
    worktree never leak back to the main workspace.

    Returns True on success, False when unavailable (non-darwin, non-APFS,
    cross-volume, existing dst) so callers can fall through to slower
    strategies. ``dst`` must not exist and its parent must exist.
    """
    if _LIBSYSTEM is None:
        return False
    ret = _LIBSYSTEM.clonefile(os.fsencode(str(src)), os.fsencode(str(dst)), 0)
    if ret == 0:
        return True
    err = ctypes.get_errno()
    logger.debug(f"clonefile({src} -> {dst}) failed: {os.strerror(err)}")
    return False


def _parse_worktree_list(porcelain_output):
    """Parse ``git worktree list --porcelain`` output.

    Returns a list of dicts ``{'path': str, 'branch': str or None,
    'locked': bool}`` in git's order (the main worktree is always first).
    ``branch`` is the short branch name, or None for a detached HEAD. Unlike
    the default output, the porcelain format is safe for paths that contain
    spaces.
    """
    entries = []
    for line in porcelain_output.splitlines():
        if line.startswith('worktree '):
            entries.append({'path': line[len('worktree '):], 'branch': None, 'locked': False})
        elif not entries:
            continue
        elif line.startswith('branch '):
            ref = line[len('branch '):]
            prefix = 'refs/heads/'
            entries[-1]['branch'] = ref[len(prefix):] if ref.startswith(prefix) else ref
        elif line == 'locked' or line.startswith('locked '):
            entries[-1]['locked'] = True
    return entries


class GitWorktreeCreator:
    def __init__(self, args):
        self.args = args
        self.main_workspace = Path(args.cwd_override) if getattr(args, 'cwd_override', None) else Path.cwd()
        # Support a customizable worktree parent directory
        self.worktree_parent_dir = Path(args.worktree_parent_dir or '.')
        self.worktree_dir: Path = self.worktree_parent_dir / 'worktree'
        self.branch_name = "agent/default-branch-name"
        self.base_branch = args.base_branch if hasattr(args, 'base_branch') else None
        # (relative dependency dir, lockfiles) pairs carried into the worktree
        self._carried_dependencies = []
        # Relative paths of everything copy_git_ignored_files put in the worktree
        self._carried_paths = set()
        
    def run_command(self, cmd, cwd=None, check=True):
        """Execute a shell command and return the result."""
        try:
            result = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=cwd, check=check)
            logger.debug(f"Command: {cmd}")
            logger.debug(f"Output: {result.stdout}")
            if result.stderr:
                logger.warning(f"Stderr: {result.stderr}")
            return result
        except subprocess.CalledProcessError as e:
            logger.error(f"Command failed: {cmd}")
            logger.error(f"Error: {e.stderr}")
            raise
    
    def generate_branch_name(self, prompt):
        """Generate a short branch name based on the prompt."""
        # Extract meaningful words and create a branch name
        words = re.findall(r'\b[a-zA-Z]+\b', prompt.lower())
        # Take first few meaningful words
        meaningful_words = [w for w in words if len(w) > 2][:3]
        if not meaningful_words:
            meaningful_words = ['task']
        branch_name = f"agent/{'-'.join(meaningful_words)}"
        return branch_name
    
    def make_branch_unique(self, branch_name):
        """Make branch name unique by adding suffix if needed."""
        # Check if branch exists
        result = self.run_command(f"git branch --list {shlex.quote(branch_name)}", check=False)
        if result.returncode == 0 and branch_name in result.stdout:
            # Branch exists, add suffix
            counter = 1
            while True:
                new_name = f"{branch_name}-{counter}"
                result = self.run_command(f"git branch --list {shlex.quote(new_name)}", check=False)
                if result.returncode == 0 and new_name not in result.stdout:
                    return new_name
                counter += 1
        return branch_name

    def resolve_base_branch(self, base_branch_arg):
        """Resolve base branch reference and ensure it's available locally.

        Args:
            base_branch_arg: Base branch name, can be 'branch', 'origin/branch', or remote ref

        Returns:
            str: Resolved branch reference suitable for git worktree add

        Raises:
            Exception: If branch doesn't exist locally or remotely, or fetch fails
        """
        # Normalize input: strip 'origin/' prefix if provided
        base_branch = base_branch_arg.replace('origin/', '') if base_branch_arg.startswith('origin/') else base_branch_arg

        logger.info(f"Resolving base branch: {base_branch_arg} -> {base_branch}")

        # Check if branch exists locally
        result = self.run_command(f"git branch --list {shlex.quote(base_branch)}", cwd=self.main_workspace, check=False)
        if result.returncode == 0 and base_branch in result.stdout:
            logger.info(f"Base branch '{base_branch}' found locally")
            return base_branch

        # Check if branch exists on remote
        result = self.run_command(f"git branch -r --list {shlex.quote('origin/' + base_branch)}", cwd=self.main_workspace, check=False)
        if result.returncode == 0 and f"origin/{base_branch}" in result.stdout:
            logger.info(f"Base branch 'origin/{base_branch}' found on remote, fetching...")

            # Fetch the branch from remote
            try:
                self.run_command(f"git fetch origin {shlex.quote(base_branch)}", cwd=self.main_workspace)
                logger.info(f"Successfully fetched branch '{base_branch}' from remote")
                return f"origin/{base_branch}"
            except subprocess.CalledProcessError as e:
                raise Exception(f"Failed to fetch branch '{base_branch}' from remote: {e.stderr}")

        # Check if remote exists
        result = self.run_command("git remote", cwd=self.main_workspace, check=False)
        if result.returncode != 0 or 'origin' not in result.stdout:
            raise Exception(f"Base branch '{base_branch}' not found locally and no remote 'origin' configured")

        # Branch not found
        raise Exception(f"Base branch '{base_branch}' not found locally or on remote 'origin'")

    def find_unique_worktree_path(self, base_path):
        """Find a unique worktree path by incrementing the number."""
        # Parse the base path to extract the pattern
        path_obj = Path(base_path)
        base_name = path_obj.stem
        parent_dir = path_obj.parent
        
        # Extract number from base name (e.g., "worktree-agent-no1" -> 1)
        match = re.search(r'-no(\d+)$', base_name)
        if match:
            base_prefix = base_name[:match.start()]
            current_num = int(match.group(1))
        else:
            base_prefix = base_name
            current_num = 1
        
        # Check existing worktrees
        # --porcelain keeps paths that contain spaces intact
        result = self.run_command("git worktree list --porcelain", check=False)
        existing_paths = []
        if result.returncode == 0:
            existing_paths = [entry['path'] for entry in _parse_worktree_list(result.stdout)]
        
        # Find unique path
        while True:
            new_name = f"{base_prefix}-no{current_num}"
            new_path = parent_dir / new_name
            if str(new_path) not in existing_paths and not new_path.exists():
                return str(new_path)
            current_num += 1
    
    def create_worktree(self):
        """Create a new git worktree."""
        if self.args.worktree:
            # Use existing worktree directory
            self.worktree_dir = Path(self.args.worktree)
            logger.info(f"Using existing worktree directory: {self.worktree_dir}")
        else:
            # Create new worktree
            if self.args.branch:
                self.branch_name = self.args.branch
            else:
                # Generate branch name from prompt arguments
                prompt = ' '.join(self.args.prompt) if self.args.prompt else 'default task'
                self.branch_name = self.generate_branch_name(prompt)

            # Make branch name unique
            self.branch_name = self.make_branch_unique(self.branch_name)
            logger.info(f"Using branch name: {self.branch_name}")

            # Find unique worktree path (now using self.worktree_parent_dir)
            base_worktree_path = str(self.worktree_parent_dir / "worktree-agent-no1")
            worktree_dir = self.find_unique_worktree_path(base_worktree_path)
            if not worktree_dir:
                raise Exception("Failed to find a unique worktree path.")
            self.worktree_dir = Path(worktree_dir)
            logger.info(f"Creating worktree at: {self.worktree_dir}")

            # Resolve base branch if provided
            base_ref = None
            if self.base_branch:
                base_ref = self.resolve_base_branch(self.base_branch)
                logger.info(f"Using base branch: {base_ref}")

            # Create the worktree
            # Quote every value: paths and branch names may contain spaces
            # or shell metacharacters.
            cmd = (
                f"git worktree add -b {shlex.quote(self.branch_name)} "
                f"{shlex.quote(str(self.worktree_dir))}"
            )
            if base_ref:
                cmd += f" {shlex.quote(base_ref)}"
            self.run_command(cmd, cwd=self.main_workspace)

            # Verify creation
            result = self.run_command("git worktree list", cwd=self.main_workspace)
            if str(self.worktree_dir) not in result.stdout:
                raise Exception(f"Failed to create worktree at {self.worktree_dir}")

            logger.info(f"Successfully created worktree with branch {self.branch_name}")
    
    def _link_or_copy_file(self, src, dst):
        """Clone or hard-link a file from src to dst; fall back to copy2.

        Tries clonefile first on macOS (one CoW syscall, fully independent
        copy), then a hard link (same inode, no content duplication), then a
        real copy if src/dst are on different filesystems or the OS rejects
        the link (e.g., cross-device, permission).
        """
        if _try_clonefile(src, dst):
            return 'cloned'
        if self._is_cargo_local_file(Path(src)):
            shutil.copy2(src, dst)
            return 'copied'
        try:
            os.link(src, dst)
            return 'linked'
        except OSError:
            shutil.copy2(src, dst)
            return 'copied'

    @staticmethod
    def _clear_dst(dst):
        """Remove ``dst`` whether it's a symlink (broken or not), file, or dir.

        Idempotency helper used before materializing into ``dst``. ``Path.exists()``
        returns False for broken symlinks, so we always test ``is_symlink()`` too.
        """
        if dst.is_symlink() or dst.is_file():
            dst.unlink()
        elif dst.exists():
            shutil.rmtree(dst)

    def _link_tree(self, src_dir, dst_dir, symlink_children_ok=False):
        """Materialize src_dir at dst_dir via the fastest available strategy.

        Ladder:
          1. clonefile — macOS/APFS clones the whole tree CoW in one syscall.
          2. per-package symlinks (``symlink_children_ok`` only) — O(packages)
             instead of O(files); see ``_symlink_children``.
          3. ``cp -al`` — C-implemented hard-link farm, much faster than
             Python's ``shutil.copytree`` for trees with hundreds of
             thousands of files. Both GNU and BSD cp accept -a and -l.
          4. ``shutil.copytree(copy_function=os.link)``.
          5. plain recursive copy (e.g., cross-device where links fail).

        ``symlink_children_ok`` must stay False for user code (staged /
        modified / untracked trees): an in-place edit through a symlink
        would mutate the main workspace. It is enabled only for dependency
        trees, which worktree agents treat as read-mostly.
        """
        self._clear_dst(dst_dir)
        if _try_clonefile(src_dir, dst_dir):
            return 'cloned'

        if symlink_children_ok:
            try:
                return self._symlink_children(src_dir, dst_dir)
            except OSError as e:
                logger.debug(f"symlink-children failed for {src_dir}: {e}; falling back")
                self._clear_dst(dst_dir)

        if os.name == 'posix' and shutil.which('cp'):
            result = subprocess.run(
                ['cp', '-al', str(src_dir), str(dst_dir)],
                capture_output=True, text=True,
            )
            if result.returncode == 0:
                return 'linked'
            logger.debug(f"cp -al failed for {src_dir} -> {dst_dir}: {result.stderr.strip()}; falling back")
            self._clear_dst(dst_dir)

        try:
            shutil.copytree(src_dir, dst_dir, copy_function=os.link, symlinks=True)
            return 'linked'
        except (OSError, shutil.Error):
            self._clear_dst(dst_dir)
            shutil.copytree(src_dir, dst_dir, symlinks=True)
            return 'copied'

    # Dep-dir children that are never materialized into the worktree.
    # ``.cache`` (webpack/babel/vite et al.) is large, regenerable, and the
    # main write-through leak vector under the symlink strategy.
    _SYMLINK_SKIP_CHILDREN = frozenset({'.cache'})

    # Content-addressed package stores: hard-linked, because they are large and
    # package managers replace rather than rewrite the files inside. All other
    # dot-directories (``.bin``, ``.prisma``) are small and copied.
    _PACKAGE_STORE_NAMES = frozenset({'.pnpm', '.bun', '.store'})

    def _symlink_children(self, src_dir, dst_dir, expand=False):
        """Materialize dst_dir by symlinking each top-level child of src_dir.

        O(packages) instead of O(files): a node_modules with 200k files but
        2k top-level packages needs 2k symlinks rather than 200k hard links.
        Used for dependency trees when clonefile is unavailable (e.g. Linux).

        Node resolves modules through realpath by default, so a symlinked
        package finds its own dependencies in the main workspace's complete
        tree. Package stores (``.pnpm``) are hard-linked, other dot-directories
        and all plain files (``.bin``, ``.package-lock.json``) are real copies,
        so installs don't reach into the main workspace; ``.cache`` is skipped.
        Symlink entries (pnpm's top-level layout) are recreated verbatim so
        relative targets keep resolving inside this worktree. A per-child
        failure falls back to a real copy and never aborts the dir.

        npm scopes (``@scope``) become real directories with one symlink per
        package. Symlinking the scope itself would let ``npm install`` in the
        worktree add or delete packages in the main workspace. ``expand``
        treats every directory like a scope (Composer's ``vendor/<org>``).
        """
        dst_dir.mkdir(parents=True, exist_ok=True)
        with os.scandir(src_dir) as it:
            entries = list(it)
        failures = 0
        for entry in entries:
            name = entry.name
            if name in self._SYMLINK_SKIP_CHILDREN:
                continue
            src = Path(entry.path)
            dst = dst_dir / name
            try:
                self._clear_dst(dst)
                if entry.is_symlink():
                    dst.symlink_to(os.readlink(entry.path))
                elif entry.is_dir(follow_symlinks=False):
                    if name in self._PACKAGE_STORE_NAMES:
                        self._link_tree(src, dst)
                        self._unshare_files(src, dst)
                    elif name.startswith('.'):
                        shutil.copytree(src, dst, symlinks=True)
                    elif expand or name.startswith('@'):
                        self._symlink_children(src, dst)
                    else:
                        dst.symlink_to(src, target_is_directory=True)
                else:
                    # Package manager state, e.g. npm's .package-lock.json
                    shutil.copy2(src, dst)
            except OSError as e:
                logger.debug(f"symlink-children entry {src} failed ({e}); falling back")
                try:
                    self._clear_dst(dst)
                    if entry.is_dir(follow_symlinks=False):
                        shutil.copytree(src, dst, symlinks=True)
                    else:
                        shutil.copy2(src, dst)
                except (OSError, shutil.Error) as e2:
                    failures += 1
                    logger.warning(f"Failed to materialize {src}: {e2}")
        if failures:
            logger.warning(
                f"symlink-children: {failures} of {len(entries)} entries failed under {src_dir}"
            )
        return 'symlinked-children'

    def _materialize_vendor(self, src, dst):
        """Symlink ``vendor`` children, keeping Composer and Bundler state separate.

        PHP resolves ``__DIR__`` through symlinks, so a symlinked
        ``vendor/composer`` would autoload the main workspace's classes.
        """
        self._clear_dst(dst)
        if _try_clonefile(src, dst):
            return 'cloned'
        is_composer = (src / 'composer').is_dir()
        self._symlink_children(src, dst, expand=is_composer)
        for name in (('composer', 'bin') if is_composer else ('bundle',)):
            if (src / name).is_dir():
                self._clear_dst(dst / name)
                shutil.copytree(src / name, dst / name, symlinks=True)
        return 'symlinked-children'

    @staticmethod
    def _unshare_files(src_dir, dst_dir):
        """Replace hard-linked files directly inside ``dst_dir`` with real copies."""
        with os.scandir(src_dir) as it:
            for entry in it:
                if entry.is_file(follow_symlinks=False):
                    dst = dst_dir / entry.name
                    dst.unlink(missing_ok=True)
                    shutil.copy2(entry.path, dst)

    def _symlink_dir(self, src_dir, dst_dir):
        """Recreate ``dst_dir`` with symlinks to the directories in ``src_dir``.

        Used for shared content-addressed caches where sharing is the point.
        ``dst_dir`` itself is a real directory: git ignore rules with a trailing
        slash (``.mypy_cache/``) do not match a symlink, which would then show
        up as an untracked file and could be committed.
        """
        self._clear_dst(dst_dir)
        dst_dir.mkdir(parents=True)
        with os.scandir(src_dir) as it:
            for entry in it:
                if entry.is_dir():
                    (dst_dir / entry.name).symlink_to(entry.path, target_is_directory=True)
                else:
                    shutil.copy2(entry.path, dst_dir / entry.name)

    # Shared content-addressed caches — symlinked into the worktree so state
    # is naturally shared with the main workspace. pnpm stores content by
    # hash, ruff/mypy invalidate by hash, so sharing is safe and O(1).
    # NOTE: ``.venv`` is intentionally NOT here — installs would leak across
    # worktrees through a directory symlink.
    _CACHE_DIR_NAMES = frozenset({'.pnpm-store', '.ruff_cache', '.mypy_cache'})
    # Dependency trees — materialized via the ``_link_tree`` ladder with
    # per-package symlinks enabled: clonefile (CoW, fully independent) →
    # symlink-children → cp -al hard links → copy. Python virtual environments
    # (any name) use file-level symlinks instead; see ``_materialize_venv``.
    _DEP_DIR_NAMES = frozenset({'node_modules', 'vendor', '.venv'})
    # Single files — always real copies: ``go work use`` rewrites in place.
    _IGNORED_FILE_NAMES = frozenset({
        '.env', 'go.work', 'go.work.sum',
    })
    # Local Rust files. Always real copies, because cargo and editors rewrite
    # them in place and a hard link would leak the change to the main workspace.
    _CARGO_LOCAL_FILE_NAMES = frozenset({'Cargo.lock', 'rust-toolchain', 'rust-toolchain.toml'})
    # Local cargo settings, matched only directly inside a ``.cargo`` directory
    # because the names alone are too generic.
    _CARGO_CONFIG_NAMES = frozenset({'config.toml', 'config'})
    # Largest cargo ``target`` dir that ``--cargo-target auto`` copies for real
    # when the filesystem has no copy-on-write support.
    _CARGO_TARGET_COPY_LIMIT = 2 * 1024 ** 3

    # Lockfiles that describe a dependency directory next to them, with the
    # command that brings the dependencies back in sync.
    _NODE_LOCKFILES = {
        'package-lock.json': 'npm ci',
        'pnpm-lock.yaml': 'pnpm install --frozen-lockfile',
        'yarn.lock': 'rm -rf node_modules && yarn install',
        'bun.lock': 'bun install --frozen-lockfile',
        'bun.lockb': 'bun install --frozen-lockfile',
    }
    # ``{venv}`` is the worktree's environment: an activated main venv must not
    # receive the packages.
    _PYTHON_LOCKFILES = {
        'uv.lock': 'UV_PROJECT_ENVIRONMENT={venv} uv sync',
        'poetry.lock': 'VIRTUAL_ENV={venv} poetry install',
        'requirements.txt': '{venv}/bin/python -m pip install -r requirements.txt',
    }

    @staticmethod
    def _is_venv(path):
        """Return True when ``path`` is a Python virtual environment."""
        return (path / 'pyvenv.cfg').is_file()

    @staticmethod
    def _is_cargo_target(path):
        """Return True when ``path`` is a build directory created by cargo.

        ``target`` is a common name (Maven, sbt, plain source folders), so
        require cargo's own marker file and a manifest next to the directory.
        """
        return (
            path.name == 'target'
            and (path / '.rustc_info.json').is_file()
            and (path.parent / 'Cargo.toml').is_file()
        )

    def _is_cargo_local_file(self, path):
        """Return True for ``Cargo.lock``, rust-toolchain and ``.cargo/config.toml`` files."""
        return path.name in self._CARGO_LOCAL_FILE_NAMES or (
            path.parent.name == '.cargo' and path.name in self._CARGO_CONFIG_NAMES
        )

    def _enumerate_ignored_targets(self, all_names):
        """Find candidate ignored files/dirs at workspace root and up to depth 5.

        Returns a list of absolute source paths whose basename is in ``all_names``,
        plus virtual environments, cargo ``target`` directories and local Rust files.
        Limiting traversal depth avoids the cost of a full workspace walk while 
        supporting nested architectures like deep monorepos.
        """
        root = self.main_workspace
        targets = []
        seen = set()

        def explore(current_dir, current_depth):
            if current_depth > 5:
                return

            try:
                with os.scandir(current_dir) as it:
                    for entry in it:
                        if entry.name == '.git':
                            continue

                        is_dir = False
                        try:
                            is_dir = entry.is_dir(follow_symlinks=False)
                        except OSError:
                            pass

                        p = Path(entry.path)
                        if (
                            entry.name in all_names
                            or (is_dir and (self._is_cargo_target(p) or self._is_venv(p)))
                            or (not is_dir and self._is_cargo_local_file(p))
                        ):
                            if p not in seen:
                                seen.add(p)
                                targets.append(p)
                            # Stop traversing deeper into matched targets
                            continue

                        if is_dir:
                            child = Path(entry.path)
                            # Don't descend into the worktree itself
                            try:
                                child.relative_to(self.worktree_dir)
                                continue
                            except ValueError:
                                pass
                            
                            explore(child, current_depth + 1)
            except OSError as e:
                logger.debug(f"scandir({current_dir}) failed: {e}")

        explore(root, 1)
        return targets

    def _tracked_targets(self, targets):
        """Return the subset of ``targets`` that contain git-tracked content.

        Target matching is name-based, so a *committed* ``vendor/`` (common
        in Go repos) or ``go.work`` would otherwise be clobbered with the
        main workspace's version — and, under the symlink tier, worktree
        edits to those tracked files would write through to the main
        workspace. Tracked targets are skipped: ``git worktree add`` already
        checked out the branch's own copy. One batched ``git ls-files`` call
        covers all targets.
        """
        if not targets:
            return set()
        rels = [str(t.relative_to(self.main_workspace)) for t in targets]
        try:
            result = subprocess.run(
                ['git', 'ls-files', '-z', '--'] + rels,
                cwd=self.main_workspace, capture_output=True, text=True,
            )
        except OSError as e:
            logger.debug(f"git ls-files failed: {e}")
            return set()
        if result.returncode != 0:
            logger.debug(f"git ls-files failed: {result.stderr.strip()}")
            return set()
        tracked = set()
        for out_path in result.stdout.split('\x00'):
            if not out_path:
                continue
            for target, rel in zip(targets, rels):
                if out_path == rel or out_path.startswith(rel + '/'):
                    tracked.add(target)
        return tracked

    def _uses_bun(self, package_dir):
        """Return True when a bun lockfile exists in ``package_dir`` or above it.

        bun nests conflicting versions inside an installed package without
        replacing a symlinked one, which would write into the main workspace.
        """
        directory = package_dir
        while True:
            if (directory / 'bun.lock').is_file() or (directory / 'bun.lockb').is_file():
                return True
            if directory == self.main_workspace or directory == directory.parent:
                return False
            directory = directory.parent

    def _materialize_venv(self, src, dst):
        """Recreate a virtual environment with real directories and file symlinks.

        Directories are never symlinked: pip and uv delete a package's files
        one by one, which through a directory symlink would delete them from
        the main workspace. With one symlink per file they only remove links.

        Files that record the main workspace's path (script shebangs, activate
        scripts, editable installs) are rewritten, so the worktree imports its
        own source code and its ``pip`` installs into its own environment.
        """
        self._clear_dst(dst)
        src = src.resolve()
        try:
            mode = 'venv-cloned'
            if not _try_clonefile(src, dst):
                mode = 'venv-symlinked'

                def link_file(src_file, dst_file):
                    if os.path.dirname(src_file) == str(src):
                        # pyvenv.cfg, uv's .lock
                        shutil.copy2(src_file, dst_file)
                    else:
                        os.symlink(src_file, dst_file)
                    return dst_file

                shutil.copytree(src, dst, symlinks=True, copy_function=link_file)
            self._relocate_venv(src, dst)
            return mode
        except Exception:
            # A venv that still points to the main workspace would silently
            # run the main workspace's code.
            self._clear_dst(dst)
            raise

    def _relocate_venv(self, src, dst):
        """Replace main workspace paths with worktree paths in the venv at ``dst``."""
        worktree = str(self.worktree_dir.resolve())
        new_paths = {
            str(src): os.path.join(worktree, str(dst.relative_to(self.worktree_dir))),
            str(self.main_workspace): worktree,
            str(self.main_workspace.resolve()): worktree,
        }

        def relocate(content, encode):
            replacements = {os.fsencode(encode(old)): os.fsencode(encode(new))
                            for old, new in new_paths.items()}
            # Longest first. The boundaries skip siblings (/repo-two) and
            # paths that only contain the repo path (/opt/repo).
            pattern = re.compile(
                rb'(?<![\w.-])(?:'
                + b'|'.join(re.escape(old) for old in sorted(replacements, key=len, reverse=True))
                + rb')(?![\w.-])'
            )
            return pattern.sub(lambda match: replacements[match.group()], content)

        # pyvenv.cfg is left alone: ``home`` is the base interpreter.
        candidates = list(dst.glob('bin/*'))
        for name in ('*.pth', '*.egg-link', '*.py', '*.dist-info/direct_url.json'):
            candidates.extend(dst.glob(f'lib/python*/site-packages/{name}'))
        for path in candidates:
            if not path.is_file() or path.stat().st_size > 1024 ** 2:
                continue
            content = path.read_bytes()
            if b'\x00' in content:
                continue
            # direct_url.json stores percent-encoded file URLs
            relocated = relocate(content, quote if path.name == 'direct_url.json' else str)
            if relocated == content:
                continue
            if path.parent.name == 'bin':
                relocated = self._portable_shebang(relocated)
            # Replace the link; writing through it would change the main venv.
            file_mode = path.stat().st_mode
            path.unlink()
            path.write_bytes(relocated)
            path.chmod(file_mode)
            if path.suffix == '.pth':
                for line in os.fsdecode(relocated).splitlines():
                    if line.startswith(worktree + os.sep) and not os.path.exists(line):
                        logger.warning(
                            f"Editable install {path.name} needs {line}, which is not in the worktree "
                            f"(git-ignored or a submodule?)"
                        )

    @staticmethod
    def _portable_shebang(content):
        """Rewrite a Python shebang the kernel cannot run (spaces or too long).

        Uses the same ``/bin/sh`` header as pip.
        """
        first, separator, rest = content.partition(b'\n')
        if not first.startswith(b'#!/') or (b' ' not in first and len(first) <= 127):
            return content
        interpreter = first[2:]
        if not os.path.basename(interpreter).startswith(b'python'):
            return content
        return b'#!/bin/sh\n\'\'\'exec\' "' + interpreter + b'" "$0" "$@"\n\' \'\'\'' + separator + rest

    def _carry_generated_modules(self):
        """Copy git-ignored Python modules that sit next to checked-out code.

        Editable installs import from the worktree, which lacks generated files
        such as setuptools-scm's ``_version.py`` or in-place built extensions.
        """
        result = subprocess.run(
            ['git', 'ls-files', '-z', '--others', '--ignored', '--exclude-standard',
             '--', '*.py', '*.so'],
            cwd=self.main_workspace, capture_output=True, text=True, check=True,
        )
        count = 0
        for name in filter(None, result.stdout.split('\x00')):
            dst = self.worktree_dir / name
            if (self._is_carried(name) or not dst.parent.is_dir() or os.path.lexists(dst)
                    or not self._is_inside_worktree(dst)):
                continue
            shutil.copy2(self.main_workspace / name, dst)
            count += 1
        if count:
            logger.info(f"Copied {count} git-ignored Python module(s) for editable installs")

    def _is_carried(self, rel_path):
        """Return True when ``rel_path`` is at or below an already carried target."""
        path = Path(rel_path)
        return any(path == carried or carried in path.parents for carried in self._carried_paths)

    def _is_inside_worktree(self, dst):
        """Return True unless a symlinked parent leads out of the worktree."""
        return dst.parent.resolve().is_relative_to(self.worktree_dir.resolve())

    def _warn_outdated_dependencies(self):
        """Warn when a lockfile in the worktree differs from the main workspace's.

        The carried-over dependencies match the main workspace, so another base
        branch can need different versions.
        """
        for rel_path, lockfiles in self._carried_dependencies:
            for name, command in lockfiles.items():
                rel_lock = rel_path.parent / name
                main_lock = self.main_workspace / rel_lock
                worktree_lock = self.worktree_dir / rel_lock
                if not (main_lock.is_file() and worktree_lock.is_file()):
                    continue
                if main_lock.read_bytes() != worktree_lock.read_bytes():
                    logger.warning(
                        f"{rel_lock} differs from the main workspace, {rel_path} may be outdated. "
                        f"Run `{command.format(venv=shlex.quote(str(self.worktree_dir.resolve() / rel_path)))}` "
                        f"in {worktree_lock.parent}"
                    )

    def _cargo_target_ignore(self, directory, names):
        """``copytree`` ignore callback: skip cargo's incremental caches.

        They only speed up rebuilds of workspace crates and can be very large.
        """
        if 'incremental' in names and ('build' in names or 'deps' in names):
            return {'incremental'}
        return set()

    def _exceeds_size(self, src_dir, limit):
        """Return True when the files to copy from ``src_dir`` exceed ``limit`` bytes."""
        total = 0
        seen_inodes = set()
        for root, dirs, files in os.walk(src_dir):
            ignored = self._cargo_target_ignore(root, dirs + files)
            dirs[:] = [d for d in dirs if d not in ignored]
            for name in files:
                try:
                    st = os.lstat(os.path.join(root, name))
                except OSError:
                    continue
                if st.st_nlink > 1:
                    if st.st_ino in seen_inodes:
                        continue
                    seen_inodes.add(st.st_ino)
                total += st.st_size
                if total > limit:
                    return True
        return False

    @staticmethod
    def _try_reflink_tree(src_dir, dst_dir):
        """Copy ``src_dir`` copy-on-write with GNU cp (Btrfs, XFS, ...).

        One small file is probed first, so an unsupported filesystem costs a
        single failed call. Returns True on success; otherwise ``dst_dir`` may
        be left partially written.
        """
        if sys.platform == 'darwin' or not shutil.which('cp'):
            return False
        dst_dir.mkdir()
        for source in (f'{src_dir}/.rustc_info.json', f'{src_dir}/.'):
            result = subprocess.run(
                ['cp', '-a', '--reflink=always', source, str(dst_dir)],
                capture_output=True, text=True,
            )
            if result.returncode != 0:
                logger.debug(f"reflink copy of {source} failed: {result.stderr.strip()[:500]}")
                return False
        return True

    @staticmethod
    def _cargo_lock_paths(target_dir):
        """Return cargo's lock files, up to ``target/<tool>/<triple>/<profile>/``."""
        return {
            path
            for pattern in ('*/.cargo*lock', '*/*/.cargo*lock', '*/*/*/.cargo*lock')
            for path in target_dir.glob(pattern)
        }

    def _seed_cargo_target(self, src, dst):
        """Seed the worktree's cargo ``target`` so dependencies are not rebuilt.

        Never symlinks or hard-links: cargo rewrites files in ``target`` in
        place and locks it during builds, so sharing would corrupt or block the
        main workspace. Tries a copy-on-write clone, then a real copy (without
        incremental caches). Modification times are preserved because cargo
        uses them to decide what is fresh.

        Returns a mode string, or None when seeding is skipped.
        """
        policy = getattr(self.args, 'cargo_target', 'auto')
        rel_path = src.relative_to(self.main_workspace)
        reason = None
        if policy == 'skip':
            reason = '--cargo-target skip'
        elif os.environ.get('CARGO_TARGET_DIR') or os.environ.get('CARGO_BUILD_TARGET_DIR'):
            reason = 'the environment sets another cargo target directory'
        elif self.args.worktree:
            reason = 'an existing worktree keeps its own build state'
        elif not (dst.parent / 'Cargo.toml').is_file():
            reason = 'no Cargo.toml next to it in the worktree'
        elif os.path.lexists(dst):
            reason = 'it already exists in the worktree'
        if reason:
            logger.info(f"Skipping {rel_path}: {reason}")
            return None

        lock_files = []
        try:
            # Hold cargo's own build locks (shared, non-blocking): a running
            # build would give us a half-written copy.
            lock_paths = self._cargo_lock_paths(src)
            for lock_path in lock_paths:
                lock_file = open(lock_path, 'rb')
                lock_files.append(lock_file)
                try:
                    fcntl.flock(lock_file, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    logger.info(f"Skipping {rel_path}: a cargo build is running in it")
                    return None
                except OSError as e:
                    logger.debug(f"Cannot lock {lock_path}: {e}")

            mode = self._copy_cargo_target(src, dst, policy)
            if mode and self._cargo_lock_paths(src) - lock_paths:
                # A build of a new profile was not blocked by the locks above.
                logger.info(f"Skipping {rel_path}: a cargo build started during the copy")
                self._clear_dst(dst)
                return None
            return mode
        except Exception:
            # A partial target directory is worse than none.
            self._clear_dst(dst)
            raise
        finally:
            for lock_file in lock_files:
                lock_file.close()

    def _copy_cargo_target(self, src, dst, policy):
        """Clone or copy ``src`` to ``dst``; returns a mode string or None if too large."""
        if _try_clonefile(src, dst) or self._try_reflink_tree(src, dst):
            return 'cargo-target-cloned'
        self._clear_dst(dst)

        if policy == 'auto' and self._exceeds_size(src, self._CARGO_TARGET_COPY_LIMIT):
            limit_gib = self._CARGO_TARGET_COPY_LIMIT / 1024 ** 3
            logger.info(
                f"Skipping {src.relative_to(self.main_workspace)}: larger than {limit_gib:g} GiB and the filesystem has no "
                f"copy-on-write support (use --cargo-target copy to copy it anyway)"
            )
            return None

        # Cargo hard-links final artifacts inside target; keep those links
        # within the copy instead of duplicating the data.
        copied = {}

        def copy_file(src_file, dst_file):
            st = os.stat(src_file)
            key = (st.st_dev, st.st_ino)
            if key in copied:
                os.link(copied[key], dst_file)
            else:
                shutil.copy2(src_file, dst_file)
                if st.st_nlink > 1:
                    copied[key] = dst_file
            return dst_file

        shutil.copytree(src, dst, symlinks=True, copy_function=copy_file,
                        ignore=self._cargo_target_ignore)
        return 'cargo-target-copied'

    def _touch_tracked_files(self):
        """Mark all checked-out files as modified now.

        Cargo compares modification times only. If the main workspace finished
        a build after this worktree was checked out, the seeded artifacts would
        look newer than the worktree's sources and cargo would silently run
        code built from the main workspace. Touching the sources forces the
        workspace crates to rebuild; registry dependencies stay fresh.
        """
        result = subprocess.run(
            ['git', 'ls-files', '-z'], cwd=self.worktree_dir, capture_output=True, check=True,
        )
        for name in result.stdout.split(b'\x00'):
            if not name:
                continue
            path = os.path.join(os.fsencode(self.worktree_dir), name)
            try:
                os.utime(path, follow_symlinks=False)
            except FileNotFoundError:
                continue

    def _materialize_ignored_target(self, src):
        """Materialize one ignored file/dir into the worktree; returns mode string."""
        rel_path = src.relative_to(self.main_workspace)
        dst = self.worktree_dir / rel_path
        name = src.name
        if self._is_cargo_target(src):
            return self._seed_cargo_target(src, dst)
        if self._is_cargo_local_file(src) and os.path.lexists(dst):
            # The branch or the existing worktree has its own version.
            return None
        if name == 'Cargo.lock' and not (dst.parent / 'Cargo.toml').is_file():
            return None
        if name == '.venv' and src.is_dir() and not self._is_venv(src):
            logger.info(f"Skipping {rel_path}: not a standard virtual environment (no pyvenv.cfg)")
            return None
        if (
            self.args.worktree and dst.is_dir() and not dst.is_symlink()
            and (name in self._DEP_DIR_NAMES or self._is_venv(src))
        ):
            logger.info(f"Keeping {rel_path}: the existing worktree has its own")
            return None
        dst.parent.mkdir(parents=True, exist_ok=True)
        if name in self._CACHE_DIR_NAMES and src.is_dir():
            self._symlink_dir(src, dst)
            return 'cache-symlinked'
        if src.is_dir() and self._is_venv(src):
            return self._materialize_venv(src, dst)
        if name == 'vendor' and src.is_dir():
            return self._materialize_vendor(src, dst)
        if name == 'node_modules' and src.is_dir() and self._uses_bun(src.parent):
            mode = self._link_tree(src, dst)
            if mode == 'linked':
                self._unshare_files(src, dst)
            return mode
        if name in self._DEP_DIR_NAMES and src.is_dir():
            return self._link_tree(src, dst, symlink_children_ok=True)
        if src.is_file():
            self._clear_dst(dst)
            shutil.copy2(src, dst)
            return 'copied'
        return None

    def copy_git_ignored_files(self):
        """Materialize selected git-ignored files/dirs from main workspace to worktree.

        Strategy:
          - Shared caches (``.pnpm-store``, ``.ruff_cache``, ``.mypy_cache``)
            are *symlinked* — O(1), and these tools are designed to share
            state across workspaces.
          - Python virtual environments get real directories with one symlink
            per file; see ``_materialize_venv``.
          - Dependency trees (``node_modules``, ``vendor``) go
            through the ``_link_tree`` ladder with per-package symlinks
            enabled: clonefile → symlink-children → cp -al → copy.
          - Single files (``.env``, ``go.work``, local Rust files) are copied.
          - Cargo ``target`` dirs are cloned or copied, never linked; see
            ``_seed_cargo_target``.
          - Targets are materialized concurrently: they are never nested in
            one another (the enumeration walk stops at a match) and each
            writes a distinct destination, so per-target work — dominated by
            syscalls and ``cp`` subprocesses that release the GIL — can
            overlap across a monorepo's many dep dirs.
        """
        all_names = self._CACHE_DIR_NAMES | self._DEP_DIR_NAMES | self._IGNORED_FILE_NAMES
        targets = self._enumerate_ignored_targets(all_names)
        tracked = self._tracked_targets(targets)
        for target in tracked:
            logger.info(
                f"Skipping {target.relative_to(self.main_workspace)}: "
                f"tracked by git, the worktree checkout already provides it"
            )
        targets = [t for t in targets if t not in tracked]
        if not targets:
            return

        counts = {}
        self._carried_dependencies = []
        self._carried_paths = set()
        seeded_targets = []
        failed = 0
        max_workers = min(len(targets), os.cpu_count() or 4)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(self._materialize_ignored_target, src): src for src in targets}
            for future in as_completed(futures):
                src = futures[future]
                rel_path = src.relative_to(self.main_workspace)
                try:
                    mode = future.result()
                    if mode:
                        counts[mode] = counts.get(mode, 0) + 1
                        self._carried_paths.add(rel_path)
                        if mode.startswith('venv-'):
                            self._carried_dependencies.append((rel_path, self._PYTHON_LOCKFILES))
                        elif src.name == 'node_modules':
                            self._carried_dependencies.append((rel_path, self._NODE_LOCKFILES))
                        if mode.startswith('cargo-target-'):
                            seeded_targets.append(self.worktree_dir / rel_path)
                        logger.debug(f"{mode}: {rel_path}")
                except Exception as e:
                    failed += 1
                    logger.warning(f"Failed to materialize {rel_path}: {e}")

        if any(mode.startswith('venv-') for mode in counts):
            try:
                self._carry_generated_modules()
            except (OSError, subprocess.SubprocessError) as e:
                logger.warning(f"Failed to copy git-ignored Python modules: {e}")

        if seeded_targets:
            try:
                self._touch_tracked_files()
            except (OSError, subprocess.SubprocessError) as e:
                # Without newer sources, cargo could run the main workspace's code.
                logger.warning(f"Failed to touch sources, dropping seeded cargo targets: {e}")
                for target in seeded_targets:
                    self._clear_dst(target)

        if counts or failed:
            summary = ", ".join(f"{count} {mode}" for mode, count in sorted(counts.items()))
            logger.info(
                f"Ignored materialization: {summary}"
                + (f", {failed} failed" if failed else "")
            )
    
    def create_symlinks(self):
        """Create symlinks for gitignore files require for development"""
        # TODO: enhance symlink creation to gracefully handle errors, allow continue with other symlinks in case of failure
        
        # Create symlink for files in .claude
        # settings.local.json -> require for claude code to use existing local settings
        claude_src = self.main_workspace / '.claude'
        claude_dst = self.worktree_dir / '.claude'
        if claude_src.exists():
            claude_dst.mkdir(exist_ok=True)
            settings_src = claude_src / 'settings.local.json'
            settings_dst = claude_dst / 'settings.local.json'
            if settings_src.exists():
                if settings_dst.exists() or settings_dst.is_symlink():
                    settings_dst.unlink()
                settings_dst.symlink_to(settings_src)
                logger.info(f"Created symlink: {settings_dst} -> {settings_src}")
    
    def set_ownership(self):
        """Set ownership of worktree directory.

        Skipped when the requested ``--agent-user`` already matches the current
        effective UID *and* GID — ``chown -R`` would otherwise walk every entry
        in a tree that, after hard-linking, can contain hundreds of thousands
        of files.
        """
        agent_user = self.args.agent_user
        if not agent_user:
            return

        try:
            entry = pwd.getpwnam(agent_user)
        except KeyError:
            logger.warning(f"Unknown agent user '{agent_user}'; skipping ownership change")
            return

        if entry.pw_uid == os.geteuid() and entry.pw_gid == os.getegid():
            logger.info(f"Worktree already owned by '{agent_user}'; skipping chown")
            return

        try:
            cmd = f"chown -R {shlex.quote(agent_user + ':')} {shlex.quote(str(self.worktree_dir))}"
            self.run_command(cmd)
            logger.info(f"Changed ownership to {agent_user}")
        except Exception as e:
            logger.warning(f"Failed to change ownership: {e}")

    def verify_worktree(self):
        """Verify that the worktree is functional.

        Intentionally lightweight: ``git status`` confirms the worktree is wired
        up. ``go.work`` / ``package.json`` / ``Cargo.toml`` get presence-only checks — we used to
        run ``go work sync`` here but it hits the network and can take seconds
        on cold caches, which dominates the post-create wall time for Go repos.
        The hard-linked module cache already gives us the artifacts we need.
        """
        logger.info("Verifying worktree functionality...")

        try:
            self.run_command("git status", cwd=self.worktree_dir)
            logger.info("Git status check: PASSED")

            if (self.worktree_dir / 'go.work').exists():
                logger.info("Go workspace detected (go.work present)")

            if (self.worktree_dir / 'package.json').exists():
                logger.info("Node project detected (package.json present)")

            if (self.worktree_dir / 'Cargo.toml').exists():
                logger.info("Rust project detected (Cargo.toml present)")

        except Exception as e:
            logger.error(f"Worktree verification failed: {e}")
            raise

    def _workspace_changes(self):
        """Run ``git status`` once and return (staged, modified, untracked) lists.

        Cached on first access so callers can ask for each bucket independently
        without re-forking git. Uses ``--porcelain=v1 -z --untracked-files=all``
        to get a NUL-delimited, rename-aware listing safe for paths with spaces.
        Replaces three separate ``git diff`` / ``git ls-files`` invocations.
        """
        cached = getattr(self, '_workspace_changes_cache', None)
        if cached is not None:
            return cached

        staged, modified, untracked = [], [], []
        try:
            result = self.run_command(
                "git status --porcelain=v1 -z --untracked-files=all", check=False
            )
            if result.returncode != 0:
                logger.warning("Failed to read git status for workspace changes")
                self._workspace_changes_cache = (staged, modified, untracked)
                return self._workspace_changes_cache

            tokens = result.stdout.split('\x00')
            i = 0
            unmerged_seen = 0
            while i < len(tokens):
                entry = tokens[i]
                if not entry:
                    i += 1
                    continue
                if len(entry) < 4:
                    # Malformed line — every porcelain v1 record is "XY <path>".
                    i += 1
                    continue
                x, y, path = entry[0], entry[1], entry[3:]
                rename = x in 'RC' or y in 'RC'
                # Unmerged states: any of DD, AU, UD, UA, DU, AA, UU.
                # See `git status --short` docs.
                unmerged = (x == 'U' or y == 'U' or
                            (x == 'A' and y == 'A') or (x == 'D' and y == 'D'))

                if unmerged:
                    unmerged_seen += 1
                elif x == '?' and y == '?':
                    untracked.append(path)
                else:
                    # Staged changes: anything not "?", "!", " ", or pure-deletion.
                    if x not in ' ?!' and x != 'D':
                        staged.append(path)
                    # Unstaged modifications (skip pure deletions).
                    if y == 'M':
                        modified.append(path)

                # Renames/copies are encoded with an additional NUL-separated
                # source path immediately after — skip it.
                i += 2 if rename else 1

            if unmerged_seen:
                logger.warning(
                    f"Skipped {unmerged_seen} unmerged path(s) — resolve conflicts "
                    f"in the main workspace before creating worktrees if you need them."
                )
        except Exception as e:
            logger.warning(f"Failed to enumerate workspace changes: {e}")

        self._workspace_changes_cache = (staged, modified, untracked)
        return self._workspace_changes_cache

    def _is_cargo_repo(self):
        """Return True when the main workspace has a non-ignored ``Cargo.toml``."""
        result = subprocess.run(
            ['git', 'ls-files', '--cached', '--others', '--exclude-standard', '--',
             'Cargo.toml', '*/Cargo.toml'],
            cwd=self.main_workspace, capture_output=True, text=True,
        )
        return bool(result.stdout.strip())

    @staticmethod
    def _copy_file_fresh(src, dst):
        """Copy a file as an independent inode with the current modification time."""
        if not _try_clonefile(src, dst):
            shutil.copy2(src, dst, follow_symlinks=False)
        os.utime(dst, follow_symlinks=False)
        return dst

    def _copy_user_path_fresh(self, src, dst):
        """Copy a user file or directory without sharing inodes with the main workspace."""
        self._clear_dst(dst)
        if src.is_dir() and not src.is_symlink():
            def ignore(directory, names):
                return {n for n in names if self._is_cargo_target(Path(directory) / n)}
            shutil.copytree(src, dst, symlinks=True, ignore=ignore,
                            copy_function=self._copy_file_fresh)
        else:
            self._copy_file_fresh(src, dst)
        return 'copied'

    def _materialize_workspace_files(self, rel_paths, label):
        """Materialize a list of repo-relative paths into the worktree.

        Used by the staged/modified/untracked copy methods. Clones or
        hard-links files where possible, falls back to copy on cross-device
        errors. Per-file events are logged at DEBUG; a single summary line is
        logged at INFO. Never uses the symlink-children strategy — these are
        user-code paths the agent will edit, and edits through a symlink
        would mutate the main workspace.

        In cargo repos every file is an independent copy with a fresh mtime:
        rustfmt rewrites sources in place, and sources older than a seeded
        ``target`` would make cargo reuse the main workspace's artifacts.
        """
        if not rel_paths:
            return
        cargo_repo = self._is_cargo_repo()
        cloned = linked = copied = skipped = 0
        for rel_path in rel_paths:
            src = self.main_workspace / rel_path
            dst = self.worktree_dir / rel_path
            if not src.exists() or self._is_carried(rel_path):
                continue
            try:
                if not self._is_inside_worktree(dst):
                    # Writing here would delete or change the main workspace's file.
                    raise OSError('its directory is a symlink out of the worktree')
                dst.parent.mkdir(parents=True, exist_ok=True)
                if cargo_repo:
                    mode = self._copy_user_path_fresh(src, dst)
                elif src.is_dir():
                    mode = self._link_tree(src, dst)
                else:
                    self._clear_dst(dst)
                    mode = self._link_or_copy_file(src, dst)
                if mode == 'cloned':
                    cloned += 1
                elif mode == 'linked':
                    linked += 1
                else:
                    copied += 1
                logger.debug(f"{label}: {mode} {rel_path}")
            except Exception as e:
                skipped += 1
                logger.warning(f"Failed to materialize {label} {rel_path}: {e}")
        if cloned or linked or copied or skipped:
            logger.info(
                f"{label.capitalize()} materialization: cloned={cloned}, linked={linked}, copied={copied}"
                + (f", skipped={skipped}" if skipped else "")
            )
    
    def copy_staged_files(self):
        """Materialize staged files from main workspace into worktree."""
        staged, _, _ = self._workspace_changes()
        self._materialize_workspace_files(staged, label='staged')

    def copy_non_staged_modified_files(self):
        """Materialize unstaged-modified files from main workspace into worktree."""
        _, modified, _ = self._workspace_changes()
        self._materialize_workspace_files(modified, label='modified')

    def copy_untracked_files(self):
        """Materialize untracked files from main workspace into worktree.

        Uses hard links where possible to avoid duplicating bulky untracked
        trees; falls back to a real copy if hard-linking fails.
        """
        _, _, untracked = self._workspace_changes()
        self._materialize_workspace_files(untracked, label='untracked')

    def run(self):
        """Run the complete worktree creation process."""
        try:
            logger.info("Starting git worktree creation process...")
            # Invalidate any cached workspace-change snapshot from a prior run.
            self._workspace_changes_cache = None
            # Step 1: Create worktree
            self.create_worktree()
            # Step 2: Copy git-ignored files
            self.copy_git_ignored_files()
            # Step 3: copy modified file
            # Controlled by --no-copy-staged, --copy-modified
            if self.args.copy_staged:
                self.copy_staged_files()
            if self.args.copy_modified:
                self.copy_non_staged_modified_files()
            # Step 4: Copy untracked file
            # Controlled by --copy-untracked
            if self.args.copy_untracked:
                self.copy_untracked_files()
            # Step 5: Create symlinks for gitignore files require for dev
            try:
                self.create_symlinks()
            except Exception as e:
                logger.warning(f"Failed to create symlinks: {e}")
            # Step 6: Set ownership
            self.set_ownership()
            # Step 7: Verify worktree
            self.verify_worktree()
            try:
                self._warn_outdated_dependencies()
            except OSError as e:
                logger.warning(f"Failed to compare lockfiles: {e}")
            logger.info(f"Successfully created and configured worktree at: {self.worktree_dir}")
        except Exception as e:
            logger.error(f"Failed to create worktree: {e}")
            sys.exit(1)

# Branches created by this script for agents. Only these are ever deleted by
# the WorktreeRemove hook.
AGENT_BRANCH_PREFIX = 'agent/'


def _git(git_args, cwd=None):
    """Run git with an argument list (no shell). Never raises on non-zero exit."""
    return subprocess.run(['git', *git_args], cwd=cwd, capture_output=True, text=True, check=False)


def _git_repo_root(path):
    """Return the root of the git working tree that contains ``path``, or None."""
    if not path or not os.path.isdir(path):
        return None
    result = _git(['rev-parse', '--show-toplevel'], cwd=path)
    root = result.stdout.strip()
    return root if result.returncode == 0 and root else None


def _claude_hook_worktree_create(payload):
    """Handle the WorktreeCreate hook event.

    Creates a worktree next to the repository that contains the payload
    ``cwd`` and prints its absolute path to stdout (the only stdout output,
    as Claude Code reads the worktree path from it).
    """
    cwd = payload.get('cwd')
    if not cwd:
        logger.error("Missing 'cwd' field in hook payload")
        sys.exit(1)

    # 'cwd' follows Claude: it can be a subdirectory of the repo (after `cd`)
    # or another worktree. Always work from the root of the working tree so
    # the new worktree is created beside the repo, never inside it.
    repo_root = _git_repo_root(cwd)
    if not repo_root:
        logger.error(f"'cwd' is not inside a git working tree: {cwd}")
        sys.exit(1)

    # Map the optional 'name' field to prompt words for branch name generation
    name = payload.get('name', '')
    prompt_words = name.split() if name else []

    args = argparse.Namespace(
        prompt=prompt_words,
        branch=None,
        worktree=None,
        base_branch=None,
        agent_user=None,
        copy_staged=True,
        copy_modified=False,
        copy_untracked=False,
        worktree_parent_dir=str(Path(repo_root).parent),
        verbose=False,
        cwd_override=repo_root,
        cargo_target='auto',
    )

    # Required: copy_staged_files/copy_non_staged_modified_files/copy_untracked_files
    # call run_command() without cwd, so they rely on the process working directory.
    os.chdir(repo_root)

    creator = GitWorktreeCreator(args)
    creator.run()
    print(str(creator.worktree_dir.resolve()), flush=True)


def _delete_unused_agent_branch(branch, repo_dir):
    """Delete ``branch`` when it is an agent branch without work of its own.

    The branch is kept when it is not an ``agent/*`` branch, or when it has
    commits that no other branch, remote branch or tag contains. Failures are
    logged and never raised: the worktree itself is already removed.
    """
    if not branch:
        return
    if not branch.startswith(AGENT_BRANCH_PREFIX):
        logger.info(f"Keeping branch '{branch}': not an '{AGENT_BRANCH_PREFIX}*' branch")
        return
    if re.search(r'[*?\[\\]', branch):
        logger.info(f"Keeping branch '{branch}': name contains glob characters")
        return

    ref = f'refs/heads/{branch}'
    if _git(['show-ref', '--verify', '--quiet', ref], cwd=repo_dir).returncode != 0:
        return

    # Count commits that only this branch contains.
    result = _git(
        ['rev-list', '--count', ref, '--not',
         f'--exclude={branch}', '--branches', '--remotes', '--tags'],
        cwd=repo_dir,
    )
    if result.returncode != 0:
        logger.warning(f"Keeping branch '{branch}': cannot check its commits: {result.stderr.strip()}")
        return
    unique_commits = result.stdout.strip()
    if unique_commits != '0':
        logger.info(f"Keeping branch '{branch}': it has {unique_commits} commit(s) not on any other branch")
        return

    result = _git(['branch', '-D', branch], cwd=repo_dir)
    if result.returncode == 0:
        logger.info(f"Deleted unused branch '{branch}'")
    else:
        logger.warning(f"Failed to delete branch '{branch}': {result.stderr.strip()}")


def _claude_hook_worktree_remove(payload):
    """Handle the WorktreeRemove hook event.

    Removes the worktree at the payload ``worktree_path`` and deletes its
    ``agent/*`` branch when that branch has no commits of its own. Claude Code
    does not clean up worktrees or branches made by a WorktreeCreate hook, so
    this hook has to. Exits 1 when the directory could not be removed.

    Only a linked worktree registered in the repository is ever removed; the
    main worktree, locked worktrees and unrelated directories are refused.
    """
    worktree_path = payload.get('worktree_path')
    if not worktree_path:
        logger.error("Missing 'worktree_path' field in hook payload")
        sys.exit(1)

    target = os.path.realpath(worktree_path)
    target_exists = os.path.lexists(worktree_path)

    # Run git from the worktree itself, or from Claude's cwd when the
    # directory is already gone.
    context = next((p for p in (worktree_path, payload.get('cwd')) if _git_repo_root(p)), None)
    if context is None:
        if not target_exists:
            logger.info(f"Worktree already removed: {worktree_path}")
            return
        logger.error(f"Not a git worktree, refusing to remove: {worktree_path}")
        sys.exit(1)

    listing = _git(['worktree', 'list', '--porcelain'], cwd=context)
    entries = _parse_worktree_list(listing.stdout) if listing.returncode == 0 else []
    if not entries:
        logger.error(f"Failed to list git worktrees: {listing.stderr.strip()}")
        sys.exit(1)

    main_worktree = entries[0]['path']
    entry = next((e for e in entries if os.path.realpath(e['path']) == target), None)
    if entry is None:
        if not target_exists:
            logger.info(f"Worktree already removed: {worktree_path}")
            return
        logger.error(f"Not a registered git worktree, refusing to remove: {worktree_path}")
        sys.exit(1)
    if entry is entries[0]:
        logger.error(f"Refusing to remove the main worktree: {worktree_path}")
        sys.exit(1)
    if entry['locked']:
        logger.error(f"Worktree is locked, refusing to remove: {worktree_path}")
        sys.exit(1)

    worktree_dir = entry['path']
    if os.path.lexists(worktree_dir):
        result = _git(['worktree', 'remove', '--force', worktree_dir], cwd=main_worktree)
        if os.path.lexists(worktree_dir):
            # git can still refuse (e.g. a damaged .git file in the worktree).
            # The directory is a registered linked worktree, so delete it
            # directly (symlinks inside are unlinked, not followed).
            logger.warning(
                f"git worktree remove failed ({result.stderr.strip()}); deleting the directory directly"
            )
            shutil.rmtree(worktree_dir, ignore_errors=True)
        if os.path.lexists(worktree_dir):
            logger.error(f"Failed to remove worktree directory: {worktree_dir}")
            sys.exit(1)

    # Drop the stale worktree record so the branch is no longer checked out
    _git(['worktree', 'prune'], cwd=main_worktree)
    logger.info(f"Removed worktree: {worktree_dir}")

    _delete_unused_agent_branch(entry['branch'], main_worktree)


_CLAUDE_HOOK_HANDLERS = {
    'WorktreeCreate': _claude_hook_worktree_create,
    'WorktreeRemove': _claude_hook_worktree_remove,
}


def run_as_claude_hook():
    """Run as a Claude Code WorktreeCreate or WorktreeRemove hook.

    Reads the JSON payload from stdin and dispatches on ``hook_event_name``:

    - WorktreeCreate: creates a worktree and prints its absolute path to
      stdout on success.
    - WorktreeRemove: removes the worktree and its unused ``agent/*`` branch.

    Exits with code 1 on failure. Logs go to stderr.
    """
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError) as e:
        logger.error(f"Failed to parse JSON from stdin: {e}")
        sys.exit(1)
    if not isinstance(payload, dict):
        logger.error("Hook payload must be a JSON object")
        sys.exit(1)

    hook_event = payload.get('hook_event_name', '')
    handler = _CLAUDE_HOOK_HANDLERS.get(hook_event)
    if handler is None:
        expected = ' or '.join(_CLAUDE_HOOK_HANDLERS)
        logger.error(f"Unexpected hook event: {hook_event}, expected {expected}")
        sys.exit(1)

    try:
        handler(payload)
    except SystemExit:
        raise
    except Exception as e:
        logger.error(f"Hook failed: {e}")
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description='Create and configure git worktrees')
    parser.add_argument('prompt', nargs='*', help='Task description prompt (used to generate branch name if --branch not specified)')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--branch', help='Branch name for new worktree')
    group.add_argument('--worktree', help='Existing worktree directory path')
    parser.add_argument('--base-branch',
                        help='Base branch to create worktree from (local or remote, e.g., develop, origin/develop)')
    parser.add_argument('--agent-user', help='User to set as owner of worktree directory')
    parser.add_argument('--no-copy-staged', dest='copy_staged', action='store_false', help='Do not copy staged files in worktree')
    parser.set_defaults(copy_staged=True)
    parser.add_argument('--copy-modified', dest='copy_modified', action='store_true', help='copy non-staged modified files in worktree')
    parser.set_defaults(copy_modified=False)
    parser.add_argument('--copy-untracked', dest='copy_untracked', action='store_true', help='copy untracked files in worktree')
    parser.set_defaults(copy_untracked=False)
    parser.add_argument('--cargo-target', choices=('auto', 'copy', 'skip'), default='auto',
                        help='How to seed Rust target directories: auto (copy-on-write clone, or a real copy up to 2 GiB), '
                             'copy (no size limit), skip (default: auto)')
    # Add new argument for worktree parent directory
    parser.add_argument('--worktree-parent-dir',
        default=str(Path.cwd().parent),
        help='Parent directory in which to place the worktree (default: parent of current directory)')
    parser.add_argument('--verbose', '-v', action='store_true', help='Enable verbose logging')
    parser.add_argument('--claude-hook', action='store_true',
                        help='Run as Claude Code WorktreeCreate/WorktreeRemove hook (reads JSON from stdin; all other arguments are ignored)')
    args = parser.parse_args()
    if args.claude_hook:
        run_as_claude_hook()
        return
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    creator = GitWorktreeCreator(args)
    creator.run()

if __name__ == '__main__':
    main()