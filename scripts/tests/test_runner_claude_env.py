import importlib.util
from pathlib import Path
import unittest
import subprocess
import sys
import tempfile

spec = importlib.util.spec_from_file_location("runner_claude_env", Path(__file__).parents[1] / "runner-claude-env.py")
env = importlib.util.module_from_spec(spec)
spec.loader.exec_module(env)


class ClaudeEnvTests(unittest.TestCase):
    def test_cli_writes_private_output_and_refuses_to_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            existing = Path(directory) / "existing.env"
            output = Path(directory) / "new.env"
            existing.write_text("DEEPSEEK_API_KEY=secret\nCLAUDE_CODE_USE_VERTEX=1\n")
            command = [sys.executable, spec.origin, str(existing), str(output), "--subscription"]
            completed = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout, "")
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            self.assertIn("TEAM_CLAUDE_PROVIDER=claudeai", output.read_text())
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertIn("CLAUDE_CODE_USE_VERTEX=1", existing.read_text())

    def test_subscription_removes_competing_providers_and_keeps_other_engines(self):
        result = env.subscription("DEEPSEEK_API_KEY=keep\nTEAM_API_TOKEN=keep\nCLAUDE_CODE_USE_VERTEX=1\nANTHROPIC_API_KEY=remove\nANTHROPIC_BASE_URL=remove\nCLAUDE_CODE_OAUTH_TOKEN=keep-token\nVERTEX_REGION_TEST=remove\nAGENT_CLAUDE_MAX_TURNS=8\n")
        self.assertNotIn("remove", result)
        self.assertNotIn("CLAUDE_CODE_USE_VERTEX", result)
        self.assertIn("DEEPSEEK_API_KEY=keep\nTEAM_API_TOKEN=keep", result)
        self.assertIn("AGENT_CLAUDE_MAX_TURNS=8", result)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN=keep-token", result)
        self.assertEqual(env.subscription(result), result)

    def test_deploy_keeps_subscription_and_permissions_but_rotates_other_keys(self):
        result = env.merge("TEAM_CLAUDE_PROVIDER=claudeai\nANTHROPIC_MODEL=sonnet\nCLAUDE_CODE_OAUTH_TOKEN=keep-token\nAGENT_CLAUDE_PERMISSION_MODE=acceptEdits\nDEEPSEEK_API_KEY=old\n", "CLAUDE_CODE_USE_VERTEX=1\nANTHROPIC_MODEL=old\nDEEPSEEK_API_KEY=new\n")
        self.assertNotIn("VERTEX", result)
        self.assertNotIn("old", result)
        self.assertIn("ANTHROPIC_MODEL=sonnet", result)
        self.assertIn("AGENT_CLAUDE_PERMISSION_MODE=acceptEdits", result)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN=keep-token", result)
        self.assertIn("DEEPSEEK_API_KEY=new", result)

    def test_deploy_preserves_existing_vertex_model(self):
        self.assertIn("ANTHROPIC_MODEL=current", env.merge("CLAUDE_CODE_USE_VERTEX=1\nANTHROPIC_MODEL=current\n", "ANTHROPIC_MODEL=retired\n"))

    def test_new_runner_uses_generated_defaults(self):
        self.assertEqual(env.merge("", "CLAUDE_CODE_USE_VERTEX=1\n"), "CLAUDE_CODE_USE_VERTEX=1\n")


if __name__ == "__main__":
    unittest.main()
