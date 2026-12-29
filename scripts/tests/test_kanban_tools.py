"""Offline checks for config drift and refusal before any rollback writes."""
import copy
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("kanban_tools", Path(__file__).parents[1] / "kanban-tools.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ChangeTests(unittest.TestCase):
    def setUp(self):
        self.before = {"profile": "harbor", "inventory": {"cli": ["web"], "telegram": ["web"]},
                       "settings_sha256": "settings"}
        self.after = copy.deepcopy(self.before)
        self.after["inventory"]["cli"] = ["kanban", "web"]

    def test_only_requested_cli_addition_and_repeat_are_allowed(self):
        module.check_change(self.before, self.after)
        module.check_change(self.after, self.after)

    def test_existing_tool_loss_is_rejected(self):
        self.after["inventory"]["cli"] = ["kanban"]
        with self.assertRaises(RuntimeError):
            module.check_change(self.before, self.after)

    def test_other_platform_enablement_is_rejected(self):
        self.after["inventory"]["telegram"].append("kanban")
        with self.assertRaises(RuntimeError):
            module.check_change(self.before, self.after)

    def test_other_config_changes_are_rejected(self):
        self.after["settings_sha256"] = "changed"
        with self.assertRaises(RuntimeError):
            module.check_change(self.before, self.after)


class RollbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.homes = {p: self.root if p == "default" else self.root / "profiles" / p for p in module.PROFILES}
        self.backup = self.root / ".kanban-tools-backups" / "receipt"
        self.backup.mkdir(parents=True)
        records = []
        for profile, home in self.homes.items():
            home.mkdir(parents=True, exist_ok=True)
            current = home / "config.yaml"
            current.write_bytes(b"after\n")
            original = self.backup / (profile + ".yaml")
            original.write_bytes(b"before\n")
            records.append({"profile": profile, "mode": 0o640,
                            "before_sha256": module.digest(original), "after_sha256": module.digest(current)})
        module.save_receipt(self.backup, {"changes": records})

    def test_restores_original_bytes_and_permissions(self):
        result = module.rollback(self.backup, self.homes)
        self.assertEqual(result["rolled_back"], list(module.PROFILES))
        for home in self.homes.values():
            self.assertEqual((home / "config.yaml").read_bytes(), b"before\n")
            self.assertEqual((home / "config.yaml").stat().st_mode & 0o777, 0o640)

    def test_later_edit_to_second_profile_prevents_all_restores(self):
        (self.homes["default"] / "config.yaml").write_bytes(b"later edit\n")
        with self.assertRaises(RuntimeError):
            module.rollback(self.backup, self.homes)
        self.assertEqual((self.homes["harbor"] / "config.yaml").read_bytes(), b"after\n")

    def test_tampered_backup_prevents_all_restores(self):
        (self.backup / "default.yaml").write_bytes(b"corrupted\n")
        with self.assertRaises(RuntimeError):
            module.rollback(self.backup, self.homes)
        self.assertEqual((self.homes["harbor"] / "config.yaml").read_bytes(), b"after\n")

    def test_backup_outside_receipt_root_is_rejected(self):
        with self.assertRaises(ValueError):
            module.rollback(self.root, self.homes)

    def test_symlinked_config_is_rejected(self):
        config = self.homes["default"] / "config.yaml"
        config.unlink()
        config.symlink_to(self.homes["harbor"] / "config.yaml")
        with self.assertRaises(RuntimeError):
            module.rollback(self.backup, self.homes)
        self.assertEqual((self.homes["harbor"] / "config.yaml").read_bytes(), b"after\n")


if __name__ == "__main__":
    unittest.main()
