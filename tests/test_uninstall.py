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
    def test_purge_only_removes_generated_unmodified_profiles(self):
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
                        for i, name in enumerate(("old", "work", "edited", "link"))}
            REGISTRY.save(state, profiles)
            render(home, output, state)
            del profiles["old"]
            REGISTRY.save(state, profiles)
            render(home, output, state)
            edited = output / "claude-code-edited.json"
            edited.write_text("user content")
            other = output / "claude-code-other.json"
            other.write_text("unrelated")
            link = output / "claude-code-link.json"
            link.unlink()
            link.symlink_to(output / "claude-code-work.json")
            for options in ([], ["--purge"]):
                agent = home / "Library/LaunchAgents/dev.runcat.ai-usage.plist"
                agent.parent.mkdir(parents=True, exist_ok=True)
                agent.write_bytes(plistlib.dumps({"EnvironmentVariables": {
                    "RUNCAT_AI_USAGE_OUTPUT_DIR": str(output)}}))
                subprocess.run(["/bin/sh", str(script), *options], env=env, check=True, capture_output=True)
                for name in ("old", "work"):
                    self.assertEqual((output / f"claude-code-{name}.json").exists(), not options)
                self.assertEqual(state.exists(), not options)
                self.assertEqual(edited.read_text(), "user content")
                self.assertEqual(other.read_text(), "unrelated")
                self.assertTrue(link.is_symlink())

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
