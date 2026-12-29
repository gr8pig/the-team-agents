import importlib.util
import json
import os
from pathlib import Path
import subprocess
import shutil
import signal
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "lib/claude_subscription.py"
spec = importlib.util.spec_from_file_location("guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class SubscriptionGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.env = {k: v for k, v in os.environ.items() if k not in guard.CONFLICTS}
        self.env.update(HOME=str(self.root), CLAUDE_CODE_OAUTH_TOKEN="test-token",
                        AGENT_CLAUDE_STATE_DIR=str(self.state))

    def command(self, action, code=None):
        result = [sys.executable, str(SCRIPT), action]
        if code is not None:
            result += ["--", sys.executable, "-c", code]
        return result

    def run_guard(self, action="check", code=None):
        return subprocess.run(self.command(action, code), env=self.env, cwd=self.root,
                              capture_output=True, text=True)

    def test_failed_quota_request_holds_the_next_job_without_calling_it(self):
        result = self.run_guard("run", "print('{\"is_error\":true,\"result\":\"Usage limit reached\"}')")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads((self.state / "hold.json").read_text())["reason"], "subscription_limit")
        result = self.run_guard("run", "raise AssertionError('must never launch')")
        self.assertEqual(result.returncode, guard.HELD)
        self.assertNotIn("AssertionError", result.stderr)
        self.assertEqual(self.run_guard().returncode, guard.HELD)

    def test_expired_login_holds_without_persisting_error_contents(self):
        result = self.run_guard("run", "import sys;print('Invalid OAuth token secret-sentinel',file=sys.stderr);sys.exit(1)")
        self.assertEqual(result.returncode, 1)
        hold = (self.state / "hold.json").read_text()
        self.assertIn("authentication_required", hold)
        self.assertNotIn("secret-sentinel", hold)

    def test_successful_discussion_of_rate_limits_does_not_hold(self):
        result = self.run_guard("run", "print('{\"is_error\":false,\"result\":\"Documented rate_limit_error\"}')")
        self.assertEqual(result.returncode, 0)
        self.assertFalse((self.state / "hold.json").exists())

    def test_unrelated_build_failure_does_not_hold_subscription(self):
        result = self.run_guard("run", "import sys;print('TypeScript build failed');sys.exit(2)")
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.state / "hold.json").exists())

    def test_competing_api_credential_and_project_endpoint_fail_closed(self):
        self.env["ANTHROPIC_API_KEY"] = "test-api-key"
        self.assertEqual(self.run_guard("run", "raise AssertionError('must never launch')").returncode, guard.HELD)
        del self.env["ANTHROPIC_API_KEY"]
        (self.root / ".claude").mkdir()
        (self.root / ".claude/settings.json").write_text(json.dumps({"env":{"ANTHROPIC_BASE_URL":"https://example.invalid"}}))
        self.assertEqual(self.run_guard().returncode, guard.HELD)

    def test_missing_state_or_token_fails_closed(self):
        del self.env["CLAUDE_CODE_OAUTH_TOKEN"]
        self.assertEqual(self.run_guard().returncode, guard.HELD)
        self.state.rmdir()
        self.assertEqual(self.run_guard().returncode, guard.HELD)

    def test_two_runner_processes_cannot_overlap(self):
        # The child takes a separate nonblocking lock. Without the shared guard,
        # one concurrent process would fail instead of both completing.
        code = "import fcntl,time; f=open('model.lock','a'); fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB); time.sleep(0.2); print('{}')"
        children = [subprocess.Popen(self.command("run", code), env=self.env, cwd=self.root,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
        for child in children:
            _, error = child.communicate(timeout=10)
            self.assertEqual(child.returncode, 0, error)

    def test_queue_keeps_held_work_pending_without_invoking_job(self):
        folder = self.root / "bin"
        lib = folder / "lib"
        lib.mkdir(parents=True)
        shutil.copyfile(SCRIPT, lib / SCRIPT.name)
        (self.root / "lib").mkdir()
        shutil.copyfile(SCRIPT, self.root / "lib" / SCRIPT.name)
        worker = folder / "queue-worker.sh"
        shutil.copyfile(SCRIPT.parents[1] / "queue-worker.sh", worker)
        pending = self.root / "queue/pending/t_001.json"
        pending.parent.mkdir(parents=True)
        pending.write_text('{"worker":"claude"}')
        # Claim once as the scheduler would; the queue must put this item back.
        (lib / "scheduling.py").write_text(
            "import os\nfrom pathlib import Path\np=Path(os.environ['RUNNER_ROOT'])\n"
            "q=p/'queue/pending/t_001.json'\nr=p/'queue/running/t_001.json'\n"
            "q.rename(r)\n(p/'claimed').touch()\nprint(r)\n")
        job = folder / "agent-job"
        job.write_text("#!/bin/sh\ntouch \"$RUNNER_ROOT/model-was-invoked\"\n")
        job.chmod(0o755)
        guard.write_hold(self.state, "subscription_limit")
        self.env.update(RUNNER_ROOT=str(self.root), TEAM_CLAUDE_PROVIDER="claudeai")
        child = subprocess.Popen(["bash", str(worker), "harbor"], cwd=self.root,
                                 env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 start_new_session=True)
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if (self.root / "claimed").exists() and pending.exists():
                    break
                time.sleep(0.02)
            self.assertTrue((self.root / "claimed").exists())
            self.assertTrue(pending.exists())
            self.assertFalse((self.root / "model-was-invoked").exists())
        finally:
            os.killpg(child.pid, signal.SIGTERM)
            child.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main()
