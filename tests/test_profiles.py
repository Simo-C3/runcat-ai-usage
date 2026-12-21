import contextlib
import errno
import io
import json
import os
import plistlib
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app import doctor, main, run_once
from claude_accounts import REGISTRY, config_id
from cache import read_sample
from otlp import attribute_values, quota_resource
from config import DisplayConfig, save_display_config
from models import Usage
from providers.claude import claude_profile_key, parse_claude_usage, parse_statusline
from receiver import render
from services import services
from telemetry_store import TelemetryStore


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.state = self.home / "state"
        self.output = self.home / "output"
        self.work = self.home / "my config"
        self.work.mkdir()
        self.now = time.time()
        patch = mock.patch("app.Path.home", return_value=self.home)
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.work)})
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, payload=None, expected=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch(
                "sys.stdin", io.StringIO(json.dumps(payload))), mock.patch("time.time", return_value=self.now):
            result = main(["--state-dir", str(self.state), "claude", *map(str, args)])
        self.assertEqual(result, expected, out.getvalue())
        return out.getvalue()

    def test_legacy_registry_migration_and_independent_metadata(self):
        self.state.mkdir()
        registry = self.state / REGISTRY.filename
        registry.write_text(json.dumps({"work": config_id(self.work)}))
        self.cli("set", "--title", "個人", "--plan", "Pro", "--source", "statusline")
        self.cli("set", "work", "--title", "組織", "--plan", "Custom Plan")
        personal, work = services(self.home, self.state)[:2]
        self.assertEqual(personal.title, "個人 · Pro")
        self.assertEqual(work.title, "組織 · Custom Plan")
        self.assertEqual(work.key, "claude-code-" + config_id(self.work))
        self.assertEqual(work.filename, "claude-code-work.json")
        self.assertEqual(work.profile.source, "oauth")
        self.assertNotIn(str(self.work), registry.read_text())
        before = registry.read_bytes()
        self.cli("set", "work", "--title", "bad\ntext", expected=1)
        self.assertEqual(before, registry.read_bytes())
        self.cli("set", "work", "--plan", "")
        self.assertEqual(services(self.home, self.state)[1].title, "組織")

    def test_inaccessible_registry_never_enables_oauth(self):
        self.assertEqual(services(self.home, self.state)[0].profile.source, "oauth")
        self.cli("set", "--source", "telemetry")
        registry = self.state / REGISTRY.filename
        original = registry.read_bytes()
        with mock.patch.object(Path, "lstat", side_effect=PermissionError), contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(services(self.home, self.state)[0].fetcher)
            self.cli("set", "--title", "new", expected=1)
        self.assertEqual(registry.read_bytes(), original)

    def test_broken_registry_link_is_not_a_fresh_install(self):
        self.state.mkdir()
        registry = self.state / REGISTRY.filename
        registry.symlink_to(self.home / "missing")
        with contextlib.redirect_stderr(io.StringIO()):
            service = services(self.home, self.state)[0]
        self.assertEqual(service.profile.source, "telemetry")
        self.assertIsNone(service.fetcher)
        self.cli("set", "--title", "new", expected=1)
        self.assertTrue(registry.is_symlink())

    def test_broken_state_directory_link_never_enables_oauth(self):
        actual = self.home / "actual"
        actual.mkdir()
        self.state.symlink_to(actual)
        self.cli("set", "--source", "telemetry")
        actual.rename(self.home / "offline")
        for state in (self.state, self.state / "nested"):
            with contextlib.redirect_stderr(io.StringIO()):
                catalog = services(self.home, state)[:1]
            self.assertIsNone(catalog[0].fetcher)
            with mock.patch("app.services", return_value=catalog), mock.patch(
                    "services.load_claude_credential", side_effect=AssertionError):
                self.assertEqual(run_once(self.home, state, 0), 0)
        self.cli("set", "--title", "new", expected=1)

    def test_state_path_precedence_and_invalid_installation(self):
        agent = self.home / "Library/LaunchAgents/dev.runcat.ai-usage.plist"
        agent.parent.mkdir(parents=True)
        agent.write_bytes(plistlib.dumps({"EnvironmentVariables": {
            "RUNCAT_AI_USAGE_STATE_DIR": str(self.state)}}))
        override = self.home / "override"
        with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["claude", "set", "--source", "telemetry"]), 0)
            self.assertIsNone(services(self.home, self.state)[0].fetcher)
            with mock.patch("app.doctor", return_value=0) as doctor_check:
                self.assertEqual(main(["--doctor"]), 0)
                self.assertEqual(doctor_check.call_args.args[2], self.state)
            agent.write_bytes(b"invalid plist")
            with contextlib.redirect_stderr(io.StringIO()), mock.patch("app.run_once") as collect:
                self.assertEqual(main(["collect"]), 1)
                collect.assert_not_called()
            os.environ["RUNCAT_AI_USAGE_STATE_DIR"] = str(override)
            self.assertEqual(main(["claude", "set", "--title", "env"]), 0)
            self.cli("set", "--title", "cli")
            self.assertEqual(REGISTRY.load(override)[""].title, "env")
            self.assertEqual(REGISTRY.load(self.state)[""].title, "cli")

    def test_missing_retained_state_requires_explicit_override(self):
        saved = self.home / "Library/Application Support/RunCat AI Usage/uninstalled-monitor.plist"
        saved.parent.mkdir(parents=True)
        saved.write_bytes(plistlib.dumps({"EnvironmentVariables": {
            "RUNCAT_AI_USAGE_STATE_DIR": str(self.state)}}))
        with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch("app.run_once") as collect:
            self.assertEqual(main(["collect"]), 1)
            collect.assert_not_called()
            self.cli("set", "--source", "telemetry")
            self.assertIsNone(services(self.home, self.state)[0].fetcher)

    def test_manual_serve_uses_installed_paths_and_keeps_output_digests_separate(self):
        agent = self.home / "Library/LaunchAgents/dev.runcat.ai-usage.plist"
        agent.parent.mkdir(parents=True)
        agent.write_bytes(plistlib.dumps({"EnvironmentVariables": {
            "RUNCAT_AI_USAGE_STATE_DIR": str(self.state), "RUNCAT_AI_USAGE_OUTPUT_DIR": str(self.output)}}))
        self.cli("add", "work", self.work, "--title", "old")
        other = self.home / "alternate"
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch(
                "app.serve", side_effect=lambda home, out, state, port: render(home, out, state)):
            main(["serve"])
            card = self.output / "claude-code-work.json"
            self.assertEqual(json.loads(card.read_text())["title"], "old")
            self.assertFalse((self.home / "RunCatMetrics").exists())
            self.cli("set", "work", "--title", "new")
            os.environ["RUNCAT_AI_USAGE_OUTPUT_DIR"] = str(other)
            main(["serve"])
            self.assertEqual(json.loads((other / card.name).read_text())["title"], "new")
            main(["--output-dir", str(self.output), "serve"])
            self.assertEqual(json.loads(card.read_text())["title"], "new")

    def test_previous_snapshot_record_allows_first_update_after_upgrade(self):
        self.cli("add", "work", self.work)
        render(self.home, self.output, self.state)
        old = self.state / "profile-snapshots.json"
        next(self.state.glob("profile-snapshots-*.json")).rename(old)
        self.cli("set", "work", "--title", "updated")
        render(self.home, self.output, self.state)
        card = self.output / "claude-code-work.json"
        self.assertEqual(json.loads(card.read_text())["title"], "updated")
        self.assertTrue(list(self.state.glob("profile-snapshots-*.json")))

    def test_local_sources_never_read_keychain_or_export_titles(self):
        self.cli("set", "--source", "telemetry")
        self.cli("add", "corp", self.work, "--source", "statusline", "--title", "SecretTeam")
        payload = {"workspace": {"current_dir": "private"}, "session_id": "sensitive",
                   "rate_limits": {"five_hour": {"used_percentage": 23},
                                   "seven_day": {"used_percentage": 89, "resets_at": self.now - 1}}}
        self.assertEqual(self.cli("statusline", "corp", payload=payload), "23%\n")
        self.cli("statusline", "corp", "--quiet", payload={"cost": {"total_cost_usd": 5}})
        saved = next((self.state / "statusline").glob("*.json")).read_text()
        self.assertNotIn("private", saved)
        self.assertNotIn("sensitive", saved)
        catalog = services(self.home, self.state)[:2]
        with mock.patch("services.load_claude_credential", side_effect=AssertionError), mock.patch(
                "app.services", return_value=catalog), mock.patch("app.export_metrics") as export, mock.patch(
                "app.time.time", return_value=self.now + 30), mock.patch(
                "app.background_diagnostics", return_value=0), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(doctor(self.home, self.output, self.state), 0)
            self.assertEqual(run_once(self.home, self.state, 0), 0)
            batch = export.call_args.args[0]
            self.assertEqual(len(batch["resourceMetrics"]), 1)
            self.assertNotIn("SecretTeam", json.dumps(batch))
            self.assertNotIn("corp", json.dumps(batch))
        with TelemetryStore(self.state) as store:
            store.ingest(batch, self.now + 30)
            _, usage, stamp, ok = store.quota(catalog[1].quota_key)
            self.assertTrue(ok)
            self.assertAlmostEqual(stamp, self.now, places=5)
            self.assertEqual(usage.percentage, 23)
            self.assertIsNone(store.quota(catalog[1].key)[1])
        render(self.home, self.output, self.state, self.now + 200)
        card = json.loads((self.output / "claude-code-corp.json").read_text())
        self.assertIn("Stale", str(card["metrics"]))
        self.assertEqual(card["title"], "SecretTeam")

    def test_old_statusline_cannot_publish_to_reused_label_or_default(self):
        self.cli("add", "work", self.work, "--source", "statusline")
        self.cli("remove", "work")
        other = self.home / "other"
        other.mkdir()
        self.cli("add", "work", other, "--source", "statusline")
        self.cli("set", "--source", "statusline")
        data = {"rate_limits": {"five_hour": {"used_percentage": 80}}}
        self.cli("statusline", "work", payload=data, expected=1)
        self.cli("statusline", payload=data, expected=1)
        self.assertFalse((self.state / "statusline").exists())
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""}):
            self.cli("statusline", "work", payload=data, expected=1)
            self.assertEqual(self.cli("statusline", payload=data), "80%\n")

    def test_window_expiry_applies_to_both_replay_and_stored_metrics(self):
        self.cli("add", "work", self.work, "--source", "statusline")
        service = services(self.home, self.state)[1]
        self.cli("statusline", "work", payload={"rate_limits": {
            "five_hour": {"used_percentage": 99, "resets_at": self.now + 5},
            "seven_day": {"used_percentage": 12, "resets_at": self.now + 20},
        }})
        sample = read_sample(service.sample_path, self.now)
        resource = quota_resource(service, service.state_key(), sample, self.now)
        with TelemetryStore(self.state) as store:
            store.ingest({"resourceMetrics": [resource]}, self.now)
        self.cli("statusline", "work", payload={"rate_limits": {}})
        for seconds, expected in ((0, "99%"), (5, "12%"), (20, "N/A")):
            now = self.now + seconds
            sample = read_sample(service.sample_path, now)
            if expected == "N/A":
                self.assertIsNone(sample)
            else:
                self.assertEqual(sample.fetched_at, self.now)
                self.assertEqual(sample.usage.percentage, float(expected[:-1]))
            render(self.home, self.output, self.state, now)
            card = json.loads((self.output / service.filename).read_text())
            self.assertEqual(card["metricsBarValue"], expected)
            if seconds >= 5:
                self.assertNotIn("99%", str(card))

    def test_recalculated_gauge_has_new_time_but_original_freshness(self):
        self.cli("add", "work", self.work)
        service = services(self.home, self.state)[1]
        self.cli("statusline", "work", payload={"rate_limits": {
            "five_hour": {"used_percentage": 99, "resets_at": self.now + 5},
            "seven_day": {"used_percentage": 12, "resets_at": self.now + 300},
        }})
        with TelemetryStore(self.state) as store:
            for elapsed, expected in ((0, 99), (60, 12)):
                now = self.now + elapsed
                sample = read_sample(service.sample_path, now)
                resource = quota_resource(service, service.state_key(), sample, now)
                metrics = resource["scopeMetrics"][0]["metrics"]
                point = next(p for m in metrics if m["name"].endswith(".utilization")
                             for p in m["gauge"]["dataPoints"]
                             if attribute_values(p["attributes"])["window"] == "primary")
                self.assertEqual(point["asDouble"], expected)
                self.assertEqual(int(point["timeUnixNano"]), round(now * 1e9))
                store.ingest({"resourceMetrics": [resource]}, now)
                _, usage, fetched, _ = store.quota(service.quota_key)
                self.assertEqual(usage.percentage, expected)
                self.assertEqual(fetched, self.now)

    def test_unmanaged_and_changed_files_do_not_block_other_profiles(self):
        self.cli("add", "work", self.work)
        self.output.mkdir()
        target = self.output / "claude-code-work.json"
        for existing in ("unmanaged", "edited"):
            target.write_text(existing)
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                render(self.home, self.output, self.state)
            self.assertIn("Skipping", errors.getvalue())
            self.assertEqual(target.read_text(), existing)
            self.assertTrue((self.output / "codex.json").exists())
            target.unlink()
            render(self.home, self.output, self.state)
            self.assertEqual(json.loads(target.read_text())["title"], "Claude Code (work)")
        self.cli("set", "work", "--title", "updated")
        render(self.home, self.output, self.state)
        self.assertEqual(json.loads(target.read_text())["title"], "updated")
        target.unlink()
        target.symlink_to(self.output / "missing")
        with contextlib.redirect_stderr(io.StringIO()):
            render(self.home, self.output, self.state)
        self.assertTrue(target.is_symlink())

    def test_unreadable_snapshot_does_not_block_later_services(self):
        self.cli("add", "work", self.work)
        render(self.home, self.output, self.state)
        managed = self.output / "claude-code-work.json"
        before = managed.read_bytes()
        self.cli("set", "work", "--title", "changed")
        self.cli("add", "other", self.home)
        unmanaged = self.output / "claude-code-other.json"
        unmanaged.write_text("personal")
        (self.output / "codex.json").unlink()
        real_open = os.open

        def guarded_open(name, *args, **kwargs):
            if name == unmanaged.name:
                self.fail("unmanaged snapshot opened")
            if name == managed.name:
                raise PermissionError("access denied")
            return real_open(name, *args, **kwargs)

        with mock.patch("storage.os.open", side_effect=guarded_open), contextlib.redirect_stderr(io.StringIO()) as errors:
            render(self.home, self.output, self.state)
        self.assertIn(managed.name, errors.getvalue())
        self.assertEqual(managed.read_bytes(), before)
        self.assertEqual(unmanaged.read_text(), "personal")
        self.assertTrue((self.output / "codex.json").exists())

    def test_refresh_skips_linked_directory_and_standard_file(self):
        self.cli("add", "work", self.work)
        render(self.home, self.output, self.state)
        target = self.home / "elsewhere"
        target.mkdir()
        other = target / "codex.json"
        other.write_text("personal")
        original = self.home / "original"
        self.output.rename(original)
        self.output.symlink_to(target)
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            render(self.home, self.output, self.state)
        self.assertIn("Skipping", errors.getvalue())
        self.assertEqual(list(target.iterdir()), [other])
        self.assertEqual(other.read_text(), "personal")
        self.output.unlink()
        self.output.mkdir()
        link = self.output / "codex.json"
        link.symlink_to(other)
        with contextlib.redirect_stderr(io.StringIO()):
            render(self.home, self.output, self.state)
        self.assertTrue(link.is_symlink())
        self.assertTrue((self.output / "claude-code-work.json").is_file())

    def test_refresh_does_not_follow_swapped_output_ancestor(self):
        output = self.output / "nested" / "metrics"
        render(self.home, output, self.state)
        self.output.rename(self.home / "old")
        target = self.home / "other"
        target.mkdir()
        self.output.symlink_to(target)
        with contextlib.redirect_stderr(io.StringIO()):
            render(self.home, output, self.state)
            self.assertFalse((target / "nested").exists())
            output.mkdir(parents=True)
            personal = output / "codex.json"
            personal.write_text("personal")
            render(self.home, output, self.state)
        self.assertEqual(personal.read_text(), "personal")
        self.assertEqual(list(output.iterdir()), [personal])

    def test_standard_snapshots_do_not_require_hard_links(self):
        self.cli("add", "work", self.work)
        with mock.patch("storage.os.link", side_effect=OSError(errno.ENOTSUP, "unsupported")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            render(self.home, self.output, self.state)
        self.assertIn("claude-code-work.json", errors.getvalue())
        self.assertEqual({p.name for p in self.output.iterdir()},
                         {"claude-code.json", "codex.json", "github-copilot.json"})

    def test_gateway_spend_expires_even_without_new_status_input(self):
        self.cli("add", "work", self.work, "--source", "statusline")
        service = services(self.home, self.state)[1]
        self.cli("statusline", "work", payload={"rate_limits": {
            "spend_limit": {"used_usd": 12, "resets_at": self.now + 5}}})
        sample = read_sample(service.sample_path, self.now)
        resource = quota_resource(service, service.state_key(), sample, self.now)
        with TelemetryStore(self.state) as store:
            store.ingest({"resourceMetrics": [resource]}, self.now)
        self.assertIsNone(read_sample(service.sample_path, self.now + 6))
        render(self.home, self.output, self.state, self.now + 6)
        card = json.loads((self.output / service.filename).read_text())
        self.assertEqual(card["metricsBarValue"], "N/A")

    def test_statusline_gateway_and_absent_limits(self):
        self.assertIsNone(parse_statusline({}, self.now))
        for spend, percentage, amount in [
            ({"used_percentage": 0}, 0, None),
            ({"used_usd": 20, "limit_usd": 50}, 40, 20),
            ({"used_usd": 20}, None, 20),
        ]:
            usage = parse_statusline({"rate_limits": {"spend_limit": spend}}, self.now)
            self.assertEqual(usage.percentage, percentage)
            self.assertEqual(usage.used_amount, amount)
            self.assertEqual(usage.currency, "USD")

    def test_same_organization_without_account_id_does_not_share_history(self):
        a = {"accessToken": "first", "organizationUuid": "org"}
        b = {"accessToken": "second", "organizationUuid": "org"}
        self.assertNotEqual(claude_profile_key(a), claude_profile_key(b))

    def test_window_and_amount_only_round_trip(self):
        save_display_config(self.state, DisplayConfig(rows=("rate", "remaining")))
        limited = parse_claude_usage({"seven_day": {"utilization": 10},
                                      "seven_day_sonnet": {"utilization": 92},
                                      "extra_usage": {"used_credits": 5, "monthly_limit": 10}})
        self.assertEqual(limited.percentage, 10)
        amount = parse_claude_usage({"extra_usage": {
            "used_credits": 1234, "decimal_places": 2, "currency": "USD"}})
        self.assertIsNone(amount.percentage)
        self.assertEqual(Usage.from_dict(amount.to_dict()), amount)
        with mock.patch("services.load_claude_credential", return_value={"accessToken": "fixture"}), mock.patch(
                "services.fetch_claude_usage", side_effect=[limited, amount]):
            for expected in (limited, amount):
                self.now += 60
                with mock.patch("app.services", return_value=services(self.home, self.state)[:1]), mock.patch(
                        "app.export_metrics") as export, mock.patch("time.time", return_value=self.now):
                    run_once(self.home, self.state, 0)
                with TelemetryStore(self.state) as store:
                    store.ingest(export.call_args.args[0], self.now)
                    self.assertEqual(store.quota("claude-code")[1], expected)
        render(self.home, self.output, self.state, self.now)
        card = json.loads((self.output / "claude-code.json").read_text())
        self.assertEqual(card["metricsBarValue"], "$12.34")
        self.assertEqual(card["metrics"], [{"title": "Monthly", "formattedValue": "$12.34"}])
