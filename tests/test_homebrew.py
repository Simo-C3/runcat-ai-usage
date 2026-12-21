import json
import os
import plistlib
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
FORMULA = ROOT / "Formula" / "runcat-ai-usage.rb"
INSTALLER = ROOT / "scripts" / "install.sh"
TEST_WORKFLOW = ROOT / ".github" / "workflows" / "test.yml"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"


class HomebrewInstallationTests(unittest.TestCase):
    def test_formula_requires_setup_from_user_session(self):
        content = FORMULA.read_text(encoding="utf-8")
        self.assertNotIn("def post_install", content)
        self.assertNotIn("post_install_steps", content)
        self.assertIn("runcat-ai-usage-install --no-open", content)
        self.assertIn("from your user session", content)

        installer = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('if [ "$OPEN_OUTPUT" = true ]', installer)

    def test_workflows_skip_post_install_during_formula_tests(self):
        for workflow in (TEST_WORKFLOW, RELEASE_WORKFLOW):
            content = workflow.read_text(encoding="utf-8")
            self.assertIn("brew install --skip-post-install", content)

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS")
    def test_no_open_installs_monitor_without_launching_real_agent(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            launchctl = home / "bin" / "launchctl"
            launchctl.parent.mkdir()
            launchctl.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            launchctl.chmod(0o755)
            collector = home / "bin/otelcol-contrib"
            collector.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            collector.chmod(0o755)

            cache_directory = (
                home / "Library/Application Support/RunCat AI Usage/state/cache"
            )
            cache_directory.mkdir(parents=True)
            now = time.time()
            cache = {
                "attempted_at": now,
                "fetched_at": now,
                "usage": {"percentage": 10},
            }
            for filename in (
                "claude-code.json",
                "codex.json",
                "github-copilot.json",
            ):
                (cache_directory / filename).write_text(
                    json.dumps(cache), encoding="utf-8"
                )

            environment = os.environ.copy()
            environment["HOME"] = str(home)
            environment["PATH"] = "{}:{}".format(
                launchctl.parent, environment["PATH"]
            )
            environment["RUNCAT_AI_USAGE_PYTHON"] = sys.executable
            environment["RUNCAT_AI_USAGE_COLLECTOR"] = str(collector)
            result = subprocess.run(
                ["sh", str(INSTALLER), "--no-open"],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            app = (
                home / "Library/Application Support/RunCat AI Usage"
                / "RunCat AI Usage Monitor.app"
            )
            executable = app / "Contents/MacOS/RunCat AI Usage Monitor"
            self.assertTrue(executable.is_file())
            agents = home / "Library/LaunchAgents"
            for suffix in ("", ".collector", ".receiver"):
                agent = plistlib.loads((agents / ("dev.runcat.ai-usage" + suffix + ".plist")).read_bytes())
                if suffix:
                    self.assertTrue(agent["KeepAlive"])
                    self.assertNotIn("StartInterval", agent)
                else:
                    self.assertEqual(agent["StartInterval"], 60)
                    self.assertEqual(agent["ProgramArguments"][-1], "collect")
            self.assertTrue((home / "Library/Application Support/RunCat AI Usage/otel/collector.yaml").exists())
            # Mocked launchd does not run the pipeline; setup must not bypass OTLP.
            self.assertFalse(list((home / "RunCatMetrics").glob("*.json")))

            # Reinstalling preserves operator routing, credentials and the selected paths.
            config = home / "Library/Application Support/RunCat AI Usage/otel/collector.yaml"
            config.write_text(config.read_text() + "\n# operator routing\n")
            monitor_path = agents / "dev.runcat.ai-usage.plist"
            monitor = plistlib.loads(monitor_path.read_bytes())
            monitor["EnvironmentVariables"]["RUNCAT_AI_USAGE_OUTPUT_DIR"] = str(home / "Custom Metrics")
            monitor_path.write_bytes(plistlib.dumps(monitor))
            collector_path = agents / "dev.runcat.ai-usage.collector.plist"
            collector_agent = plistlib.loads(collector_path.read_bytes())
            collector_agent["EnvironmentVariables"]["RUNCAT_REMOTE_OTLP_ENDPOINT"] = "https://example.invalid"
            collector_path.write_bytes(plistlib.dumps(collector_agent))
            again = subprocess.run(["sh", str(INSTALLER), "--no-open"], env=environment,
                                   capture_output=True, text=True, timeout=60)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertIn("# operator routing", config.read_text())
            monitor = plistlib.loads(monitor_path.read_bytes())
            self.assertEqual(monitor["EnvironmentVariables"]["RUNCAT_AI_USAGE_OUTPUT_DIR"], str(home / "Custom Metrics"))
            collector_agent = plistlib.loads(collector_path.read_bytes())
            self.assertEqual(collector_agent["EnvironmentVariables"]["RUNCAT_REMOTE_OTLP_ENDPOINT"], "https://example.invalid")

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS")
    def test_custom_paths_survive_reinstall_and_purge_reports_state(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            state = home / "Custom State"
            stub = home / "launchctl"
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
            env = {"HOME": directory, "PATH": directory + ":" + os.environ["PATH"],
                   "RUNCAT_AI_USAGE_PYTHON": sys.executable, "RUNCAT_AI_USAGE_COLLECTOR": str(stub)}
            subprocess.run(["sh", str(INSTALLER), "--no-open"], check=True, capture_output=True,
                           env=dict(env, RUNCAT_AI_USAGE_STATE_DIR=str(state),
                                    RUNCAT_AI_USAGE_OUTPUT_DIR=str(home / "Custom Output")), timeout=60)
            # A new shell has no install-time state override.
            cli = [sys.executable, str(ROOT / "src/runcat_ai_usage.py"), "claude"]
            work = home / ".claude-work"
            work.mkdir()
            subprocess.run([*cli, "set", "--source", "telemetry"], env=env, check=True, capture_output=True)
            result = subprocess.run([*cli, "add", "work", str(work)], env=env, check=True,
                                    text=True, capture_output=True)
            self.assertIn(str(state), result.stdout)
            profiles = json.loads((state / "claude-accounts.json").read_text())
            self.assertEqual(profiles[""]["source"], "telemetry")
            self.assertEqual(profiles["work"]["source"], "statusline")
            subprocess.run(["sh", str(INSTALLER.with_name("uninstall.sh"))], env=env, check=True,
                           capture_output=True, timeout=60)
            saved = home / "Library/Application Support/RunCat AI Usage/uninstalled-monitor.plist"
            self.assertTrue(saved.is_file())
            subprocess.run(["sh", str(INSTALLER), "--no-open"], check=True, capture_output=True,
                           env=env, timeout=60)
            self.assertFalse(saved.exists())
            agent = home / "Library/LaunchAgents/dev.runcat.ai-usage.plist"
            paths = plistlib.loads(agent.read_bytes())["EnvironmentVariables"]
            self.assertEqual(paths["RUNCAT_AI_USAGE_STATE_DIR"], str(state))
            self.assertEqual(paths["RUNCAT_AI_USAGE_OUTPUT_DIR"], str(home / "Custom Output"))
            listing = subprocess.check_output([*cli, "list"], env=env, text=True)
            self.assertIn("(default) [telemetry]", listing)
            self.assertIn("work [statusline]", listing)
            (state / "history.db").touch()
            (home / "Custom Output" / "codex.json").write_text("{}")
            result = subprocess.run(["sh", str(INSTALLER.with_name("uninstall.sh")), "--purge"],
                                    check=True, capture_output=True, text=True, env=env, timeout=60)
            # A custom state directory is reported, not removed; its snapshots are.
            self.assertIn(str(state), result.stderr)
            self.assertTrue((state / "history.db").exists())
            self.assertFalse((home / "Custom Output" / "codex.json").exists())

    def test_installer_rejects_unknown_option_before_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = os.environ.copy()
            environment["HOME"] = directory
            result = subprocess.run(
                ["sh", str(INSTALLER), "--unknown"],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("Usage:", result.stderr)
            self.assertFalse((Path(directory) / "Library").exists())


if __name__ == "__main__":
    unittest.main()
