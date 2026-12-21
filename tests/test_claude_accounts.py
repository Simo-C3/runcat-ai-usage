import hashlib
import io
import json
import os
import shlex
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

    def test_shared_settings_are_not_tagged_even_via_real_path(self):
        target = self.home / "shared.json"
        target.write_text("{}")
        other = self.home / ".claude-other"
        other.mkdir()
        for folder in (self.directory, other):
            (folder / "settings.json").symlink_to(target)
        for folder in (self.directory, other):
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(folder)}):
                self.assertEqual(self.cli("agents", "setup", "claude", "--config-path", target), 1)
                self.assertEqual(target.read_text(), "{}")
                with mock.patch("shutil.which", return_value="/bin/claude"), mock.patch("os.execve") as run:
                    self.assertEqual(self.cli("agents", "run", "claude"), 0)
                    tag = hashlib.sha256(str(folder).encode()).hexdigest()[:8]
                    self.assertIn("runcat.claude_config=" + tag, run.call_args.args[2]["OTEL_RESOURCE_ATTRIBUTES"])

    def test_explicit_config_path_cannot_tag_a_linked_directory(self):
        shared = self.home / "shared"
        shared.mkdir()
        original = shared / "settings.json"
        original.write_text("{}")
        link = self.home / "linked"
        link.symlink_to(shared)
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.directory)}):
            self.assertEqual(self.cli("agents", "setup", "claude", "--config-path", link / "settings.json"), 1)
            self.assertEqual(original.read_text(), "{}")
            self.assertEqual(list(shared.iterdir()), [original])
            self.assertEqual(self.cli("agents", "setup", "claude", "--config-path", original), 0)
            self.assertIn(self.identifier, original.read_text())

    def test_settings_cannot_override_another_profile_or_shadow_launch_tag(self):
        target = self.directory / "settings.json"
        original = '{"env":{"OTEL_RESOURCE_ATTRIBUTES":"runcat.claude_config=12345678"}}'
        target.write_text(original)
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.directory)}), mock.patch(
                "shutil.which", return_value="/bin/claude"), mock.patch("os.execve") as run:
            self.assertEqual(self.cli("agents", "setup", "claude"), 1)
            self.assertEqual(target.read_text(), original)
            self.assertEqual(self.cli("agents", "run", "claude"), 1)
            target.write_text('{"env":{"OTEL_RESOURCE_ATTRIBUTES":"team=dev"}}')
            self.assertEqual(self.cli("agents", "run", "claude"), 1)
            run.assert_not_called()

    def test_statusline_hint_preserves_custom_directory_in_json_and_shell(self):
        self.state = self.home / """Team's "usage" $HOME"""
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(self.cli("claude", "add", "work", self.directory), 0)
        command = json.loads(out.getvalue().splitlines()[-1])["statusLine"]["command"]
        argv = shlex.split(command)
        self.assertEqual(argv, ["runcat-ai-usage", "--state-dir", str(self.state),
                                "claude", "statusline", "work"])
        sample = '{"rate_limits":{"five_hour":{"used_percentage":12}}}'
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.directory)}), \
                mock.patch("sys.stdin", io.StringIO(sample)):
            self.assertEqual(main(argv[1:]), 0)
        self.assertTrue((self.state / "statusline" / f"claude-code-{self.identifier}.json").exists())
