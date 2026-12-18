import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import main
from services import services


class ClaudeAccountTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.state = self.home / "state"
        self.directory = self.home / ".claude-work"
        self.directory.mkdir()
        self.identifier = hashlib.sha256(str(self.directory).encode()).hexdigest()[:8]
        for patch in (mock.patch("app.Path.home", return_value=self.home),
                      mock.patch("sys.stdout"), mock.patch("sys.stderr")):
            patch.start()
            self.addCleanup(patch.stop)

    def cli(self, *args):
        return main(["--state-dir", str(self.state), *map(str, args)])

    def test_registration_validation_and_removal(self):
        (self.home / ".claude").mkdir()
        for name in ("../escape", "a/b", "", "A", "."):
            self.assertEqual(self.cli("claude", "add", name, self.directory), 1)
        self.assertEqual(self.cli("claude", "add", "work", self.home / ".claude"), 1)
        self.assertEqual(self.cli("claude", "add", "work", self.directory), 0)
        self.assertEqual(self.cli("claude", "add", "other", self.directory), 1)
        self.assertEqual(self.cli("claude", "add", "work", self.home), 1)
        self.assertEqual(self.cli("config", "reset"), 0)
        default, work = services(self.home, self.state)[:2]
        self.assertEqual(default.profile.source, "oauth")
        self.assertEqual(work.filename, "claude-code-work.json")
        self.assertEqual(work.profile.source, "statusline")
        self.assertIsNone(work.fetcher)
        self.assertEqual(self.cli("claude", "remove", "work"), 0)
        self.assertEqual(len(services(self.home, self.state)), 3)

    def test_invalid_registry_does_not_stop_default_services_or_get_overwritten(self):
        self.state.mkdir()
        path = self.state / "claude-accounts.json"
        path.write_text('{"../escape":"12345678"}')
        self.assertEqual(len(services(self.home, self.state)), 3)
        self.assertEqual(self.cli("claude", "add", "work", self.directory), 1)
        self.assertIn("../escape", path.read_text())

    def test_native_setup_preserves_other_resource_attributes_and_matches_run(self):
        path = self.directory / "settings.json"
        path.write_text('{"env":{"OTEL_RESOURCE_ATTRIBUTES":"team=dev,runcat.claude_config=old"}}')
        expected = "team=dev,runcat.claude_config=" + self.identifier
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.directory),
                                          "OTEL_RESOURCE_ATTRIBUTES": "team=dev"}):
            self.assertEqual(self.cli("agents", "setup", "claude"), 0)
            self.assertEqual(self.cli("agents", "status", "claude"), 0)
            self.assertEqual(json.loads(path.read_text())["env"]["OTEL_RESOURCE_ATTRIBUTES"], expected)
            with mock.patch("shutil.which", return_value="/bin/claude"), mock.patch("os.execve") as run:
                self.assertEqual(self.cli("agents", "run", "claude"), 0)
                self.assertEqual(run.call_args.args[2]["OTEL_RESOURCE_ATTRIBUTES"], expected)

    def test_settings_symlink_target_does_not_change_telemetry_identity(self):
        target = self.home / "dotfiles" / "claude.json"
        target.parent.mkdir()
        target.write_text("{}")
        (self.directory / "settings.json").symlink_to(target)
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.directory)}):
            self.assertEqual(self.cli("agents", "setup", "claude", "--config-path", target), 0)
            self.assertEqual(self.cli("agents", "status", "claude"), 0)
        env = json.loads(target.read_text())["env"]
        self.assertEqual(env["OTEL_RESOURCE_ATTRIBUTES"], "runcat.claude_config=" + self.identifier)
