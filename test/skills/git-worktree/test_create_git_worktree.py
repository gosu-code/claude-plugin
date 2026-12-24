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
Unit tests for create_git_worktree.py

Tests the GitWorktreeCreator class functionality including:
- Branch name generation and uniqueness
- Worktree path finding
- File copying (git-ignored, staged, modified, untracked)
- Symlink creation
- Command execution
"""

import fcntl
import unittest
import tempfile
import shutil
import subprocess
import json
import os
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock, call
import sys
import argparse


# Add the scripts directory to the path
script_path = Path(__file__).parent.parent.parent.parent / "plugins" / "gosu-mcp-core" / "skills" / "git-worktree" / "scripts"
sys.path.insert(0, str(script_path))

# Import the module under test
from create_git_worktree import GitWorktreeCreator, _parse_worktree_list, _try_clonefile


class TestGitWorktreeCreator(unittest.TestCase):
    """Test suite for GitWorktreeCreator class"""

    def setUp(self):
        """Set up test fixtures"""
        self.temp_dir = tempfile.mkdtemp()
        self.main_workspace = Path(self.temp_dir) / "main_workspace"
        self.main_workspace.mkdir()

        # Initialize a git repo in the temp directory
        subprocess.run(['git', 'init'], cwd=self.main_workspace, capture_output=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=self.main_workspace, capture_output=True)
        subprocess.run(['git', 'config', 'user.name', 'Test User'], cwd=self.main_workspace, capture_output=True)

        # Create initial commit
        test_file = self.main_workspace / "README.md"
        test_file.write_text("# Test Repo")
        subprocess.run(['git', 'add', 'README.md'], cwd=self.main_workspace, capture_output=True)
        subprocess.run(['git', 'commit', '-m', 'Initial commit'], cwd=self.main_workspace, capture_output=True)

    def tearDown(self):
        """Clean up test fixtures"""
        shutil.rmtree(self.temp_dir)

    def create_mock_args(self, **kwargs):
        """Helper to create mock arguments"""
        defaults = {
            'prompt': [],
            'branch': None,
            'worktree': None,
            'base_branch': None,
            'agent_user': None,
            'copy_staged': True,
            'copy_modified': False,
            'copy_untracked': False,
            'worktree_parent_dir': str(self.temp_dir),
            'verbose': False
        }
        defaults.update(kwargs)
        return argparse.Namespace(**defaults)

    def test_initialization(self):
        """Test GitWorktreeCreator initialization"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            self.assertEqual(creator.main_workspace, Path(self.main_workspace))
            self.assertEqual(creator.worktree_parent_dir, Path(self.temp_dir))
            self.assertEqual(creator.branch_name, "agent/default-branch-name")

    def test_generate_branch_name_simple(self):
        """Test branch name generation from simple prompt"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            branch_name = creator.generate_branch_name("clean up todos comment")
            self.assertEqual(branch_name, "agent/clean-todos-comment")

    def test_generate_branch_name_with_short_words(self):
        """Test branch name generation filters out short words"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            branch_name = creator.generate_branch_name("fix a bug in the api")
            # Takes first 3 meaningful words (length > 2): fix, bug, the
            self.assertEqual(branch_name, "agent/fix-bug-the")

    def test_generate_branch_name_with_special_chars(self):
        """Test branch name generation with special characters"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            branch_name = creator.generate_branch_name("refactor API-errors & warnings")
            self.assertEqual(branch_name, "agent/refactor-api-errors")

    def test_generate_branch_name_empty_prompt(self):
        """Test branch name generation with empty prompt"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            branch_name = creator.generate_branch_name("")
            self.assertEqual(branch_name, "agent/task")

    def test_make_branch_unique_no_conflict(self):
        """Test make_branch_unique with no conflicts"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Mock run_command to return no matching branch
            with patch.object(creator, 'run_command') as mock_cmd:
                mock_result = Mock()
                mock_result.returncode = 0
                mock_result.stdout = ""
                mock_cmd.return_value = mock_result

                result = creator.make_branch_unique("agent/test-branch")
                self.assertEqual(result, "agent/test-branch")

    def test_make_branch_unique_with_conflict(self):
        """Test make_branch_unique with existing branch"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Mock run_command to simulate existing branch
            with patch.object(creator, 'run_command') as mock_cmd:
                def mock_return(cmd, check=True):
                    result = Mock()
                    result.returncode = 0
                    if "agent/test-branch-1" in cmd:
                        result.stdout = ""
                    else:
                        result.stdout = "agent/test-branch"
                    return result

                mock_cmd.side_effect = mock_return

                result = creator.make_branch_unique("agent/test-branch")
                self.assertEqual(result, "agent/test-branch-1")

    def test_find_unique_worktree_path_no_conflict(self):
        """Test find_unique_worktree_path with no conflicts"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Mock run_command to return empty worktree list
            with patch.object(creator, 'run_command') as mock_cmd:
                mock_result = Mock()
                mock_result.returncode = 0
                mock_result.stdout = ""
                mock_cmd.return_value = mock_result

                base_path = str(Path(self.temp_dir) / "worktree-agent-no1")
                result = creator.find_unique_worktree_path(base_path)
                self.assertEqual(result, str(Path(self.temp_dir) / "worktree-agent-no1"))

    def test_find_unique_worktree_path_with_conflict(self):
        """Test find_unique_worktree_path with existing worktree"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create an existing worktree directory
            existing_dir = Path(self.temp_dir) / "worktree-agent-no1"
            existing_dir.mkdir()

            # Mock run_command to return existing worktree
            with patch.object(creator, 'run_command') as mock_cmd:
                mock_result = Mock()
                mock_result.returncode = 0
                mock_result.stdout = f"{existing_dir} abc123 [main]\n"
                mock_cmd.return_value = mock_result

                base_path = str(Path(self.temp_dir) / "worktree-agent-no1")
                result = creator.find_unique_worktree_path(base_path)
                self.assertEqual(result, str(Path(self.temp_dir) / "worktree-agent-no2"))

    def test_find_unique_worktree_path_extracts_number(self):
        """Test find_unique_worktree_path correctly extracts and increments numbers"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                mock_result = Mock()
                mock_result.returncode = 0
                mock_result.stdout = ""
                mock_cmd.return_value = mock_result

                # Test with path containing no5
                base_path = str(Path(self.temp_dir) / "worktree-agent-no5")
                result = creator.find_unique_worktree_path(base_path)
                self.assertEqual(result, str(Path(self.temp_dir) / "worktree-agent-no5"))

    def test_run_command_success(self):
        """Test run_command with successful execution"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            result = creator.run_command("echo 'test'")
            self.assertEqual(result.returncode, 0)
            self.assertIn("test", result.stdout)

    def test_run_command_failure(self):
        """Test run_command with failed execution"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with self.assertRaises(subprocess.CalledProcessError):
                creator.run_command("false")

    def test_run_command_no_check(self):
        """Test run_command with check=False"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            result = creator.run_command("false", check=False)
            self.assertNotEqual(result.returncode, 0)

    def test_copy_git_ignored_files_directories(self):
        """Test copy_git_ignored_files with directories"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Create node_modules directory in main workspace
            node_modules = self.main_workspace / "node_modules"
            node_modules.mkdir()
            (node_modules / "package1").mkdir()
            (node_modules / "package1" / "index.js").write_text("console.log('test');")

            creator.copy_git_ignored_files()

            # Verify directory was copied
            copied_dir = worktree_dir / "node_modules"
            self.assertTrue(copied_dir.exists())
            self.assertTrue((copied_dir / "package1" / "index.js").exists())

    def test_copy_git_ignored_files_single_files(self):
        """Test copy_git_ignored_files with single files"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Create .env file in main workspace
            env_file = self.main_workspace / ".env"
            env_file.write_text("API_KEY=secret")

            creator.copy_git_ignored_files()

            # Verify file was copied
            copied_file = worktree_dir / ".env"
            self.assertTrue(copied_file.exists())
            self.assertEqual(copied_file.read_text(), "API_KEY=secret")

    def test_copy_git_ignored_files_avoids_git_dir(self):
        """Test copy_git_ignored_files doesn't traverse .git"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Create a file matching our pattern inside .git (should not be copied)
            git_dir = self.main_workspace / ".git"
            git_dir.mkdir(exist_ok=True)
            (git_dir / ".env").write_text("SHOULD_NOT_COPY=true")

            with patch.object(creator, 'copy_git_ignored_files', wraps=creator.copy_git_ignored_files):
                creator.copy_git_ignored_files()

            # Verify the .env from .git was not copied
            copied_file = worktree_dir / ".git" / ".env"
            self.assertFalse(copied_file.exists())

    def test_copy_git_ignored_files_nested_structure(self):
        """Test copy_git_ignored_files preserves directory structure to depth 5.

        The enumeration walk explores up to 5 directory levels (deep
        monorepos); entries nested beyond that are intentionally not
        picked up.
        """
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # 1 subdir deep — well within the scan range
            subdir = self.main_workspace / "subdir"
            subdir.mkdir()
            (subdir / ".env").write_text("SHALLOW=true")

            # 4 subdirs deep — still within the depth-5 walk
            deep = self.main_workspace / "l1" / "l2" / "l3" / "l4"
            deep.mkdir(parents=True)
            (deep / ".env").write_text("DEEP=true")

            # 5 subdirs deep — beyond the scan range
            too_deep = deep / "l5"
            too_deep.mkdir()
            (too_deep / ".env").write_text("TOO_DEEP=true")

            creator.copy_git_ignored_files()

            shallow_copy = worktree_dir / "subdir" / ".env"
            self.assertTrue(shallow_copy.exists())
            self.assertEqual(shallow_copy.read_text(), "SHALLOW=true")

            deep_copy = worktree_dir / "l1" / "l2" / "l3" / "l4" / ".env"
            self.assertTrue(deep_copy.exists(), "Files up to 4 subdirs deep should be picked up")
            self.assertEqual(deep_copy.read_text(), "DEEP=true")

            too_deep_copy = worktree_dir / "l1" / "l2" / "l3" / "l4" / "l5" / ".env"
            self.assertFalse(too_deep_copy.exists(), "Files deeper than the depth-5 walk should not be picked up")

    def test_link_tree_clonefile_independence(self):
        """_link_tree prefers clonefile on macOS; the clone is CoW-independent."""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            src = self.main_workspace / "tree_src"
            (src / "nested").mkdir(parents=True)
            (src / "nested" / "file.txt").write_text("original")
            (src / "top.txt").write_text("top")

            dst = Path(self.temp_dir) / "tree_dst"
            mode = creator._link_tree(src, dst)

            # Contents must match regardless of the strategy used
            self.assertEqual((dst / "nested" / "file.txt").read_text(), "original")
            self.assertEqual((dst / "top.txt").read_text(), "top")

            # Only assert the clone path when the temp filesystem actually
            # supports clonefile (TMPDIR may point at a non-APFS mount).
            probe_src = Path(self.temp_dir) / "clone_probe_src"
            probe_src.write_text("probe")
            if _try_clonefile(probe_src, Path(self.temp_dir) / "clone_probe_dst"):
                self.assertEqual(mode, 'cloned', "clonefile should be preferred when supported")

            if mode == 'cloned':
                # In-place write in the clone must not leak back to the source
                with open(dst / "nested" / "file.txt", 'a') as f:
                    f.write("-worktree-edit")
                self.assertEqual((src / "nested" / "file.txt").read_text(), "original")

    def test_symlink_children_layout(self):
        """Symlink-children tier: packages symlinked, dot-entries materialized, .cache skipped."""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            node_modules = self.main_workspace / "node_modules"
            (node_modules / "pkg-a").mkdir(parents=True)
            (node_modules / "pkg-a" / "index.js").write_text("module.exports = 1;")
            (node_modules / "@scope" / "pkg-b").mkdir(parents=True)
            (node_modules / "@scope" / "pkg-b" / "index.js").write_text("module.exports = 2;")
            bin_dir = node_modules / ".bin"
            bin_dir.mkdir()
            (bin_dir / "tool").symlink_to("../pkg-a/index.js")
            cache_dir = node_modules / ".cache"
            cache_dir.mkdir()
            (cache_dir / "junk.txt").write_text("cache junk")
            (node_modules / ".package-lock.json").write_text("{}")

            # Force the symlink-children tier by disabling clonefile
            with patch('create_git_worktree._try_clonefile', return_value=False):
                creator.copy_git_ignored_files()

            wt_nm = worktree_dir / "node_modules"
            self.assertTrue(wt_nm.is_dir())
            self.assertFalse(wt_nm.is_symlink(), "node_modules itself must be a real dir")

            pkg_a = wt_nm / "pkg-a"
            self.assertTrue(pkg_a.is_symlink(), "top-level packages should be symlinks")
            self.assertEqual(pkg_a.resolve(), (node_modules / "pkg-a").resolve())
            self.assertEqual((pkg_a / "index.js").read_text(), "module.exports = 1;")

            scope = wt_nm / "@scope"
            self.assertFalse(scope.is_symlink(), "@scope dirs must be real dirs")
            self.assertTrue((scope / "pkg-b").is_symlink(), "scoped packages should be symlinks")
            self.assertEqual((scope / "pkg-b" / "index.js").read_text(), "module.exports = 2;")

            wt_bin = wt_nm / ".bin"
            self.assertTrue(wt_bin.is_dir())
            self.assertFalse(wt_bin.is_symlink(), ".bin must not be symlinked to the main workspace")
            self.assertTrue((wt_bin / "tool").is_symlink(), "relative .bin shims should be preserved")

            self.assertFalse((wt_nm / ".cache").exists(), ".cache should be skipped entirely")

            lock = wt_nm / ".package-lock.json"
            self.assertTrue(lock.is_file())
            self.assertFalse(lock.is_symlink(), "metadata files must not be symlinked")

    def test_symlink_strategy_for_venv_and_vendor(self):
        """vendor gets per-package symlinks, .venv keeps real directories."""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            venv = self.main_workspace / ".venv"
            (venv / "lib" / "python3.12" / "site-packages").mkdir(parents=True)
            (venv / "pyvenv.cfg").write_text("home = /usr/bin")
            vendor = self.main_workspace / "vendor"
            (vendor / "github.com").mkdir(parents=True)
            (vendor / "github.com" / "mod.go").write_text("package mod")

            with patch('create_git_worktree._try_clonefile', return_value=False):
                creator.copy_git_ignored_files()

            wt_venv = worktree_dir / ".venv"
            self.assertTrue(wt_venv.is_dir())
            self.assertFalse(wt_venv.is_symlink())
            self.assertFalse((wt_venv / "lib").is_symlink(), ".venv dirs must not be symlinks")
            cfg = wt_venv / "pyvenv.cfg"
            self.assertTrue(cfg.is_file())
            self.assertFalse(cfg.is_symlink(), "pyvenv.cfg must not be symlinked")

            wt_vendor = worktree_dir / "vendor"
            self.assertFalse(wt_vendor.is_symlink())
            self.assertTrue((wt_vendor / "github.com").is_symlink(), "vendor children should be symlinks")
            self.assertEqual((wt_vendor / "github.com" / "mod.go").read_text(), "package mod")

    def test_parallel_materialization_all_targets(self):
        """Concurrent materialization still covers every enumerated target."""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            (self.main_workspace / "node_modules" / "pkg").mkdir(parents=True)
            (self.main_workspace / "node_modules" / "pkg" / "index.js").write_text("1")
            (self.main_workspace / "packages" / "app1" / "node_modules" / "dep").mkdir(parents=True)
            (self.main_workspace / "packages" / "app1" / "node_modules" / "dep" / "index.js").write_text("2")
            (self.main_workspace / "packages" / "app2" / ".venv" / "lib").mkdir(parents=True)
            (self.main_workspace / "packages" / "app2" / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin")
            (self.main_workspace / ".env").write_text("KEY=value")

            creator.copy_git_ignored_files()

            self.assertTrue((worktree_dir / "node_modules" / "pkg" / "index.js").exists())
            self.assertTrue((worktree_dir / "packages" / "app1" / "node_modules" / "dep" / "index.js").exists())
            self.assertTrue((worktree_dir / "packages" / "app2" / ".venv" / "lib").exists())
            self.assertEqual((worktree_dir / ".env").read_text(), "KEY=value")

    def test_symlink_children_preserves_symlink_entries(self):
        """pnpm-style top-level symlink entries are recreated verbatim (incl. broken ones)."""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            node_modules = self.main_workspace / "node_modules"
            real_pkg = node_modules / ".pnpm" / "pkg-c@1.0.0" / "node_modules" / "pkg-c"
            real_pkg.mkdir(parents=True)
            (real_pkg / "index.js").write_text("module.exports = 3;")
            (node_modules / "pkg-c").symlink_to(".pnpm/pkg-c@1.0.0/node_modules/pkg-c")
            (node_modules / "dangling").symlink_to("does-not-exist")
            with patch('create_git_worktree._try_clonefile', return_value=False):
                creator.copy_git_ignored_files()

            wt_nm = worktree_dir / "node_modules"
            pkg_c = wt_nm / "pkg-c"
            self.assertTrue(pkg_c.is_symlink())
            self.assertEqual(os.readlink(pkg_c), ".pnpm/pkg-c@1.0.0/node_modules/pkg-c",
                             "relative symlink target must be recreated verbatim")
            # Resolves inside THIS worktree because .pnpm was hard-linked in
            self.assertEqual((pkg_c / "index.js").read_text(), "module.exports = 3;")

            dangling = wt_nm / "dangling"
            self.assertTrue(dangling.is_symlink(), "broken symlinks should be recreated, not dropped")
            self.assertEqual(os.readlink(dangling), "does-not-exist")

    def test_symlink_children_per_child_fallback(self):
        """A failing symlink for one child falls back to hard-link/copy; siblings unaffected."""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            node_modules = self.main_workspace / "node_modules"
            for name in ("pkg-good", "pkg-bad"):
                (node_modules / name).mkdir(parents=True)
                (node_modules / name / "index.js").write_text(f"// {name}")

            real_symlink_to = Path.symlink_to

            def flaky_symlink_to(path_self, target, *fn_args, **fn_kwargs):
                if path_self.name == 'pkg-bad':
                    raise OSError("simulated symlink failure")
                return real_symlink_to(path_self, target, *fn_args, **fn_kwargs)

            with patch('create_git_worktree._try_clonefile', return_value=False), \
                 patch.object(Path, 'symlink_to', flaky_symlink_to):
                creator.copy_git_ignored_files()

            wt_nm = worktree_dir / "node_modules"
            good = wt_nm / "pkg-good"
            self.assertTrue(good.is_symlink(), "healthy siblings must still be symlinked")
            bad = wt_nm / "pkg-bad"
            self.assertTrue(bad.exists(), "failed child must be materialized via fallback")
            self.assertFalse(bad.is_symlink())
            self.assertEqual((bad / "index.js").read_text(), "// pkg-bad")

    def test_parallel_materialization_failure_isolation(self):
        """One failing target must not prevent other targets from materializing."""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            (self.main_workspace / "node_modules" / "pkg").mkdir(parents=True)
            (self.main_workspace / "node_modules" / "pkg" / "index.js").write_text("1")
            (self.main_workspace / ".env").write_text("KEY=value")

            real_materialize = GitWorktreeCreator._materialize_ignored_target

            def flaky_materialize(creator_self, src):
                if src.name == '.env':
                    raise OSError("simulated target failure")
                return real_materialize(creator_self, src)

            with patch.object(GitWorktreeCreator, '_materialize_ignored_target', flaky_materialize), \
                 self.assertLogs('create_git_worktree', level='WARNING') as logs:
                creator.copy_git_ignored_files()

            self.assertTrue(any("Failed to materialize" in line for line in logs.output))
            self.assertTrue((worktree_dir / "node_modules" / "pkg" / "index.js").exists(),
                            "other targets must still be materialized")
            self.assertFalse((worktree_dir / ".env").exists())

    def test_tracked_dep_dir_is_skipped(self):
        """A git-tracked vendor/ must not be clobbered by dep-dir materialization."""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            vendor = self.main_workspace / "vendor" / "github.com" / "dep"
            vendor.mkdir(parents=True)
            (vendor / "mod.go").write_text("package dep")
            subprocess.run(['git', 'add', 'vendor'], cwd=self.main_workspace,
                           capture_output=True, check=True)
            subprocess.run(['git', 'commit', '-m', 'vendor deps'], cwd=self.main_workspace,
                           capture_output=True, check=True)
            # An ignored dep dir alongside it must still be materialized
            (self.main_workspace / "node_modules" / "pkg").mkdir(parents=True)

            creator.copy_git_ignored_files()

            self.assertFalse((worktree_dir / "vendor").exists(),
                             "tracked vendor/ comes from the checkout, not from materialization")
            self.assertTrue((worktree_dir / "node_modules" / "pkg").exists())

    def test_untracked_user_code_never_symlinked(self):
        """User-code materialization must never symlink into the main workspace."""
        args = self.create_mock_args(copy_untracked=True)

        orig_dir = Path.cwd()
        try:
            os.chdir(self.main_workspace)
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            feature = self.main_workspace / "feature_dir" / "sub"
            feature.mkdir(parents=True)
            (feature / "a.py").write_text("print('a')")

            with patch('create_git_worktree._try_clonefile', return_value=False):
                creator.copy_untracked_files()

            copied = worktree_dir / "feature_dir"
            self.assertTrue((copied / "sub" / "a.py").exists())
            for path in [copied] + list(copied.rglob("*")):
                self.assertFalse(path.is_symlink(),
                                 f"user code must not be symlinked: {path}")
                self.assertTrue(str(Path(os.path.realpath(path))).startswith(str(worktree_dir.resolve())),
                                f"user code must stay inside the worktree: {path}")
        finally:
            os.chdir(orig_dir)

    def test_create_symlinks(self):
        """Test create_symlinks functionality"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Create .claude/settings.local.json in main workspace
            claude_dir = self.main_workspace / ".claude"
            claude_dir.mkdir()
            settings_file = claude_dir / "settings.local.json"
            settings_file.write_text('{"key": "value"}')

            creator.create_symlinks()

            # Verify symlink was created
            symlink = worktree_dir / ".claude" / "settings.local.json"
            self.assertTrue(symlink.is_symlink())
            self.assertEqual(symlink.resolve(), settings_file.resolve())

    def test_create_symlinks_no_claude_dir(self):
        """Test create_symlinks when .claude directory doesn't exist"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Don't create .claude directory
            # This should not raise an error
            creator.create_symlinks()

            # Verify no symlink was created
            symlink = worktree_dir / ".claude" / "settings.local.json"
            self.assertFalse(symlink.exists())

    def test_create_symlinks_replaces_existing(self):
        """Test create_symlinks replaces existing symlink"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Create .claude/settings.local.json in main workspace
            claude_dir = self.main_workspace / ".claude"
            claude_dir.mkdir()
            settings_file = claude_dir / "settings.local.json"
            settings_file.write_text('{"key": "value"}')

            # Create existing symlink
            worktree_claude = worktree_dir / ".claude"
            worktree_claude.mkdir()
            existing_symlink = worktree_claude / "settings.local.json"
            existing_symlink.write_text("old content")

            creator.create_symlinks()

            # Verify symlink was replaced
            self.assertTrue(existing_symlink.is_symlink())
            self.assertEqual(existing_symlink.resolve(), settings_file.resolve())

    def test_set_ownership(self):
        """Test set_ownership runs chown when target user differs from current"""
        args = self.create_mock_args(agent_user='testuser')
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Fake pwd entry whose uid/gid differ from the test runner so the
            # short-circuit doesn't trip.
            fake_entry = Mock()
            fake_entry.pw_uid = 999999
            fake_entry.pw_gid = 999999

            with patch('create_git_worktree.pwd.getpwnam', return_value=fake_entry), \
                 patch.object(creator, 'run_command') as mock_cmd:
                creator.set_ownership()

                mock_cmd.assert_called_once()
                call_args = mock_cmd.call_args[0][0]
                self.assertIn("chown", call_args)
                self.assertIn("testuser", call_args)
                self.assertIn(str(worktree_dir), call_args)

    def test_set_ownership_skipped_when_current_user(self):
        """Test set_ownership short-circuits when target uid/gid match the runner"""
        args = self.create_mock_args(agent_user='testuser')
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Fake pwd entry that *matches* the current effective ids — chown
            # should be skipped because the worktree is already owned correctly.
            fake_entry = Mock()
            fake_entry.pw_uid = os.geteuid()
            fake_entry.pw_gid = os.getegid()

            with patch('create_git_worktree.pwd.getpwnam', return_value=fake_entry), \
                 patch.object(creator, 'run_command') as mock_cmd:
                creator.set_ownership()
                mock_cmd.assert_not_called()

    def test_set_ownership_unknown_user(self):
        """Test set_ownership warns and skips when --agent-user is unknown"""
        args = self.create_mock_args(agent_user='definitely-not-a-real-user-xyz')
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            with patch.object(creator, 'run_command') as mock_cmd:
                creator.set_ownership()
                mock_cmd.assert_not_called()

    def test_set_ownership_no_user(self):
        """Test set_ownership with no user specified"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            with patch.object(creator, 'run_command') as mock_cmd:
                creator.set_ownership()

                # Verify chown was not called
                mock_cmd.assert_not_called()

    def test_copy_staged_files(self):
        """Test copy_staged_files functionality"""
        args = self.create_mock_args()

        # Save original directory
        orig_dir = Path.cwd()
        try:
            # Change to main workspace directory
            import os
            os.chdir(self.main_workspace)

            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Create and stage a file
            test_file = self.main_workspace / "staged.txt"
            test_file.write_text("staged content")
            result = subprocess.run(['git', 'add', 'staged.txt'], cwd=self.main_workspace, capture_output=True)

            # Only test if git add succeeded
            if result.returncode == 0:
                creator.copy_staged_files()

                # Verify file was copied
                copied_file = worktree_dir / "staged.txt"
                self.assertTrue(copied_file.exists())
                self.assertEqual(copied_file.read_text(), "staged content")
            else:
                # Git operations not available, skip test verification
                pass
        finally:
            # Restore original directory
            import os
            os.chdir(orig_dir)

    def test_copy_non_staged_modified_files(self):
        """Test copy_non_staged_modified_files functionality"""
        args = self.create_mock_args()

        # Save original directory
        orig_dir = Path.cwd()
        try:
            # Change to main workspace directory
            import os
            os.chdir(self.main_workspace)

            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Modify existing file
            readme = self.main_workspace / "README.md"
            readme.write_text("# Modified content")

            # Check if file shows as modified
            result = subprocess.run(['git', 'diff', '--name-only'],
                                  cwd=self.main_workspace,
                                  capture_output=True,
                                  text=True)

            if result.returncode == 0 and "README.md" in result.stdout:
                creator.copy_non_staged_modified_files()

                # Verify file was copied
                copied_file = worktree_dir / "README.md"
                self.assertTrue(copied_file.exists())
                self.assertEqual(copied_file.read_text(), "# Modified content")
            else:
                # Git operations not available or file not modified, skip test verification
                pass
        finally:
            # Restore original directory
            import os
            os.chdir(orig_dir)

    def test_copy_untracked_files(self):
        """Test copy_untracked_files functionality"""
        args = self.create_mock_args()

        # Save original directory
        orig_dir = Path.cwd()
        try:
            # Change to main workspace directory
            import os
            os.chdir(self.main_workspace)

            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Create untracked file
            untracked = self.main_workspace / "untracked.txt"
            untracked.write_text("untracked content")

            # Verify file is untracked
            result = subprocess.run(['git', 'ls-files', '--others', '--exclude-standard'],
                                  cwd=self.main_workspace,
                                  capture_output=True,
                                  text=True)

            if result.returncode == 0 and "untracked.txt" in result.stdout:
                creator.copy_untracked_files()

                # Verify file was copied
                copied_file = worktree_dir / "untracked.txt"
                self.assertTrue(copied_file.exists())
                self.assertEqual(copied_file.read_text(), "untracked content")
            else:
                # Git operations not available or file not untracked, skip test verification
                pass
        finally:
            # Restore original directory
            import os
            os.chdir(orig_dir)

    def test_copy_untracked_files_directory(self):
        """Test copy_untracked_files with directory"""
        args = self.create_mock_args()

        # Save original directory
        orig_dir = Path.cwd()
        try:
            # Change to main workspace directory
            import os
            os.chdir(self.main_workspace)

            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            creator.worktree_dir = worktree_dir

            # Create untracked directory with files
            untracked_dir = self.main_workspace / "untracked_dir"
            untracked_dir.mkdir()
            (untracked_dir / "file.txt").write_text("content")

            # Verify files are untracked
            result = subprocess.run(['git', 'ls-files', '--others', '--exclude-standard'],
                                  cwd=self.main_workspace,
                                  capture_output=True,
                                  text=True)

            if result.returncode == 0 and "untracked_dir" in result.stdout:
                creator.copy_untracked_files()

                # Verify directory was copied
                copied_dir = worktree_dir / "untracked_dir"
                self.assertTrue(copied_dir.exists())
                self.assertTrue((copied_dir / "file.txt").exists())
            else:
                # Git operations not available or dir not untracked, skip test verification
                pass
        finally:
            # Restore original directory
            import os
            os.chdir(orig_dir)

    def test_verify_worktree_git_status(self):
        """Test verify_worktree checks git status"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory with git
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            subprocess.run(['git', 'init'], cwd=worktree_dir, capture_output=True)
            creator.worktree_dir = worktree_dir

            # Should not raise an error
            creator.verify_worktree()

    def test_verify_worktree_with_go_work(self):
        """Test verify_worktree checks go work sync"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory with git
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            subprocess.run(['git', 'init'], cwd=worktree_dir, capture_output=True)

            # Create go.work file
            (worktree_dir / "go.work").write_text("go 1.21\n")
            creator.worktree_dir = worktree_dir

            # Should not raise an error (go work sync might fail but that's ok)
            creator.verify_worktree()

    def test_verify_worktree_with_package_json(self):
        """Test verify_worktree checks npm version"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Create a mock worktree directory with git
            worktree_dir = Path(self.temp_dir) / "test_worktree"
            worktree_dir.mkdir()
            subprocess.run(['git', 'init'], cwd=worktree_dir, capture_output=True)

            # Create package.json file
            (worktree_dir / "package.json").write_text('{"name": "test"}')
            creator.worktree_dir = worktree_dir

            # Should not raise an error (npm might not be available but that's ok)
            creator.verify_worktree()

    def test_create_worktree_with_existing_worktree(self):
        """Test create_worktree with existing worktree argument"""
        existing_worktree = Path(self.temp_dir) / "existing_worktree"
        existing_worktree.mkdir()

        args = self.create_mock_args(worktree=str(existing_worktree))
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            creator.create_worktree()

            # Verify worktree_dir was set to existing directory
            self.assertEqual(creator.worktree_dir, existing_worktree)

    def test_create_worktree_with_branch(self):
        """Test create_worktree with specified branch"""
        args = self.create_mock_args(branch='feature/test-branch')
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                # Mock git commands with appropriate responses
                def mock_run(cmd, cwd=None, check=True):
                    mock_result = Mock()
                    mock_result.returncode = 0
                    if 'git worktree list' in cmd:
                        # Return the worktree in the list
                        mock_result.stdout = f"{Path(self.temp_dir) / 'worktree-agent-no1'} abc123 [feature/test-branch]\n"
                    else:
                        mock_result.stdout = ""
                    return mock_result

                mock_cmd.side_effect = mock_run

                with patch.object(creator, 'find_unique_worktree_path') as mock_find:
                    mock_find.return_value = str(Path(self.temp_dir) / "worktree-agent-no1")

                    creator.create_worktree()

                    # Verify branch name was set
                    self.assertEqual(creator.branch_name, 'feature/test-branch')

    def test_create_worktree_generates_branch_from_prompt(self):
        """Test create_worktree generates branch name from prompt"""
        args = self.create_mock_args(prompt=['fix', 'critical', 'bug'])
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                # Mock git commands with appropriate responses
                def mock_run(cmd, cwd=None, check=True):
                    mock_result = Mock()
                    mock_result.returncode = 0
                    if 'git worktree list' in cmd:
                        # Return the worktree in the list
                        mock_result.stdout = f"{Path(self.temp_dir) / 'worktree-agent-no1'} abc123 [agent/fix-critical-bug]\n"
                    else:
                        mock_result.stdout = ""
                    return mock_result

                mock_cmd.side_effect = mock_run

                with patch.object(creator, 'find_unique_worktree_path') as mock_find:
                    mock_find.return_value = str(Path(self.temp_dir) / "worktree-agent-no1")

                    creator.create_worktree()

                    # Verify branch name was generated from prompt
                    self.assertEqual(creator.branch_name, 'agent/fix-critical-bug')

    # ==================== Base Branch Resolution Tests ====================

    def test_resolve_base_branch_local_exists(self):
        """Test resolve_base_branch when branch exists locally"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            # Mock git branch --list to show branch exists locally
            with patch.object(creator, 'run_command') as mock_cmd:
                mock_result = Mock()
                mock_result.returncode = 0
                mock_result.stdout = "  develop\n"
                mock_cmd.return_value = mock_result

                result = creator.resolve_base_branch('develop')

                self.assertEqual(result, 'develop')
                mock_cmd.assert_called_once_with('git branch --list develop', cwd=creator.main_workspace, check=False)

    def test_resolve_base_branch_remote_exists(self):
        """Test resolve_base_branch when branch exists on remote"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                def mock_run(cmd, **kwargs):
                    mock_result = Mock()
                    mock_result.returncode = 0
                    if 'git branch --list develop' in cmd:
                        mock_result.stdout = ""  # Not local
                    elif 'git branch -r --list origin/develop' in cmd:
                        mock_result.stdout = "  origin/develop\n"  # On remote
                    elif 'git fetch origin develop' in cmd:
                        mock_result.stdout = "Fetched develop"
                    return mock_result

                mock_cmd.side_effect = mock_run

                result = creator.resolve_base_branch('develop')

                self.assertEqual(result, 'origin/develop')
                self.assertEqual(mock_cmd.call_count, 3)

    def test_resolve_base_branch_not_found(self):
        """Test resolve_base_branch when branch doesn't exist"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                def mock_run(cmd, **kwargs):
                    mock_result = Mock()
                    mock_result.returncode = 0
                    mock_result.stdout = ""  # Branch not found
                    return mock_result

                mock_cmd.side_effect = mock_run

                with self.assertRaises(Exception) as context:
                    creator.resolve_base_branch('nonexistent')

                # Accept either error message (depends on whether remote is configured)
                error_msg = str(context.exception)
                self.assertTrue(
                    "not found locally or on remote" in error_msg or
                    "not found locally and no remote" in error_msg
                )

    def test_resolve_base_branch_with_origin_prefix(self):
        """Test resolve_base_branch when user provides 'origin/develop'"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                mock_result = Mock()
                mock_result.returncode = 0
                mock_result.stdout = "  develop\n"
                mock_cmd.return_value = mock_result

                result = creator.resolve_base_branch('origin/develop')

                # Should normalize to just 'develop'
                self.assertEqual(result, 'develop')
                mock_cmd.assert_called_once_with('git branch --list develop', cwd=creator.main_workspace, check=False)

    def test_resolve_base_branch_fetch_failure(self):
        """Test resolve_base_branch when fetch fails"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                def mock_run(cmd, **kwargs):
                    mock_result = Mock()
                    mock_result.returncode = 0
                    if 'git branch --list develop' in cmd:
                        mock_result.stdout = ""
                    elif 'git branch -r --list origin/develop' in cmd:
                        mock_result.stdout = "  origin/develop\n"
                    elif 'git fetch origin develop' in cmd:
                        raise subprocess.CalledProcessError(1, cmd, stderr="Network error")
                    return mock_result

                mock_cmd.side_effect = mock_run

                with self.assertRaises(Exception) as context:
                    creator.resolve_base_branch('develop')

                self.assertIn("Failed to fetch branch", str(context.exception))

    def test_resolve_base_branch_no_remote(self):
        """Test resolve_base_branch when no remote is configured"""
        args = self.create_mock_args()
        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                def mock_run(cmd, **kwargs):
                    mock_result = Mock()
                    if 'git remote' in cmd:
                        mock_result.returncode = 0
                        mock_result.stdout = ""  # No remotes
                    else:
                        mock_result.returncode = 0
                        mock_result.stdout = ""  # Branch not found locally
                    return mock_result

                mock_cmd.side_effect = mock_run

                with self.assertRaises(Exception) as context:
                    creator.resolve_base_branch('develop')

                self.assertIn("no remote 'origin' configured", str(context.exception))

    def test_create_worktree_with_base_branch(self):
        """Test create_worktree with base branch specified"""
        args = self.create_mock_args(
            branch='feature/new-api',
            base_branch='develop'
        )

        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                def mock_run(cmd, **kwargs):
                    mock_result = Mock()
                    mock_result.returncode = 0
                    if 'git branch --list feature/new-api' in cmd:
                        mock_result.stdout = ""  # Branch unique
                    elif 'git branch --list develop' in cmd:
                        mock_result.stdout = "  develop\n"  # Base exists locally
                    elif 'git worktree add' in cmd:
                        mock_result.stdout = "Preparing worktree"
                    elif 'git worktree list' in cmd:
                        mock_result.stdout = f"{creator.worktree_dir}\n"
                    return mock_result

                mock_cmd.side_effect = mock_run

                with patch.object(creator, 'find_unique_worktree_path') as mock_find:
                    mock_find.return_value = str(Path(self.temp_dir) / "worktree-agent-no1")

                    creator.create_worktree()

                    # Verify worktree add was called with base branch
                    worktree_add_calls = [call for call in mock_cmd.call_args_list if 'git worktree add' in str(call)]
                    self.assertEqual(len(worktree_add_calls), 1)
                    self.assertIn('develop', str(worktree_add_calls[0]))

    def test_create_worktree_without_base_branch(self):
        """Test backward compatibility: create_worktree without base branch"""
        args = self.create_mock_args(branch='feature/test')

        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                def mock_run(cmd, **kwargs):
                    mock_result = Mock()
                    mock_result.returncode = 0
                    if 'git branch --list feature/test' in cmd:
                        mock_result.stdout = ""
                    elif 'git worktree add' in cmd:
                        mock_result.stdout = "Preparing worktree"
                    elif 'git worktree list' in cmd:
                        mock_result.stdout = f"{creator.worktree_dir}\n"
                    return mock_result

                mock_cmd.side_effect = mock_run

                with patch.object(creator, 'find_unique_worktree_path') as mock_find:
                    mock_find.return_value = str(Path(self.temp_dir) / "worktree-agent-no1")

                    creator.create_worktree()

                    # Verify worktree add was called without base branch
                    worktree_add_calls = [call for call in mock_cmd.call_args_list if 'git worktree add' in str(call)]
                    self.assertEqual(len(worktree_add_calls), 1)
                    # Should not have a third argument (base ref)
                    cmd_str = str(worktree_add_calls[0])
                    # Count tokens: should be "git worktree add -b <branch> <path>" (no base ref)
                    self.assertNotIn('develop', cmd_str)
                    self.assertNotIn('origin/', cmd_str)

    def test_create_worktree_base_branch_invalid(self):
        """Test create_worktree with invalid base branch"""
        args = self.create_mock_args(
            branch='feature/test',
            base_branch='invalid-branch'
        )

        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)

            with patch.object(creator, 'run_command') as mock_cmd:
                def mock_run(cmd, **kwargs):
                    mock_result = Mock()
                    mock_result.returncode = 0
                    mock_result.stdout = ""  # Branch not found
                    return mock_result

                mock_cmd.side_effect = mock_run

                with patch.object(creator, 'find_unique_worktree_path') as mock_find:
                    mock_find.return_value = str(Path(self.temp_dir) / "worktree-agent-no1")

                    with self.assertRaises(Exception) as context:
                        creator.create_worktree()

                    self.assertIn("not found", str(context.exception))


class TestRustSupport(unittest.TestCase):
    """Rust/cargo support, using fake target dirs (no cargo needed)."""

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp_dir)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('CARGO_TARGET_DIR', None)
        os.environ.pop('CARGO_BUILD_TARGET_DIR', None)

        self.main = self.temp_dir / 'main'
        self.crate = self.main / 'rust'
        (self.crate / 'src').mkdir(parents=True)
        (self.crate / 'Cargo.toml').write_text('[package]')
        (self.crate / 'src' / 'main.rs').write_text('fn main() {}')
        (self.main / '.gitignore').write_text('target/\nCargo.lock\n.cargo/\n')
        self._git('init')
        self._git('config', 'user.email', 'test@example.com')
        self._git('config', 'user.name', 'Test User')
        self._git('add', '.')
        self._git('commit', '-m', 'init')
        self.worktree = self.temp_dir / 'worktree-agent-no1'

    def _git(self, *args):
        subprocess.run(['git', *args], cwd=self.main, capture_output=True, check=True)

    def _make_target(self):
        target = self.crate / 'target'
        debug = target / 'debug'
        (debug / 'deps').mkdir(parents=True)
        (debug / 'incremental').mkdir()
        (target / '.rustc_info.json').write_text('{}')
        (debug / '.cargo-lock').write_text('')
        (debug / 'incremental' / 'cache.bin').write_text('cache')
        (debug / 'deps' / 'app').write_text('binary')
        os.link(debug / 'deps' / 'app', debug / 'app')
        os.utime(debug / 'deps' / 'app', (1_000_000, 1_000_000))
        return target

    def _run(self, *, clone=False, **kwargs):
        """Create a worktree; CoW is disabled by default to test the copy tier."""
        args = argparse.Namespace(**{
            'prompt': ['rust'], 'branch': None, 'worktree': None, 'base_branch': None,
            'agent_user': None, 'copy_staged': True, 'copy_modified': False,
            'copy_untracked': False, 'worktree_parent_dir': str(self.temp_dir),
            'verbose': False, 'cwd_override': str(self.main), **kwargs,
        })
        old_cwd = os.getcwd()
        os.chdir(self.main)
        try:
            creator = GitWorktreeCreator(args)
            if clone:
                creator.run()
            else:
                with patch('create_git_worktree._try_clonefile', return_value=False), \
                        patch.object(GitWorktreeCreator, '_try_reflink_tree', return_value=False):
                    creator.run()
        finally:
            os.chdir(old_cwd)
        return self.worktree / 'rust'

    def test_target_is_copied_independently(self):
        src = self._make_target() / 'debug'
        dst = self._run() / 'target' / 'debug'
        self.assertFalse(dst.parent.is_symlink())
        self.assertFalse(dst.is_symlink())
        self.assertNotEqual((src / 'app').stat().st_ino, (dst / 'app').stat().st_ino)
        self.assertEqual((dst / 'app').stat().st_ino, (dst / 'deps' / 'app').stat().st_ino)
        self.assertEqual((dst / 'app').stat().st_mtime, 1_000_000)
        self.assertFalse((dst / 'incremental').exists())
        (dst / 'app').write_text('changed')
        self.assertEqual((src / 'app').read_text(), 'binary')

    def test_target_seeded_with_real_strategy_ladder(self):
        self._make_target()
        dst = self._run(clone=True) / 'target' / 'debug'
        self.assertEqual((dst / 'app').read_text(), 'binary')
        self.assertEqual((dst / 'app').stat().st_mtime, 1_000_000)

    def test_sources_are_newer_than_seeded_artifacts(self):
        target = self._make_target()
        original = GitWorktreeCreator._seed_cargo_target

        def finish_build_then_seed(creator, src, dst):
            # Main finishes a build after the worktree checkout.
            old = 1_000_000
            os.utime(dst.parent / 'src' / 'main.rs', (old, old))
            os.utime(target / 'debug' / 'app')
            return original(creator, src, dst)

        with patch.object(GitWorktreeCreator, '_seed_cargo_target', finish_build_then_seed):
            crate = self._run()
        self.assertGreaterEqual((crate / 'src' / 'main.rs').stat().st_mtime_ns,
                                (crate / 'target' / 'debug' / 'app').stat().st_mtime_ns)

    def test_staged_sources_are_fresh_and_independent(self):
        self._make_target()
        main_rs = self.crate / 'src' / 'main.rs'
        main_rs.write_text('fn main() { staged() }')
        os.utime(main_rs, (1_000, 1_000))
        self._git('add', '.')
        crate = self._run()
        copy = crate / 'src' / 'main.rs'
        self.assertEqual(copy.read_text(), 'fn main() { staged() }')
        self.assertGreater(copy.stat().st_mtime,
                           (crate / 'target' / 'debug' / 'app').stat().st_mtime)
        copy.write_text('formatted')
        self.assertEqual(main_rs.read_text(), 'fn main() { staged() }')
        self.assertEqual(main_rs.stat().st_mtime, 1_000)

    def test_touch_failure_drops_target_but_keeps_worktree(self):
        self._make_target()
        with patch.object(GitWorktreeCreator, '_touch_tracked_files', side_effect=PermissionError):
            crate = self._run()
        self.assertTrue((crate / 'Cargo.toml').exists())
        self.assertFalse((crate / 'target').exists())

    def test_target_dropped_when_build_starts_during_copy(self):
        target = self._make_target()
        original = GitWorktreeCreator._copy_cargo_target

        def copy_while_building(creator, src, dst, policy):
            mode = original(creator, src, dst, policy)
            (target / 'release').mkdir()
            (target / 'release' / '.cargo-lock').write_text('')
            return mode

        with patch.object(GitWorktreeCreator, '_copy_cargo_target', copy_while_building):
            self.assertFalse((self._run() / 'target').exists())

    def test_base_branch_version_of_toolchain_is_kept(self):
        self._git('checkout', '-b', 'pinned')
        (self.crate / 'rust-toolchain.toml').write_text('pinned')
        self._git('add', '.')
        self._git('commit', '-m', 'pin')
        self._git('checkout', '-')
        (self.crate / 'rust-toolchain.toml').write_text('local')
        crate = self._run(base_branch='pinned')
        self.assertEqual((crate / 'rust-toolchain.toml').read_text(), 'pinned')

    def test_target_skipped(self):
        self._make_target()
        cases = {
            '--cargo-target skip': ({'cargo_target': 'skip'}, {}, 2 ** 30),
            'another cargo target directory': ({}, {'CARGO_TARGET_DIR': '/elsewhere'}, 2 ** 30),
            'sets another cargo target': ({}, {'CARGO_BUILD_TARGET_DIR': '/elsewhere'}, 2 ** 30),
            'larger than': ({}, {}, 1),
        }
        for number, (label, (kwargs, env, limit)) in enumerate(cases.items(), start=1):
            with self.subTest(label), patch.dict(os.environ, env), \
                    patch.object(GitWorktreeCreator, '_CARGO_TARGET_COPY_LIMIT', limit):
                self.worktree = self.temp_dir / f'worktree-agent-no{number}'
                with self.assertLogs('create_git_worktree', 'INFO') as logs:
                    crate = self._run(**kwargs)
                self.assertTrue(any('Skipping rust/target' in m and label in m for m in logs.output))
                self.assertTrue((crate / 'Cargo.toml').exists())
                self.assertFalse((crate / 'target').exists())

    def test_copy_policy_ignores_size_limit(self):
        self._make_target()
        with patch.object(GitWorktreeCreator, '_CARGO_TARGET_COPY_LIMIT', 1):
            self.assertTrue((self._run(cargo_target='copy') / 'target' / 'debug' / 'app').exists())

    def test_target_skipped_while_build_is_running(self):
        target = self._make_target()
        nested = target / 'rust-analyzer' / 'x86_64-unknown-linux-gnu' / 'debug'
        nested.mkdir(parents=True)
        (nested / '.cargo-lock').write_text('')
        with open(nested / '.cargo-lock', 'rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertFalse((self._run() / 'target').exists())

    def test_failed_copy_leaves_no_partial_target(self):
        self._make_target()

        def partial_copytree(src, dst, **kwargs):
            Path(dst).mkdir()
            (Path(dst) / 'partial').write_text('x')
            raise OSError('disk full')

        with patch('create_git_worktree.shutil.copytree', partial_copytree):
            crate = self._run()
        self.assertTrue(crate.exists())
        self.assertFalse((crate / 'target').exists())

    def test_existing_worktree_target_is_kept(self):
        self._make_target()
        self._git('worktree', 'add', str(self.worktree))
        own = self.worktree / 'rust' / 'target'
        own.mkdir()
        (own / 'mine').write_text('mine')
        self._run(worktree=str(self.worktree))
        self.assertEqual([p.name for p in own.iterdir()], ['mine'])

    def test_non_cargo_target_is_not_seeded_but_searched(self):
        maven = self.main / 'java' / 'target'
        (maven / 'node_modules' / 'pkg').mkdir(parents=True)
        (maven / 'app.jar').write_text('jar')
        self._run()
        self.assertFalse((self.worktree / 'java' / 'target' / 'app.jar').exists())
        self.assertTrue((self.worktree / 'java' / 'target' / 'node_modules' / 'pkg').exists())

    def test_local_cargo_files_are_materialized(self):
        (self.crate / 'Cargo.lock').write_text('lock')
        (self.crate / '.cargo').mkdir()
        (self.crate / '.cargo' / 'config.toml').write_text('[build]')
        (self.main / 'config.toml').write_text('unrelated')
        crate = self._run()
        self.assertEqual((crate / '.cargo' / 'config.toml').read_text(), '[build]')
        self.assertFalse((self.worktree / 'config.toml').exists())
        for name, original in (('Cargo.lock', 'lock'), ('.cargo/config.toml', '[build]')):
            (crate / name).write_text('changed')
            self.assertEqual((self.crate / name).read_text(), original)

    def test_staged_cargo_lock_is_not_hard_linked(self):
        (self.crate / 'Cargo.lock').write_text('lock')
        self._git('add', '-f', 'rust/Cargo.lock')
        crate = self._run()
        (crate / 'Cargo.lock').write_text('changed')
        self.assertEqual((self.crate / 'Cargo.lock').read_text(), 'lock')

    def test_cargo_lock_without_manifest_is_skipped(self):
        (self.main / 'new-crate').mkdir()
        (self.main / 'new-crate' / 'Cargo.lock').write_text('lock')
        self._run()
        self.assertFalse((self.worktree / 'new-crate').exists())


class TestDependencyCarryOver(unittest.TestCase):
    """Dependencies work in the worktree and never leak into the main workspace."""

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.temp_dir)
        self.main = self.temp_dir / 'main'
        self.main.mkdir()
        self.worktree = self.temp_dir / 'worktree-agent-no1'
        (self.main / '.gitignore').write_text('node_modules\n.venv\nmyenv\n')
        (self.main / 'uv.lock').write_text('v1')
        self._git('init')
        self._git('config', 'user.email', 'test@example.com')
        self._git('config', 'user.name', 'Test User')
        self._git('add', '.')
        self._git('commit', '-m', 'init')

    def _git(self, *args):
        subprocess.run(['git', *args], cwd=self.main, capture_output=True, check=True)

    def _run(self, **kwargs):
        args = argparse.Namespace(**{
            'prompt': ['deps'], 'branch': None, 'worktree': None, 'base_branch': None,
            'agent_user': None, 'copy_staged': False, 'copy_modified': False,
            'copy_untracked': False, 'worktree_parent_dir': str(self.temp_dir),
            'verbose': False, 'cwd_override': str(self.main), **kwargs,
        })
        old_cwd = os.getcwd()
        os.chdir(self.main)
        try:
            with patch('create_git_worktree._try_clonefile', return_value=False), \
                    self.assertLogs('create_git_worktree', 'INFO') as logs:
                GitWorktreeCreator(args).run()
        finally:
            os.chdir(old_cwd)
        return '\n'.join(logs.output)

    def _make_venv(self, root):
        """Create a minimal venv layout; returns its site-packages."""
        site = root / 'lib' / 'python3.12' / 'site-packages'
        (site / 'pkg').mkdir(parents=True)
        (root / 'bin').mkdir()
        (root / 'pyvenv.cfg').write_text('home = /usr/bin')
        (site / 'pkg' / '__init__.py').write_text('x = 1')
        (site / 'demo.pth').write_text(f'{self.main}/src\n{self.main}-two/src\n')
        script = root / 'bin' / 'demo'
        script.write_text(f'#!{root}/bin/python\n')
        script.chmod(0o755)
        (root / 'bin' / 'python').symlink_to(sys.executable)
        return site

    def test_venv_uses_file_symlinks_and_own_paths(self):
        for name in ('.venv', 'myenv'):
            with self.subTest(name):
                shutil.rmtree(self.main / '.venv', ignore_errors=True)
                site = self._make_venv(self.main / name)
                if self.worktree.exists():
                    self._git('worktree', 'remove', '--force', str(self.worktree))
                self._run()
                venv = self.worktree / name
                copy = venv / site.relative_to(self.main / name)

                self.assertFalse((copy / 'pkg').is_symlink())
                self.assertTrue((copy / 'pkg' / '__init__.py').is_symlink())
                self.assertEqual((copy / 'demo.pth').read_text(),
                                 f'{self.worktree}/src\n{self.main}-two/src\n')
                self.assertEqual((venv / 'bin' / 'demo').read_text(), f'#!{venv}/bin/python\n')
                self.assertTrue(os.access(venv / 'bin' / 'demo', os.X_OK))
                self.assertEqual(os.readlink(venv / 'bin' / 'python'), sys.executable)

                # What pip does on uninstall
                (copy / 'pkg' / '__init__.py').unlink()
                self.assertEqual((site / 'pkg' / '__init__.py').read_text(), 'x = 1')
                self.assertIn(f'{self.main}/src', (site / 'demo.pth').read_text())

    def test_venv_outside_the_repo_is_relocated(self):
        external = self.temp_dir / 'envs' / 'demo'
        self._make_venv(external)
        (self.main / '.venv').symlink_to(external)
        self._run()
        venv = self.worktree / '.venv'
        self.assertFalse(venv.is_symlink())
        self.assertEqual((venv / 'bin' / 'demo').read_text(), f'#!{venv}/bin/python\n')

    def test_venv_dropped_when_relocation_fails(self):
        self._make_venv(self.main / '.venv')
        with patch.object(GitWorktreeCreator, '_relocate_venv', side_effect=OSError('boom')):
            self._run()
        self.assertTrue((self.worktree / 'uv.lock').exists())
        self.assertFalse((self.worktree / '.venv').exists())

    def test_npm_scope_is_a_real_directory(self):
        package = self.main / 'node_modules' / '@scope' / 'pkg'
        package.mkdir(parents=True)
        self._run()
        scope = self.worktree / 'node_modules' / '@scope'
        self.assertFalse(scope.is_symlink())
        self.assertTrue((scope / 'pkg').is_symlink())
        (scope / 'pkg').unlink()
        self.assertTrue(package.is_dir())

    def test_bun_packages_are_not_symlinked(self):
        (self.main / 'bun.lock').write_text('{}')
        package = self.main / 'apps' / 'web' / 'node_modules' / 'pkg'
        package.mkdir(parents=True)
        (package / 'index.js').write_text('main')
        self._run()
        copy = self.worktree / 'apps' / 'web' / 'node_modules' / 'pkg'
        self.assertFalse(copy.is_symlink())
        # What bun does when it nests a conflicting dependency
        (copy / 'node_modules').mkdir()
        self.assertFalse((package / 'node_modules').exists())

    def test_package_manager_state_is_not_shared(self):
        state_files = [
            self.main / 'node_modules' / name
            for name in ('.package-lock.json', '.modules.yaml', '.pnpm/lock.yaml')
        ]
        for path in state_files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('main')
        self._run()
        for path in state_files:
            with self.subTest(path.name):
                (self.worktree / path.relative_to(self.main)).write_text('changed')
                self.assertEqual(path.read_text(), 'main')

    def test_copy_untracked_never_touches_main_dependencies(self):
        (self.main / '.gitignore').write_text('')
        vendored = self.main / 'vendor' / 'github.com' / 'x.go'
        vendored.parent.mkdir(parents=True)
        vendored.write_text('package x')
        self._make_venv(self.main / 'myenv')
        self._run(copy_untracked=True)
        self.assertEqual(vendored.read_text(), 'package x')
        self.assertIn(str(self.worktree), (self.worktree / 'myenv' / 'bin' / 'demo').read_text())

    def test_worktree_path_with_space(self):
        site = self._make_venv(self.main / '.venv')
        (site / 'demo.dist-info').mkdir()
        (site / 'demo.dist-info' / 'direct_url.json').write_text(f'{{"url": "file://{self.main}"}}')
        parent = self.temp_dir / 'my trees'
        parent.mkdir()
        self._run(worktree_parent_dir=str(parent))
        worktree = parent / 'worktree-agent-no1'
        copy = worktree / site.relative_to(self.main)
        self.assertIn(f'{worktree}/src\n', (copy / 'demo.pth').read_text())
        self.assertIn('/my%20trees/', (copy / 'demo.dist-info' / 'direct_url.json').read_text())
        script = worktree / '.venv' / 'bin' / 'demo'
        script.write_text(script.read_text() + 'import sys; print(sys.argv[1:])\n')
        output = subprocess.run([script, 'a b'], capture_output=True, text=True, check=True).stdout
        self.assertEqual(output, "['a b']\n")

    def test_relocation_respects_path_boundaries(self):
        site = self._make_venv(self.main / '.venv')
        (site / 'demo.pth').write_text(f'{self.main}{self.main}\n/opt{self.main}/lib\n')
        self._run()
        self.assertEqual((self.worktree / site.relative_to(self.main) / 'demo.pth').read_text(),
                         f'{self.worktree}{self.main}\n/opt{self.main}/lib\n')

    def test_existing_worktree_keeps_its_dependencies(self):
        self._make_venv(self.main / 'myenv')
        (self.main / 'node_modules' / 'pkg').mkdir(parents=True)
        self._git('worktree', 'add', str(self.worktree))
        for name in ('myenv', 'node_modules'):
            (self.worktree / name).mkdir()
            (self.worktree / name / 'own').write_text('own')
        self._run(worktree=str(self.worktree))
        for name in ('myenv', 'node_modules'):
            self.assertEqual([p.name for p in (self.worktree / name).iterdir()], ['own'])

    def test_generated_python_modules_are_carried(self):
        (self.main / '.gitignore').write_text('.venv\n_version.py\nout\n')
        (self.main / 'src').mkdir()
        (self.main / 'src' / 'demo.py').write_text('')
        self._git('add', '.')
        self._git('commit', '-m', 'src')
        (self.main / 'src' / '_version.py').write_text('v = 1')
        (self.main / 'out').mkdir()
        (self.main / 'out' / 'x.py').write_text('')
        self._make_venv(self.main / '.venv')
        self._run()
        self.assertEqual((self.worktree / 'src' / '_version.py').read_text(), 'v = 1')
        self.assertFalse((self.worktree / 'out').exists())

    def test_missing_editable_source_is_reported(self):
        self._make_venv(self.main / '.venv')
        self.assertIn(f'needs {self.worktree}/src', self._run())

    def test_shared_cache_stays_ignored_by_git(self):
        (self.main / '.gitignore').write_text('.mypy_cache/\n')
        self._git('commit', '-am', 'ignore')
        (self.main / '.mypy_cache' / '3.12').mkdir(parents=True)
        self._run()
        self.assertTrue((self.worktree / '.mypy_cache' / '3.12').is_symlink())
        status = subprocess.run(['git', 'status', '--porcelain'], cwd=self.worktree,
                                capture_output=True, text=True, check=True)
        self.assertEqual(status.stdout, '')

    def test_non_standard_venv_is_skipped(self):
        (self.main / '.venv' / 'conda-meta').mkdir(parents=True)
        self.assertIn('no pyvenv.cfg', self._run())
        self.assertFalse((self.worktree / '.venv').exists())

    def test_single_files_are_independent(self):
        (self.main / '.gitignore').write_text('.env\ngo.work\n')
        for name in ('.env', 'go.work'):
            (self.main / name).write_text('main')
        self._run()
        for name in ('.env', 'go.work'):
            (self.worktree / name).write_text('changed')
            self.assertEqual((self.main / name).read_text(), 'main')

    def test_composer_vendor(self):
        (self.main / '.gitignore').write_text('vendor')
        vendor = self.main / 'vendor'
        for path in ('composer/installed.json', 'bin/tool', 'org/pkg/a.php'):
            (vendor / path).parent.mkdir(parents=True)
            (vendor / path).write_text('main')
        self._run()
        copy = self.worktree / 'vendor'
        self.assertFalse((copy / 'org').is_symlink())
        self.assertTrue((copy / 'org' / 'pkg').is_symlink())
        for path in ('composer/installed.json', 'bin/tool'):
            (copy / path).write_text('changed')
            self.assertEqual((vendor / path).read_text(), 'main')

    def test_outdated_lockfile_warning(self):
        self._make_venv(self.main / '.venv')
        self.assertNotIn('may be outdated', self._run())
        (self.main / 'uv.lock').write_text('v2')
        self.worktree = self.temp_dir / 'worktree-agent-no2'
        self.assertIn(f'UV_PROJECT_ENVIRONMENT={self.worktree}/.venv uv sync', self._run())


class TestClaudeHookMode(unittest.TestCase):
    """Test suite for --claude-hook mode (WorktreeCreate and WorktreeRemove hooks)"""

    def setUp(self):
        """Set up test fixtures"""
        self.temp_dir = tempfile.mkdtemp()
        self.main_workspace = Path(self.temp_dir) / "main_workspace"
        self.main_workspace.mkdir()

        # Initialize a git repo
        subprocess.run(['git', 'init'], cwd=self.main_workspace, capture_output=True, check=True)
        subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=self.main_workspace, capture_output=True, check=True)
        subprocess.run(['git', 'config', 'user.name', 'Test User'], cwd=self.main_workspace, capture_output=True, check=True)
        subprocess.run(['git', 'checkout', '-b', 'main'], cwd=self.main_workspace, capture_output=True)

        # Create initial commit
        test_file = self.main_workspace / "README.md"
        test_file.write_text("# Test Repo")
        subprocess.run(['git', 'add', 'README.md'], cwd=self.main_workspace, capture_output=True, check=True)
        subprocess.run(['git', 'commit', '-m', 'Initial commit'], cwd=self.main_workspace, capture_output=True, check=True)

    def tearDown(self):
        """Clean up test fixtures"""
        # Clean up any worktrees first
        try:
            result = subprocess.run(['git', 'worktree', 'list'],
                                    cwd=self.main_workspace,
                                    capture_output=True, text=True, check=False)
            if result.returncode == 0:
                for line in result.stdout.strip().split('\n'):
                    if line and str(self.main_workspace) not in line:
                        worktree_path = line.split()[0]
                        subprocess.run(['git', 'worktree', 'remove', worktree_path, '--force'],
                                       cwd=self.main_workspace,
                                       capture_output=True, check=False)
        except Exception:
            pass
        shutil.rmtree(self.temp_dir)

    def _run_hook(self, payload_dict):
        """Helper to run the script in --claude-hook mode with given payload.

        Returns (stdout, stderr, returncode).
        """
        script = str(script_path / "create_git_worktree.py")
        payload = json.dumps(payload_dict)
        result = subprocess.run(
            [sys.executable, script, '--claude-hook'],
            input=payload, capture_output=True, text=True,
        )
        return result.stdout.strip(), result.stderr, result.returncode

    def test_run_as_claude_hook_success(self):
        """Valid payload produces absolute worktree path on stdout, exit 0"""
        payload = {
            "session_id": "test-session",
            "cwd": str(self.main_workspace),
            "hook_event_name": "WorktreeCreate",
            "name": "test-feature",
        }
        stdout, stderr, rc = self._run_hook(payload)
        self.assertEqual(rc, 0, f"Expected exit 0, got {rc}. stderr: {stderr}")
        # stdout must contain exactly one line: the absolute worktree path
        lines = stdout.strip().split('\n')
        self.assertEqual(len(lines), 1, f"Expected exactly one line on stdout, got {len(lines)}: {lines}")
        worktree_path = Path(lines[0])
        self.assertTrue(worktree_path.is_absolute(), f"Path should be absolute: {stdout}")
        self.assertTrue(worktree_path.exists(), f"Worktree path should exist: {stdout}")

    def test_run_as_claude_hook_invalid_json(self):
        """Invalid JSON on stdin causes exit 1"""
        script = str(script_path / "create_git_worktree.py")
        result = subprocess.run(
            [sys.executable, script, '--claude-hook'],
            input="not valid json{{{",
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.strip(), "")

    def test_run_as_claude_hook_wrong_event(self):
        """Wrong hook_event_name causes exit 1"""
        payload = {
            "session_id": "test-session",
            "cwd": str(self.main_workspace),
            "hook_event_name": "SessionStart",
            "name": "test",
        }
        stdout, stderr, rc = self._run_hook(payload)
        self.assertEqual(rc, 1)
        self.assertEqual(stdout, "")

    def test_run_as_claude_hook_missing_cwd(self):
        """Missing cwd field causes exit 1"""
        payload = {
            "session_id": "test-session",
            "hook_event_name": "WorktreeCreate",
            "name": "test",
        }
        stdout, stderr, rc = self._run_hook(payload)
        self.assertEqual(rc, 1)
        self.assertEqual(stdout, "")

    def test_run_as_claude_hook_empty_name(self):
        """Empty/missing name still works with default branch name"""
        payload = {
            "session_id": "test-session",
            "cwd": str(self.main_workspace),
            "hook_event_name": "WorktreeCreate",
        }
        stdout, stderr, rc = self._run_hook(payload)
        self.assertEqual(rc, 0, f"Expected exit 0, got {rc}. stderr: {stderr}")
        # stdout must contain exactly one line: the absolute worktree path
        lines = stdout.strip().split('\n')
        self.assertEqual(len(lines), 1, f"Expected exactly one line on stdout, got {len(lines)}: {lines}")
        worktree_path = Path(lines[0])
        self.assertTrue(worktree_path.is_absolute())
        self.assertTrue(worktree_path.exists())

    # ----- helpers for the tests below -----

    def _git(self, *git_args, cwd=None, check=True):
        """Run git in the main workspace (or cwd) and return the result."""
        return subprocess.run(['git', *git_args], cwd=cwd or self.main_workspace,
                              capture_output=True, text=True, check=check)

    def _init_repo(self, repo_dir):
        """Create a git repo with one commit at repo_dir."""
        repo_dir.mkdir(parents=True)
        self._git('init', cwd=repo_dir)
        self._git('config', 'user.email', 'test@example.com', cwd=repo_dir)
        self._git('config', 'user.name', 'Test User', cwd=repo_dir)
        self._git('checkout', '-b', 'main', cwd=repo_dir, check=False)
        (repo_dir / "README.md").write_text("# Test Repo")
        self._git('add', 'README.md', cwd=repo_dir)
        self._git('commit', '-m', 'Initial commit', cwd=repo_dir)

    def _create_worktree(self, name="test-feature", cwd=None):
        """Create a worktree with the WorktreeCreate hook and return its path."""
        stdout, stderr, rc = self._run_hook({
            "session_id": "test-session",
            "cwd": str(cwd or self.main_workspace),
            "hook_event_name": "WorktreeCreate",
            "name": name,
        })
        self.assertEqual(rc, 0, f"WorktreeCreate failed. stderr: {stderr}")
        return Path(stdout)

    def _remove_worktree(self, worktree_path, cwd=None):
        """Run the WorktreeRemove hook. Returns (stdout, stderr, returncode)."""
        return self._run_hook({
            "session_id": "test-session",
            "cwd": str(cwd or self.main_workspace),
            "hook_event_name": "WorktreeRemove",
            "worktree_path": str(worktree_path),
        })

    def _branches(self, cwd=None):
        """Return the list of local branch names."""
        result = self._git('branch', '--format=%(refname:short)', cwd=cwd)
        return result.stdout.split()

    def _worktree_branch(self, worktree_path):
        """Return the branch checked out in a worktree."""
        return self._git('symbolic-ref', '--short', 'HEAD', cwd=worktree_path).stdout.strip()

    # ----- WorktreeCreate: repo root and path quoting -----

    def test_run_as_claude_hook_cwd_in_subdirectory(self):
        """cwd inside a repo subdirectory still creates the worktree beside the repo"""
        sub_dir = self.main_workspace / "pkg" / "nested"
        sub_dir.mkdir(parents=True)

        worktree_path = self._create_worktree(cwd=sub_dir)

        self.assertTrue(worktree_path.exists())
        self.assertEqual(worktree_path.parent, self.main_workspace.resolve().parent)
        # Nothing was created inside the repo
        self.assertEqual(list(sub_dir.iterdir()), [])
        self.assertEqual(self._git('status', '--porcelain').stdout.strip(), "")

    def test_run_as_claude_hook_cwd_in_other_worktree(self):
        """cwd inside another worktree creates the new worktree as a sibling"""
        first = self._create_worktree(name="first")
        second = self._create_worktree(name="second", cwd=first)

        self.assertTrue(second.exists())
        self.assertNotEqual(first, second)
        self.assertEqual(second.parent, first.parent)

    def test_run_as_claude_hook_path_with_spaces(self):
        """Repo below a directory with spaces in its name works"""
        repo_dir = Path(self.temp_dir) / "my projects" / "the repo"
        self._init_repo(repo_dir)

        worktree_path = self._create_worktree(cwd=repo_dir)

        self.assertTrue(worktree_path.exists())
        self.assertEqual(worktree_path.parent, repo_dir.resolve().parent)
        self.assertTrue((worktree_path / "README.md").exists())

        # A second worktree must not reuse the first path (list parsing keeps spaces)
        second = self._create_worktree(name="second", cwd=repo_dir)
        self.assertNotEqual(second, worktree_path)

        _, stderr, rc = self._remove_worktree(worktree_path, cwd=repo_dir)
        self.assertEqual(rc, 0, stderr)
        self.assertFalse(worktree_path.exists())

    def test_run_as_claude_hook_cwd_not_a_git_repo(self):
        """cwd outside a git repo causes exit 1 and no stdout"""
        plain_dir = Path(self.temp_dir) / "plain"
        plain_dir.mkdir()
        payload = {
            "session_id": "test-session",
            "cwd": str(plain_dir),
            "hook_event_name": "WorktreeCreate",
            "name": "test",
        }
        stdout, stderr, rc = self._run_hook(payload)
        self.assertEqual(rc, 1)
        self.assertEqual(stdout, "")
        self.assertIn("not inside a git working tree", stderr)

    # ----- WorktreeRemove -----

    def test_worktree_remove_deletes_worktree_and_unused_branch(self):
        """WorktreeRemove removes the directory and the unused agent branch"""
        worktree_path = self._create_worktree()
        branch = self._worktree_branch(worktree_path)
        self.assertTrue(branch.startswith("agent/"))
        # Uncommitted changes must not block the removal
        (worktree_path / "scratch.txt").write_text("scratch")

        stdout, stderr, rc = self._remove_worktree(worktree_path)

        self.assertEqual(rc, 0, stderr)
        self.assertEqual(stdout, "")
        self.assertFalse(worktree_path.exists())
        self.assertNotIn(branch, self._branches())
        self.assertNotIn(str(worktree_path), self._git('worktree', 'list', '--porcelain').stdout)

    def test_worktree_remove_keeps_branch_with_own_commits(self):
        """A branch with commits that exist nowhere else is kept"""
        worktree_path = self._create_worktree()
        branch = self._worktree_branch(worktree_path)
        (worktree_path / "work.txt").write_text("agent work")
        self._git('add', 'work.txt', cwd=worktree_path)
        self._git('commit', '-m', 'Agent work', cwd=worktree_path)

        _, stderr, rc = self._remove_worktree(worktree_path)

        self.assertEqual(rc, 0, stderr)
        self.assertFalse(worktree_path.exists())
        self.assertIn(branch, self._branches())
        self.assertIn("Keeping branch", stderr)

    def test_worktree_remove_deletes_branch_already_merged(self):
        """A branch whose commits are on another branch is deleted"""
        worktree_path = self._create_worktree()
        branch = self._worktree_branch(worktree_path)
        (worktree_path / "work.txt").write_text("agent work")
        self._git('add', 'work.txt', cwd=worktree_path)
        self._git('commit', '-m', 'Agent work', cwd=worktree_path)
        self._git('merge', '--ff-only', branch)

        _, stderr, rc = self._remove_worktree(worktree_path)

        self.assertEqual(rc, 0, stderr)
        self.assertNotIn(branch, self._branches())
        self.assertTrue((self.main_workspace / "work.txt").exists())

    def test_worktree_remove_keeps_non_agent_branch(self):
        """Only agent/* branches are deleted"""
        worktree_path = self._create_worktree()
        agent_branch = self._worktree_branch(worktree_path)
        self._git('checkout', '-b', 'feature/keep-me', cwd=worktree_path)

        _, stderr, rc = self._remove_worktree(worktree_path)

        self.assertEqual(rc, 0, stderr)
        self.assertFalse(worktree_path.exists())
        branches = self._branches()
        self.assertIn('feature/keep-me', branches)
        # The original agent branch is no longer checked out there, so it is left alone
        self.assertIn(agent_branch, branches)

    def test_worktree_remove_already_deleted_directory(self):
        """A worktree directory that is already gone is pruned, exit 0"""
        worktree_path = self._create_worktree()
        branch = self._worktree_branch(worktree_path)
        shutil.rmtree(worktree_path)

        _, stderr, rc = self._remove_worktree(worktree_path)

        self.assertEqual(rc, 0, stderr)
        self.assertNotIn(branch, self._branches())
        self.assertNotIn(str(worktree_path), self._git('worktree', 'list', '--porcelain').stdout)

    def test_worktree_remove_repo_with_submodule(self):
        """A worktree with an initialized submodule is removed"""
        lib_repo = Path(self.temp_dir) / "lib_repo"
        self._init_repo(lib_repo)
        self._git('-c', 'protocol.file.allow=always', 'submodule', 'add', str(lib_repo), 'lib')
        self._git('commit', '-m', 'Add submodule')

        worktree_path = self._create_worktree()
        branch = self._worktree_branch(worktree_path)
        self._git('-c', 'protocol.file.allow=always', 'submodule', 'update', '--init', cwd=worktree_path)
        self.assertTrue((worktree_path / "lib" / "README.md").exists())

        _, stderr, rc = self._remove_worktree(worktree_path)

        self.assertEqual(rc, 0, stderr)
        self.assertFalse(worktree_path.exists())
        self.assertNotIn(branch, self._branches())
        self.assertNotIn(str(worktree_path), self._git('worktree', 'list', '--porcelain').stdout)
        # The main workspace is untouched
        self.assertTrue((self.main_workspace / "lib" / "README.md").exists())

    def test_worktree_remove_falls_back_when_git_refuses(self):
        """When `git worktree remove` fails, the registered worktree directory is deleted directly"""
        worktree_path = self._create_worktree()
        branch = self._worktree_branch(worktree_path)
        # A damaged .git file makes `git worktree remove` fail its validation
        (worktree_path / ".git").unlink()

        _, stderr, rc = self._remove_worktree(worktree_path)

        self.assertEqual(rc, 0, stderr)
        self.assertIn("deleting the directory directly", stderr)
        self.assertFalse(worktree_path.exists())
        self.assertNotIn(branch, self._branches())
        self.assertNotIn(str(worktree_path), self._git('worktree', 'list', '--porcelain').stdout)

    def test_worktree_remove_missing_worktree_path(self):
        """Missing worktree_path field causes exit 1"""
        payload = {
            "session_id": "test-session",
            "cwd": str(self.main_workspace),
            "hook_event_name": "WorktreeRemove",
        }
        stdout, stderr, rc = self._run_hook(payload)
        self.assertEqual(rc, 1)
        self.assertIn("worktree_path", stderr)

    def test_worktree_remove_refuses_main_worktree(self):
        """The main worktree is never removed"""
        _, stderr, rc = self._remove_worktree(self.main_workspace)

        self.assertEqual(rc, 1)
        self.assertTrue((self.main_workspace / "README.md").exists())
        self.assertIn("main worktree", stderr)

    def test_worktree_remove_refuses_unregistered_directory(self):
        """A directory that is not a registered worktree is never removed"""
        plain_dir = Path(self.temp_dir) / "plain"
        plain_dir.mkdir()
        (plain_dir / "keep.txt").write_text("keep")
        inside_repo = self.main_workspace / "docs"
        inside_repo.mkdir()
        (inside_repo / "keep.txt").write_text("keep")

        for target in (plain_dir, inside_repo):
            _, stderr, rc = self._remove_worktree(target)
            self.assertEqual(rc, 1, f"{target} should be refused. stderr: {stderr}")
            self.assertTrue((target / "keep.txt").exists())

    def test_worktree_remove_refuses_locked_worktree(self):
        """A locked worktree is not removed"""
        worktree_path = self._create_worktree()
        self._git('worktree', 'lock', str(worktree_path))
        try:
            _, stderr, rc = self._remove_worktree(worktree_path)
            self.assertEqual(rc, 1)
            self.assertTrue(worktree_path.exists())
            self.assertIn("locked", stderr)
        finally:
            self._git('worktree', 'unlock', str(worktree_path), check=False)

    def test_parse_worktree_list(self):
        """Porcelain worktree list is parsed with paths, branches and lock state"""
        output = (
            "worktree /repos/my repo\n"
            "HEAD 1111111111111111111111111111111111111111\n"
            "branch refs/heads/main\n"
            "\n"
            "worktree /repos/worktree-agent-no1\n"
            "HEAD 2222222222222222222222222222222222222222\n"
            "branch refs/heads/agent/test-feature\n"
            "locked reason with words\n"
            "\n"
            "worktree /repos/worktree-agent-no2\n"
            "HEAD 3333333333333333333333333333333333333333\n"
            "detached\n"
        )
        self.assertEqual(_parse_worktree_list(output), [
            {'path': '/repos/my repo', 'branch': 'main', 'locked': False},
            {'path': '/repos/worktree-agent-no1', 'branch': 'agent/test-feature', 'locked': True},
            {'path': '/repos/worktree-agent-no2', 'branch': None, 'locked': False},
        ])
        self.assertEqual(_parse_worktree_list(""), [])

    def test_cwd_override_in_init(self):
        """cwd_override sets main_workspace correctly"""
        args = argparse.Namespace(
            prompt=[], branch=None, worktree=None, base_branch=None,
            agent_user=None, copy_staged=True,
            copy_modified=False, copy_untracked=False,
            worktree_parent_dir=str(self.temp_dir), verbose=False,
            cwd_override=str(self.main_workspace),
        )
        creator = GitWorktreeCreator(args)
        self.assertEqual(creator.main_workspace, self.main_workspace)

    def test_cwd_override_not_set(self):
        """No cwd_override falls back to Path.cwd() (backward compat)"""
        args = argparse.Namespace(
            prompt=[], branch=None, worktree=None, base_branch=None,
            agent_user=None, copy_staged=True,
            copy_modified=False, copy_untracked=False,
            worktree_parent_dir=str(self.temp_dir), verbose=False,
        )
        creator = GitWorktreeCreator(args)
        self.assertEqual(creator.main_workspace, Path.cwd())


class TestGitWorktreeCreatorIntegration(unittest.TestCase):
    """Integration tests for GitWorktreeCreator (requires git)"""

    def setUp(self):
        """Set up test fixtures"""
        self.temp_dir = tempfile.mkdtemp()
        self.main_workspace = Path(self.temp_dir) / "main_workspace"
        self.main_workspace.mkdir()

        try:
            # Initialize a git repo
            subprocess.run(['git', 'init'], cwd=self.main_workspace, capture_output=True, check=True)
            subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=self.main_workspace, capture_output=True, check=True)
            subprocess.run(['git', 'config', 'user.name', 'Test User'], cwd=self.main_workspace, capture_output=True, check=True)

            # Set default branch to main
            subprocess.run(['git', 'config', 'init.defaultBranch', 'main'], cwd=self.main_workspace, capture_output=True)
            subprocess.run(['git', 'checkout', '-b', 'main'], cwd=self.main_workspace, capture_output=True)

            # Create initial commit
            test_file = self.main_workspace / "README.md"
            test_file.write_text("# Test Repo")
            subprocess.run(['git', 'add', 'README.md'], cwd=self.main_workspace, capture_output=True, check=True)
            subprocess.run(['git', 'commit', '-m', 'Initial commit'], cwd=self.main_workspace, capture_output=True, check=True)
        except subprocess.CalledProcessError as e:
            # If git setup fails, mark as skipped
            self.skipTest(f"Git setup failed: {e}")

    def tearDown(self):
        """Clean up test fixtures"""
        # Clean up any worktrees first
        try:
            result = subprocess.run(['git', 'worktree', 'list'],
                                  cwd=self.main_workspace,
                                  capture_output=True,
                                  text=True,
                                  check=False)
            if result.returncode == 0:
                for line in result.stdout.strip().split('\n'):
                    if line and str(self.main_workspace) not in line:
                        worktree_path = line.split()[0]
                        subprocess.run(['git', 'worktree', 'remove', worktree_path, '--force'],
                                     cwd=self.main_workspace,
                                     capture_output=True,
                                     check=False)
        except Exception:
            pass

        shutil.rmtree(self.temp_dir)

    def create_mock_args(self, **kwargs):
        """Helper to create mock arguments"""
        defaults = {
            'prompt': [],
            'branch': None,
            'worktree': None,
            'base_branch': None,
            'agent_user': None,
            'copy_staged': True,
            'copy_modified': False,
            'copy_untracked': False,
            'worktree_parent_dir': str(self.temp_dir),
            'verbose': False
        }
        defaults.update(kwargs)
        return argparse.Namespace(**defaults)

    def test_full_workflow_with_new_worktree(self):
        """Test complete workflow of creating a new worktree"""
        args = self.create_mock_args(
            prompt=['test', 'feature'],
            copy_untracked=True
        )

        # Create some test files
        (self.main_workspace / "node_modules").mkdir()
        (self.main_workspace / "node_modules" / "package.txt").write_text("test")
        (self.main_workspace / ".env").write_text("KEY=value")

        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)
            creator.run()

            # Verify worktree was created
            self.assertTrue(creator.worktree_dir.exists())

            # Verify files were copied
            self.assertTrue((creator.worktree_dir / "node_modules" / "package.txt").exists())
            self.assertTrue((creator.worktree_dir / ".env").exists())

            # Verify it's a valid git worktree
            result = subprocess.run(['git', 'status'],
                                  cwd=creator.worktree_dir,
                                  capture_output=True,
                                  text=True,
                                  check=True)
            self.assertIn("On branch", result.stdout)

    def test_create_worktree_with_local_base_branch(self):
        """Integration test: Create worktree from local base branch"""
        # Create a develop branch
        subprocess.run(['git', 'checkout', '-b', 'develop'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)
        (self.main_workspace / "develop.txt").write_text("develop branch file")
        subprocess.run(['git', 'add', 'develop.txt'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)
        subprocess.run(['git', 'commit', '-m', 'Add develop file'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)

        # Go back to main
        subprocess.run(['git', 'checkout', 'main'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)

        # Create worktree from develop
        args = self.create_mock_args(
            branch='feature/from-develop',
            base_branch='develop'
        )

        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)
            creator.create_worktree()

            # Verify worktree was created
            self.assertTrue(creator.worktree_dir.exists())

            # Verify the worktree has the develop.txt file
            self.assertTrue((creator.worktree_dir / "develop.txt").exists())

            # Verify branch is based on develop
            result = subprocess.run(['git', 'log', '--oneline'],
                                  cwd=creator.worktree_dir,
                                  capture_output=True,
                                  text=True,
                                  check=True)
            self.assertIn("Add develop file", result.stdout)

    def test_create_worktree_with_remote_base_branch(self):
        """Integration test: Create worktree from remote base branch"""
        # Create a bare remote repository
        remote_dir = Path(self.temp_dir) / "remote.git"
        subprocess.run(['git', 'init', '--bare', str(remote_dir)],
                      capture_output=True,
                      check=True)

        # Add remote and push
        subprocess.run(['git', 'remote', 'add', 'origin', str(remote_dir)],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)
        subprocess.run(['git', 'push', '-u', 'origin', 'main'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)

        # Create and push a release branch
        subprocess.run(['git', 'checkout', '-b', 'release-1.0'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)
        (self.main_workspace / "release.txt").write_text("release file")
        subprocess.run(['git', 'add', 'release.txt'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)
        subprocess.run(['git', 'commit', '-m', 'Add release file'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)
        subprocess.run(['git', 'push', '-u', 'origin', 'release-1.0'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)

        # Go back to main and delete local release branch
        subprocess.run(['git', 'checkout', 'main'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)
        subprocess.run(['git', 'branch', '-D', 'release-1.0'],
                      cwd=self.main_workspace,
                      capture_output=True,
                      check=True)

        # Create worktree from remote release branch
        args = self.create_mock_args(
            branch='hotfix/security-patch',
            base_branch='release-1.0'
        )

        with patch('os.getcwd', return_value=str(self.main_workspace)):
            creator = GitWorktreeCreator(args)
            creator.create_worktree()

            # Verify worktree was created
            self.assertTrue(creator.worktree_dir.exists())

            # Verify the worktree has the release.txt file
            self.assertTrue((creator.worktree_dir / "release.txt").exists())

            # Verify branch is based on release-1.0
            result = subprocess.run(['git', 'log', '--oneline'],
                                  cwd=creator.worktree_dir,
                                  capture_output=True,
                                  text=True,
                                  check=True)
            self.assertIn("Add release file", result.stdout)


if __name__ == '__main__':
    unittest.main()