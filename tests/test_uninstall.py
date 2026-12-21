import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from claude_accounts import REGISTRY
from profiles import Profile
from receiver import render


class UninstallTests(unittest.TestCase):
    def test_purge_removes_snapshots_but_keeps_links_and_other_files(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "uninstall.sh"
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            state = home / "Library/Application Support/RunCat AI Usage/state"
            output = home / "Custom Metrics"
            # Never contact the user's launchd session.
            stub = home / "launchctl"
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
            env = {"HOME": tmp, "PATH": tmp + ":/bin:/usr/bin", "RUNCAT_AI_USAGE_PYTHON": sys.executable}
            profiles = {name: Profile(f"{i:08x}", source="telemetry")
                        for i, name in enumerate(("old", "work", "link"))}
            REGISTRY.save(state, profiles)
            render(home, output, state)
            del profiles["old"]
            REGISTRY.save(state, profiles)
            other = output / "notes.json"
            other.write_text("unrelated")
            link = output / "claude-code-link.json"
            link.unlink()
            link.symlink_to(output / "claude-code-work.json")
            agent = home / "Library/LaunchAgents/dev.runcat.ai-usage.plist"
            agent.parent.mkdir(parents=True, exist_ok=True)
            agent.write_bytes(plistlib.dumps({"EnvironmentVariables": {
                "RUNCAT_AI_USAGE_STATE_DIR": str(state),
                "RUNCAT_AI_USAGE_OUTPUT_DIR": str(output)}}))
            for options in ([], ["--purge"]):
                subprocess.run(["/bin/sh", str(script), *options], env=env, check=True, capture_output=True)
                for name in ("claude-code-old", "claude-code-work", "codex", "github-copilot"):
                    self.assertEqual((output / f"{name}.json").exists(), not options)
                self.assertFalse(agent.exists())
                self.assertEqual(state.exists(), not options)
                self.assertEqual(other.read_text(), "unrelated")
                self.assertTrue(link.is_symlink())

    def test_failed_purge_still_removes_launch_agents(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "uninstall.sh"
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            stub = home / "launchctl"
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
            agents = home / "Library/LaunchAgents"
            agents.mkdir(parents=True)
            for job in ("", ".collector", ".receiver"):
                (agents / f"dev.runcat.ai-usage{job}.plist").write_bytes(plistlib.dumps({}))
            env = {"HOME": tmp, "PATH": tmp + ":/bin:/usr/bin", "RUNCAT_AI_USAGE_PYTHON": tmp + "/missing"}
            support = home / "Library/Application Support/RunCat AI Usage"
            (support / "otel").mkdir(parents=True)
            result = subprocess.run(["/bin/sh", str(script), "--purge"], env=env, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(list(agents.iterdir()), [])
            self.assertTrue((support / "uninstalled-monitor.plist").exists())
            self.assertFalse((support / "otel").exists())

    def test_custom_state_is_reported_and_default_state_is_untouched(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "uninstall.sh"
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            stub = home / "launchctl"
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
            state = home / "shared"
            default = home / "Library/Application Support/RunCat AI Usage/state"
            for directory in (state, default):
                directory.mkdir(parents=True)
                (directory / "history.db").write_text("unrelated")
            env = {"HOME": tmp, "PATH": tmp + ":/bin:/usr/bin", "RUNCAT_AI_USAGE_PYTHON": sys.executable,
                   "RUNCAT_AI_USAGE_STATE_DIR": str(state)}
            result = subprocess.run(["/bin/sh", str(script), "--purge"], env=env,
                                    capture_output=True, text=True, check=True)
            self.assertIn(str(state), result.stderr)
            for directory in (state, default):
                self.assertEqual((directory / "history.db").read_text(), "unrelated")


class CustomStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.support = self.home / "Library/Application Support/RunCat AI Usage"
        self.support.mkdir(parents=True)
        self.state = self.home / "Private data"
        self.scripts = Path(__file__).resolve().parents[1] / "scripts"
        stub = self.home / "launchctl"
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        self.env = {"HOME": tmp.name, "PATH": tmp.name + ":/bin:/usr/bin",
                    "RUNCAT_AI_USAGE_PYTHON": sys.executable,
                    "RUNCAT_AI_USAGE_STATE_DIR": str(self.state)}

    def prepare(self):
        subprocess.run([sys.executable, "-I", str(self.scripts / "state.py"), "prepare",
                        str(self.support), str(self.state), str(self.home / "RunCatMetrics")], env=self.env, check=True)

    def uninstall(self, *args):
        return subprocess.run(["/bin/sh", str(self.scripts / "uninstall.sh"), *args],
                              env=self.env, check=True, text=True, capture_output=True)

    def test_only_purge_removes_managed_state_after_reinstall(self):
        self.prepare()
        for name in ("display.json", "history.db", "telemetry.db", "telemetry.db-wal",
                     "claude-accounts.json", "cache/codex.json",
                     "cache/claude-code-0123abcd-0123456789abcdef.json",
                     "statusline/claude-code-0123abcd.json", "collector-queue/exporter_otlp_http_runcat_metrics"):
            (self.state / name).touch()
        self.prepare()
        self.uninstall()
        self.assertTrue((self.state / "history.db").exists())
        self.uninstall("--purge")
        self.assertFalse(self.state.exists())
        self.assertFalse((self.support / "custom-state.json").exists())

    def test_keeps_other_files_links_and_replaced_subdirectories(self):
        self.prepare()
        (self.state / "history.db").touch()
        (self.state / "display.json").symlink_to(self.home / "personal")
        (self.state / "cache").rename(self.home / "original")
        (self.state / "cache").mkdir()
        (self.state / "statusline").rmdir()
        (self.state / "statusline").symlink_to(self.home)
        files = [self.home / "claude-code.json", self.state / "cache/codex.json",
                 self.state / "notes", self.state / "collector-queue/custom"]
        for path in files:
            path.write_text("keep")
        self.assertIn(str(self.state), self.uninstall("--purge").stderr)
        self.assertFalse((self.state / "history.db").exists())
        for path in files:
            self.assertEqual(path.read_text(), "keep")
        self.assertTrue((self.state / "display.json").is_symlink())
        self.assertTrue((self.state / "statusline").is_symlink())

    def test_reinstall_never_claims_existing_or_replaced_state(self):
        self.prepare()
        old = self.home / "old"
        self.state.rename(old)
        (old / "history.db").touch()
        self.state.symlink_to(old)
        self.uninstall("--purge")
        self.assertTrue((old / "history.db").exists())
        self.state.unlink()
        self.state.mkdir()
        history = self.state / "history.db"
        history.touch()
        self.prepare()
        self.assertIn(str(self.state), self.uninstall("--purge").stderr)
        self.assertTrue(history.exists())

    def test_corrupt_record_preserves_state(self):
        self.prepare()
        (self.support / "custom-state.json").write_text("{")
        history = self.state / "history.db"
        history.touch()
        self.assertIn(str(self.state), self.uninstall("--purge").stderr)
        self.assertTrue(history.exists())

    def test_purge_removes_snapshots_behind_a_linked_output(self):
        self.prepare()
        parent = self.home / "custom"
        output = parent / "metrics"
        self.env["RUNCAT_AI_USAGE_OUTPUT_DIR"] = str(output)
        render(self.home, output, self.state)
        target = self.home / "other"
        parent.rename(target)
        parent.symlink_to(target)
        self.uninstall("--purge")
        self.assertEqual(list((target / "metrics").iterdir()), [])

    def test_purge_after_uninstall_uses_saved_paths(self):
        self.prepare()
        agent = self.home / "Library/LaunchAgents/dev.runcat.ai-usage.plist"
        agent.parent.mkdir(parents=True)
        agent.write_bytes(plistlib.dumps({"EnvironmentVariables": {
            "RUNCAT_AI_USAGE_STATE_DIR": self.env.pop("RUNCAT_AI_USAGE_STATE_DIR")}}))
        (self.state / "history.db").touch()
        default = self.support / "state"
        default.mkdir()
        self.uninstall()
        self.assertFalse(agent.exists())
        self.assertTrue(self.state.exists())
        self.uninstall("--purge")
        self.assertTrue(default.exists())
        self.assertFalse((self.support / "uninstalled-monitor.plist").exists())
        self.assertFalse(self.state.exists())

        # Without saved paths, only the default locations are purged.
        self.uninstall("--purge")
        self.assertFalse(default.exists())

    def test_tilde_paths_select_the_custom_locations(self):
        self.prepare()
        (self.state / "history.db").touch()
        output = self.home / "Custom Metrics"
        output.mkdir()
        (output / "codex.json").write_text("{}")
        default = self.support / "state"
        default.mkdir()
        (default / "history.db").write_text("other")
        defaults = self.home / "RunCatMetrics"
        defaults.mkdir(exist_ok=True)
        (defaults / "codex.json").write_text("other")
        self.env["RUNCAT_AI_USAGE_STATE_DIR"] = "~/" + self.state.name
        self.env["RUNCAT_AI_USAGE_OUTPUT_DIR"] = "~/Custom Metrics"
        self.uninstall("--purge")
        self.assertFalse((self.state / "history.db").exists())
        self.assertFalse((output / "codex.json").exists())
        self.assertEqual((default / "history.db").read_text(), "other")
        self.assertEqual((defaults / "codex.json").read_text(), "other")

    def test_invalid_saved_paths_fall_back_to_default_state(self):
        self.env.pop("RUNCAT_AI_USAGE_STATE_DIR")
        for data in (b"invalid", plistlib.dumps({"EnvironmentVariables": {}}),
                     plistlib.dumps({"EnvironmentVariables": {"RUNCAT_AI_USAGE_STATE_DIR": 42}})):
            history = self.support / "state/history.db"
            history.parent.mkdir()
            history.write_text("previous installation")
            (self.support / "uninstalled-monitor.plist").write_bytes(data)
            self.uninstall("--purge")
            self.assertFalse(history.parent.exists())
