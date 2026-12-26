#!/usr/bin/env python3
"""Backend tests for rex-wt: worktrunk (`wt`) when installed, plain `git worktree` otherwise.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = REPO_ROOT / "bin" / "rex-wt"


def load_module():
    loader = importlib.machinery.SourceFileLoader("rexwt", str(CLI))
    spec = importlib.util.spec_from_loader("rexwt", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def run_cli(args, env=None, cwd=None):
    full_env = os.environ.copy()
    full_env.pop("REX_WORKTREE_BACKEND", None)
    full_env.pop("REX_WORKTREE_WT_BIN", None)
    if env:
        full_env.update(env)
    p = subprocess.run(
        ["python3", str(CLI), *args],
        capture_output=True, text=True, env=full_env, cwd=cwd, timeout=300,
    )
    return p.returncode, p.stdout, p.stderr


class GitRepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rex-wt-test-"))
        self.repo = self.tmp / "repo"
        self.wt_root = self.tmp / "wtroot"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        (self.repo / "a.txt").write_text("a\n")
        (self.repo / ".gitignore").write_text(".env\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")
        (self.repo / ".env").write_text("SECRET=1\n")
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.origin)], check=True)
        self.git("remote", "add", "origin", str(self.origin))
        self.git("push", "-q", "origin", "main")
        self.git("fetch", "-q", "origin")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *args, cwd=None):
        return subprocess.run(
            ["git", "-C", str(cwd or self.repo), *args],
            capture_output=True, text=True, check=True,
        ).stdout.strip()

    def new(self, name, backend, *extra):
        return run_cli(
            ["new", "--repo", str(self.repo), "--worktree-root", str(self.wt_root),
             "--branch-prefix", "feat/", "--no-rex", "--json", "--backend", backend,
             "--copy", ".env", *extra, name, "origin/main"],
        )

    def remove(self, path, backend, *extra):
        return run_cli(
            ["remove", "--repo", str(path), "--json", "--backend", backend, *extra, str(path)],
        )

    def branches(self):
        return set(self.git("branch", "--format=%(refname:short)").splitlines())


class TestBackendSelection(GitRepoCase):
    def test_auto_picks_wt_when_installed(self):
        mod = load_module()
        old = os.environ.pop("REX_WORKTREE_WT_BIN", None)
        try:
            backend, wt_bin = mod.resolve_backend("auto")
            self.assertIn(backend, ("wt", "git"))
            if backend == "wt":
                self.assertTrue(os.path.isfile(wt_bin))
            else:
                self.assertIsNone(wt_bin)
        finally:
            if old is not None:
                os.environ["REX_WORKTREE_WT_BIN"] = old

    def test_empty_override_forces_git_fallback(self):
        mod = load_module()
        old = os.environ.get("REX_WORKTREE_WT_BIN")
        os.environ["REX_WORKTREE_WT_BIN"] = ""
        try:
            self.assertIsNone(mod.find_wt_bin())
            self.assertEqual(mod.resolve_backend("auto"), ("git", None))
        finally:
            if old is None:
                os.environ.pop("REX_WORKTREE_WT_BIN", None)
            else:
                os.environ["REX_WORKTREE_WT_BIN"] = old

    def test_explicit_wt_backend_dies_without_binary(self):
        rc2, _o2, err2 = run_cli(
            ["new", "--repo", str(self.repo), "--worktree-root", str(self.wt_root),
             "--no-rex", "--json", "--backend", "wt", "x", "origin/main"],
            env={"REX_WORKTREE_WT_BIN": ""},
        )
        self.assertNotEqual(rc2, 0)
        self.assertIn("wt", err2.lower())

    def test_unknown_backend_rejected_by_cli(self):
        rc, _o, err = run_cli(["new", "--backend", "nope", "x"])
        self.assertNotEqual(rc, 0)


@unittest.skipUnless(shutil.which("wt") or Path("/opt/homebrew/bin/wt").exists(), "wt not installed")
class TestWtBackend(GitRepoCase):
    def test_new_uses_wt_and_reports_backend(self):
        rc, out, err = self.new("bt", "wt")
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertEqual(d["backend"], "wt")
        self.assertEqual(d["branch"], "feat/bt")
        self.assertEqual(Path(d["wt_path"]), Path(os.path.realpath(self.wt_root / "repo" / "bt")))
        self.assertTrue(Path(d["wt_path"], ".git").exists())
        self.assertEqual(d["copied"], [".env"])
        self.assertEqual(Path(d["wt_path"], ".env").read_text(), "SECRET=1\n")
        self.assertIn("feat/bt", self.branches())

    def test_auto_reports_wt_when_wt_present(self):
        rc, out, err = self.new("auto1", "auto")
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["backend"], "wt")

    def test_new_auto_codename(self):
        rc, out, err = run_cli(
            ["new", "--repo", str(self.repo), "--worktree-root", str(self.wt_root),
             "--branch-prefix", "feat/", "--no-rex", "--json", "--auto", "origin/main"],
        )
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertTrue(Path(d["wt_path"]).is_dir())
        self.assertTrue(d["branch"].startswith("feat/"))

    def test_new_existing_branch_checks_out_branch(self):
        self.git("branch", "feat/old")
        rc, out, err = self.new("old", "wt")
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", cwd=d["wt_path"]), "feat/old")
        # The requested base is ignored for an existing branch — JSON must say so instead of
        # echoing `origin/main` while the checkout sits on feat/old.
        self.assertEqual(d["base_ref"], "feat/old")
        self.assertEqual(d["base_ref_requested"], "origin/main")
        self.assertIn("already exists", err)

    def test_new_duplicate_path_fails(self):
        rc, out, err = self.new("dup", "wt")
        self.assertEqual(rc, 0, err)
        rc2, _o2, err2 = self.new("dup", "wt")
        self.assertNotEqual(rc2, 0)
        self.assertTrue(err2.strip())

    def test_remove_clean_deletes_branch(self):
        _rc, out, _e = self.new("rm1", "wt")
        path = json.loads(out)["wt_path"]
        rc, out, err = self.remove(path, "wt", "--delete-branch")
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertEqual(d["backend"], "wt")
        self.assertTrue(d["deleted_branch"])
        self.assertFalse(Path(path).exists())
        self.assertNotIn("feat/rm1", self.branches())

    def test_remove_unmerged_without_force_keeps_branch(self):
        _rc, out, _e = self.new("rm2", "wt")
        path = json.loads(out)["wt_path"]
        (Path(path) / "work.txt").write_text("w\n")
        subprocess.run(["git", "-C", path, "add", "-A"], check=True)
        subprocess.run(["git", "-C", path, "commit", "-q", "-m", "x"], check=True)
        self.git("push", "-q", "origin", "feat/rm2")
        rc, out, err = self.remove(path, "wt", "--delete-branch")
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertFalse(d["deleted_branch"])
        self.assertIn("feat/rm2", self.branches())

    def test_remove_dirty_requires_force(self):
        _rc, out, _e = self.new("rm3", "wt")
        path = Path(json.loads(out)["wt_path"])
        (path / "dirty.txt").write_text("x")
        rc, _o, err = self.remove(str(path), "wt")
        self.assertNotEqual(rc, 0)
        self.assertTrue(path.exists())
        rc2, out2, err2 = self.remove(str(path), "wt", "--force", "--delete-branch")
        self.assertEqual(rc2, 0, err2)
        self.assertTrue(json.loads(out2)["deleted_branch"])
        self.assertFalse(path.exists())

    def test_remove_fast_async(self):
        _rc, out, _e = self.new("rm4", "wt")
        path = Path(json.loads(out)["wt_path"])
        rc, out, err = self.remove(str(path), "wt", "--fast", "--delete-branch")
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["backend"], "wt")
        deadline = time.time() + 15
        while path.exists() and time.time() < deadline:
            time.sleep(0.2)
        self.assertFalse(path.exists())
        self.assertNotIn("feat/rm4", self.branches())

    def test_remove_refuses_main_repo(self):
        rc, _o, _e = self.remove(str(self.repo), "wt")
        self.assertNotEqual(rc, 0)
        self.assertTrue((self.repo / ".git").exists())


class TestGitFallback(GitRepoCase):
    def test_new_with_git_backend(self):
        rc, out, err = self.new("gb", "git")
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertEqual(d["backend"], "git")
        self.assertEqual(Path(d["wt_path"]), Path(os.path.realpath(self.wt_root / "repo" / "gb")))
        self.assertTrue(Path(d["wt_path"], ".git").is_file())
        self.assertEqual(d["copied"], [".env"])

    def test_auto_falls_back_to_git_when_wt_missing(self):
        rc, out, err = run_cli(
            ["new", "--repo", str(self.repo), "--worktree-root", str(self.wt_root),
             "--branch-prefix", "feat/", "--no-rex", "--json", "fb", "origin/main"],
            env={"REX_WORKTREE_WT_BIN": ""},
        )
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertEqual(d["backend"], "git")
        self.assertTrue(Path(d["wt_path"]).is_dir())

    def test_new_auto_codename_git(self):
        rc, out, err = run_cli(
            ["new", "--repo", str(self.repo), "--worktree-root", str(self.wt_root),
             "--branch-prefix", "feat/", "--no-rex", "--json", "--auto", "origin/main", "--backend", "git"],
        )
        self.assertEqual(rc, 0, err)
        self.assertTrue(Path(json.loads(out)["wt_path"]).is_dir())

    def test_remove_clean_deletes_branch(self):
        _rc, out, _e = self.new("g1", "git")
        path = json.loads(out)["wt_path"]
        rc, out, err = self.remove(path, "git", "--delete-branch")
        self.assertEqual(rc, 0, err)
        d = json.loads(out)
        self.assertEqual(d["backend"], "git")
        self.assertTrue(d["deleted_branch"])
        self.assertFalse(Path(path).exists())
        self.assertNotIn("feat/g1", self.branches())

    def test_remove_unmerged_without_force_reports_false(self):
        _rc, out, _e = self.new("g2", "git")
        path = json.loads(out)["wt_path"]
        (Path(path) / "work.txt").write_text("w\n")
        subprocess.run(["git", "-C", path, "add", "-A"], check=True)
        subprocess.run(["git", "-C", path, "commit", "-q", "-m", "x"], check=True)
        self.git("push", "-q", "origin", "feat/g2")
        rc, out, err = self.remove(path, "git", "--delete-branch")
        self.assertEqual(rc, 0, err)
        self.assertFalse(json.loads(out)["deleted_branch"])
        self.assertIn("feat/g2", self.branches())

    def test_remove_dirty_requires_force(self):
        _rc, out, _e = self.new("g3", "git")
        path = Path(json.loads(out)["wt_path"])
        (path / "dirty.txt").write_text("x")
        rc, _o, _e2 = self.remove(str(path), "git")
        self.assertNotEqual(rc, 0)
        self.assertTrue(path.exists())
        rc2, out2, err2 = self.remove(str(path), "git", "--force", "--delete-branch")
        self.assertEqual(rc2, 0, err2)
        self.assertTrue(json.loads(out2)["deleted_branch"])
        self.assertFalse(path.exists())

    def test_remove_fast(self):
        _rc, out, _e = self.new("g4", "git")
        path = Path(json.loads(out)["wt_path"])
        rc, out2, err = self.remove(str(path), "git", "--fast", "--delete-branch")
        self.assertEqual(rc, 0, err)
        self.assertTrue(json.loads(out2)["deleted_branch"])
        self.assertFalse(path.exists())
        self.assertNotIn("feat/g4", self.branches())

    def test_remove_fast_force_deletes_unpushed_branch(self):
        _rc, out, _e = self.new("g5", "git")
        path = Path(json.loads(out)["wt_path"])
        (path / "w.txt").write_text("w\n")
        subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "x"], check=True)
        rc, out2, err = self.remove(str(path), "git", "--fast", "--force", "--delete-branch")
        self.assertEqual(rc, 0, err)
        self.assertTrue(json.loads(out2)["deleted_branch"])
        self.assertNotIn("feat/g5", self.branches())

    def test_remove_refuses_main_repo(self):
        rc, _o, _e = self.remove(str(self.repo), "git")
        self.assertNotEqual(rc, 0)
        self.assertTrue((self.repo / ".git").exists())


class TestSetupCmd(GitRepoCase):
    def test_setup_cmd_output_does_not_break_json(self):
        for backend in ("git", "wt"):
            with self.subTest(backend=backend):
                rc, out, err = self.new("sc-" + backend, backend, "--setup-cmd", "echo CHATTY; test -f .env")
                self.assertEqual(rc, 0, err)
                d = json.loads(out)
                self.assertEqual(d["backend"], "wt" if backend == "wt" and load_module().find_wt_bin() else "git")
                self.assertIn("CHATTY", err)

    def test_setup_cmd_sees_user_tool_path_under_bare_path(self):
        rc, out, err = run_cli(
            ["new", "--repo", str(self.repo), "--worktree-root", str(self.wt_root),
             "--branch-prefix", "feat/", "--no-rex", "--json", "--backend", "git",
             "--setup-cmd", "command -v git >/dev/null && echo PATH_OK", "scp", "origin/main"],
            env={"PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(rc, 0, err)
        json.loads(out)
        self.assertIn("PATH_OK", err)


class TestWorktreeGuard(GitRepoCase):
    """A submodule's `.git` is a file too — it must never be treated as a removable worktree."""

    def setUp(self):
        super().setUp()
        self.git("init", "-q", "-b", "main", "sub")
        sub = self.repo / "sub"
        subprocess.run(["git", "-C", str(sub), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(sub), "config", "user.name", "t"], check=True)
        (sub / "s.txt").write_text("s\n")
        subprocess.run(["git", "-C", str(sub), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(sub), "commit", "-qm", "sub"], check=True)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "mod")
        self.sub_dir = self.repo / "mod"

    def test_inspect_refuses_submodule(self):
        self.assertTrue((self.sub_dir / ".git").is_file())
        rc, out, _e = run_cli(["inspect", "--repo", str(self.sub_dir), "--json"])
        d = json.loads(out)
        self.assertFalse(d["ok"])
        self.assertIn("submodule", d["error"].lower())

    def test_remove_refuses_submodule(self):
        for backend in ("git", "wt"):
            with self.subTest(backend=backend):
                rc, _o, err = self.remove(str(self.sub_dir), backend, "--fast", "--force")
                self.assertNotEqual(rc, 0)
                self.assertIn("submodule", err.lower())
                self.assertTrue(self.sub_dir.is_dir())
                self.assertTrue((self.repo / ".git" / "modules" / "mod").is_dir())

    def test_linked_worktree_still_allowed(self):
        rc, out, err = self.new("ok1", "git")
        self.assertEqual(rc, 0, err)
        rc2, out2, err2 = run_cli(["inspect", "--repo", json.loads(out)["wt_path"], "--json"])
        self.assertEqual(rc2, 0, err2)
        self.assertTrue(json.loads(out2)["ok"])

    def test_guard_rejects_foreign_worktree_of_other_repo(self):
        mod = load_module()
        other = self.tmp / "other"
        other.mkdir()
        self.git("init", "-q", "-b", "main", cwd=other)
        subprocess.run(["git", "-C", str(other), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(other), "config", "user.name", "t"], check=True)
        subprocess.run(["git", "-C", str(other), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        foreign_wt = self.tmp / "foreign-wt"
        subprocess.run(
            ["git", "-C", str(other), "worktree", "add", "-q", "-b", "f1", str(foreign_wt)], check=True
        )
        self.assertIsNotNone(mod.worktree_guard(str(foreign_wt), str(self.repo)))
        self.assertIsNone(mod.worktree_guard(str(foreign_wt), str(other)))


class TestUpdaterPinsRef(unittest.TestCase):
    def test_installer_honours_ref(self):
        text = (REPO_ROOT / "install.sh").read_text()
        self.assertIn("REX_WORKTREE_REF", text)
        self.assertIn('--branch "$ref"', text)

    def test_update_refuses_without_latest_version(self):
        mod = load_module()
        import argparse
        args = argparse.Namespace(check=False, force=False)
        old_env = os.environ.get("REX_WORKTREE_REPO")
        old_fetch = getattr(mod, "fetch_remote_version")
        setattr(mod, "fetch_remote_version", lambda _repo: "")
        try:
            with self.assertRaises(SystemExit) as cm:
                mod.cmd_update(args)
            self.assertNotEqual(cm.exception.code, 0)
        finally:
            setattr(mod, "fetch_remote_version", old_fetch)
            if old_env is None:
                os.environ.pop("REX_WORKTREE_REPO", None)
            else:
                os.environ["REX_WORKTREE_REPO"] = old_env


class TestDefaultRepo(unittest.TestCase):
    def test_cli_default_repo_points_at_fork(self):
        mod = load_module()
        self.assertEqual(mod.DEFAULT_REPO, "x-thooh/rex-worktree")

    def test_installer_default_repo_points_at_fork(self):
        text = (REPO_ROOT / "install.sh").read_text()
        self.assertIn("REX_WORKTREE_REPO:-x-thooh/rex-worktree", text)
        self.assertNotIn("wuyuxiangX/rex-worktree", text)


class TestSharedCommands(GitRepoCase):
    def test_list_and_inspect_still_work(self):
        self.new("s1", "auto")
        rc, out, err = run_cli(["list", "--repo", str(self.repo), "--json"])
        self.assertEqual(rc, 0, err)
        wts = json.loads(out)["worktrees"]
        self.assertEqual(len(wts), 2)
        wt_path = next(w["path"] for w in wts if not w["is_main"])
        rc2, out2, err2 = run_cli(["inspect", "--repo", wt_path, "--json"])
        self.assertEqual(rc2, 0, err2)
        self.assertTrue(json.loads(out2)["ok"])

    def test_doctor_reports_backend(self):
        rc, out, _err = run_cli(["doctor", "--json"])
        checks = {c["check"]: c for c in json.loads(out)["checks"]}
        self.assertIn("backend", checks)
        self.assertTrue(checks["backend"]["ok"])
        self.assertTrue(checks["backend"]["detail"].startswith(("wt ", "git worktree")))


if __name__ == "__main__":
    unittest.main()
