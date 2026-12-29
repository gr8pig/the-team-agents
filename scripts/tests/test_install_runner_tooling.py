"""The runner must be able to run its tooling but never change it.

Runs the installer as the current user (owner and runner are the same account), so
this covers the layout and the checker. It cannot prove that a second account is
denied writes: run `install-runner-tooling.sh --check <root> <user>` on the host.
"""
import grp
import os
import pwd
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
INSTALLER = REPO / "scripts" / "install-runner-tooling.sh"
ME = pwd.getpwuid(os.getuid()).pw_name
ENV = {**os.environ, "TOOLING_OWNER": ME, "RUNNER_GROUP": grp.getgrgid(os.getgid()).gr_name}


def run(*args, env=ENV):
    return subprocess.run(["bash", str(INSTALLER), *args], env=env, capture_output=True, text=True)


def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


@unittest.skipIf(os.getuid() == 0, "the test seam assumes an unprivileged user")
class InstallRunnerToolingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "project"

    def install(self):
        done = run(str(REPO), str(self.root), ME)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_tooling_and_project_root_are_not_writable_by_group_or_others(self):
        self.install()
        self.assertEqual(mode(self.root), 0o750)
        for name in ("bin", "lib", "schemas", "policies"):
            self.assertEqual(mode(self.root / name), 0o750)
            for path in (self.root / name).iterdir():
                self.assertEqual(mode(path), 0o750 if name == "bin" else 0o640, path)
        for name in ("home", "repo", "worktrees", "runs", "queue", "state"):
            self.assertTrue((self.root / name).is_dir(), name)
        self.assertTrue((self.root / "bin" / "agent-job").is_file())
        self.assertTrue((self.root / "policies" / "policy.yaml").is_file())

    def test_reinstall_repairs_loosened_permissions(self):
        self.install()
        os.chmod(self.root / "policies" / "policy.yaml", 0o666)
        os.chmod(self.root, 0o770)
        self.assertNotEqual(run("--check", str(self.root), ME).returncode, 0)
        self.install()
        self.assertEqual(run("--check", str(self.root), ME).returncode, 0)

    def test_check_rejects_a_writable_or_foreign_owned_file(self):
        self.install()
        os.chmod(self.root / "lib" / "policy.py", 0o660)
        done = run("--check", str(self.root), ME)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("lib/policy.py", done.stderr)
        os.chmod(self.root / "lib" / "policy.py", 0o640)
        done = run("--check", str(self.root), ME, env={**ENV, "TOOLING_OWNER": "root"})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("not owned by root", done.stderr)

    def test_check_rejects_a_parent_directory_that_others_can_write(self):
        self.install()
        os.chmod(self.root.parent, 0o777)
        done = run("--check", str(self.root), ME)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("parent directory", done.stderr)
        os.chmod(self.root.parent, 0o700)
        self.assertEqual(run("--check", str(self.root), ME).returncode, 0)

    def test_runner_directories_may_be_group_writable_but_not_world_writable(self):
        self.install()
        os.chmod(self.root / "runs", 0o770)
        self.assertEqual(run("--check", str(self.root), ME).returncode, 0)
        os.chmod(self.root / "runs", 0o777)
        self.assertNotEqual(run("--check", str(self.root), ME).returncode, 0)

    def test_refuses_to_install_through_a_symlink(self):
        elsewhere = self.root.parent / "elsewhere"
        elsewhere.mkdir()
        self.root.mkdir()
        (self.root / "bin").symlink_to(elsewhere)
        done = run(str(REPO), str(self.root), ME)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("symlink", done.stderr)
        self.assertEqual(list(elsewhere.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
