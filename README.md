# RunCat AI Usage

[![Test](https://github.com/Simo-C3/runcat-ai-usage/actions/workflows/test.yml/badge.svg)](https://github.com/Simo-C3/runcat-ai-usage/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/Simo-C3/runcat-ai-usage)](https://github.com/Simo-C3/runcat-ai-usage/releases)

Display Claude Code, Codex, and GitHub Copilot plan usage in
[RunCat Neo](https://github.com/runcat-dev/RunCatNeo).

```text
Claude Code
Rate:       0.3% · $2.68 / $1,000.00
Today / 1h: $0.14 / $0.03
7d Trend:   ···▁▂▅█

GitHub Copilot
Rate:       14.1% · 6,972 / 50,000 AIC
Today / 1h: 145 / 12 AIC
7d Trend:   ▁▂▃▅▆▇█
```

Plan quotas are collected every minute and sent via OTLP to an OpenTelemetry
Collector. Native agent metrics use the same Collector. A local OTLP adapter writes
[Custom Metrics JSON](https://github.com/runcat-dev/RunCatNeo/blob/main/docs/CustomMetricsSchema.md),
and keeps up to 366 days of local usage history. No Python packages are required.
Setup installs a checksum-verified official OTel Collector binary.

Configure native agents with `runcat-ai-usage agents setup all` (or select
`claude`, `codex`, `copilot`, or `vscode`). Preview with `--dry-run` and check with
`runcat-ai-usage agents status`. Copilot CLI uses the generated
`~/.local/bin/runcat-copilot` launcher. Restart agents after setup. These OTel
features are available in v0.5.1 and later.
See [OTel setup and routing](docs/otel.md) for agent configuration and external
OTLP destinations. Versions before 0.5.1 used the previous direct JSON path.

[日本語](README.ja.md)

## Documentation

Configuration, data storage, and development notes are collected in the
[project documentation](docs/README.md) (Japanese).

## Requirements

- macOS 13 or later
- RunCat Neo with Custom Metrics support
- The provider CLIs you want to monitor:
  - Claude Code, signed in
  - Codex, signed in
  - [GitHub CLI](https://cli.github.com/) with an account that has GitHub Copilot

Providers can be used independently. A missing login appears as `Unavailable`
and does not prevent the other cards from updating.

The Homebrew installation manages Python automatically. A manual installation
additionally requires `/usr/bin/python3`.

## Install with Homebrew (recommended)

```sh
brew tap Simo-C3/runcat-ai-usage https://github.com/Simo-C3/runcat-ai-usage
brew trust --formula Simo-C3/runcat-ai-usage/runcat-ai-usage
brew install runcat-ai-usage
runcat-ai-usage-install --no-open
```

The `brew trust` command grants trust to this Formula only, not to every
current or future Formula in the tap.

To upgrade:

```sh
brew update
brew upgrade runcat-ai-usage
runcat-ai-usage-install --no-open
```

After each Homebrew install or upgrade, run `runcat-ai-usage-install --no-open`
from your user session. Homebrew isolates install hooks in a temporary home, so
background setup runs separately. The setup command installs and starts the
named app, one-minute quota LaunchAgent, Collector, and receiver. Initial
snapshots arrive within 1–2 minutes; existing history is preserved.

## Install manually

```sh
git clone https://github.com/Simo-C3/runcat-ai-usage.git
cd runcat-ai-usage
./scripts/install.sh
```

The installer:

1. Creates a self-contained **RunCat AI Usage Monitor** app under
   `~/Library/Application Support/RunCat AI Usage/`.
2. Installs the pinned official Collector and registers the quota, Collector, and
   receiver LaunchAgents. Existing Collector configuration is preserved.
3. Generates snapshots through OTLP in `~/RunCatMetrics` and opens that directory.
4. Migrates history from the earlier `~/.copilot/runcat-usage-history.db`
   installation when present.

In RunCat Neo, open **Settings → Metrics → Custom Metrics**, select
**Add Custom Metrics Source**, and add:

- `~/RunCatMetrics/claude-code.json`
- `~/RunCatMetrics/codex.json`
- `~/RunCatMetrics/github-copilot.json`

This file selection is the only required RunCat GUI setup. Optionally enable
each source in the Metrics Bar to show its current rate in the menu bar.

Re-run `./scripts/install.sh` to update a manual installation.

## Claude Code profiles and data sources

The default login keeps `claude-code.json`. Register additional logins using
the same absolute `CLAUDE_CONFIG_DIR` spelling used to sign in. From a source
checkout, substitute `python3 src/runcat_ai_usage.py` for `runcat-ai-usage`.

```sh
runcat-ai-usage claude set --title Personal --plan Pro
runcat-ai-usage claude add work "$HOME/.claude-work" --title Work --plan Max
runcat-ai-usage claude add project "$HOME/.claude-project" --source telemetry
runcat-ai-usage claude list
```

New profiles default to `statusline` and require the status line setup below.
The default login and existing registrations keep their current source.
After the next update, add `~/RunCatMetrics/claude-code-work.json` and other
new files in RunCat Neo. If an additional snapshot name is already taken or
the generated file was edited, move that file aside to resume updates.
Names accept 1–48 lowercase letters, digits, hyphens
and underscores, starting with a letter or digit. Titles and plans are optional
local labels. Clear a label with `claude set work --plan ""`. Omit the name
from `set` to change the default profile.

| Source | What the monitor uses |
| --- | --- |
| `oauth` (existing default) | macOS Keychain and an unofficial usage endpoint. Shows available rolling and model-specific windows and monthly spending |
| `statusline` | Rate limits or gateway spending supplied by Claude Code through the command below |
| `telemetry` | Tokens and estimated cost emitted by Claude Code, including API or cloud setups that send these metrics |

The last two sources skip Claude credential lookup for that profile. OAuth
uses an unofficial endpoint. Review [Anthropic’s credential use rules](https://code.claude.com/docs/en/legal-and-compliance).
To switch the default login, run `runcat-ai-usage claude set --source statusline` or `runcat-ai-usage claude set --source telemetry`.
A spend
amount can be shown without a percentage when the limit is unknown. These
profiles do not retrieve organization-wide bills.

### Status line

Run `runcat-ai-usage claude set work --source statusline` and add this entry
to that profile’s Claude Code settings. Use an absolute executable path if needed.

```json
{"statusLine":{"type":"command","command":"runcat-ai-usage claude statusline work"}}
```

The CLI uses the installed monitor’s state directory unless you set
`--state-dir` or `RUNCAT_AI_USAGE_STATE_DIR` (in that order of precedence).
For a custom state directory, use the JSON printed by `claude add` or
`claude set --source statusline`. It includes the absolute `--state-dir` path.

To keep an existing status line, have its script pass a copy of its input JSON
to `runcat-ai-usage claude statusline work --quiet`. Omit `work` for the default
login. Launch Claude Code with the registered absolute `CLAUDE_CONFIG_DIR`.
Mismatched profiles are rejected. Claude Code supplies [rate_limits](https://code.claude.com/docs/en/statusline)
for Pro, Max, Ultra or a Claude apps gateway with a spend limit. For accounts
without those fields, including Team or Enterprise, use telemetry for activity.
Windows are dropped on the first refresh after their reset time.
Idle sessions may stop updating. Values older than three minutes are marked stale.

### Tokens and cost

Run setup for each additional login, even if previously configured, and restart Claude Code.

```sh
CLAUDE_CONFIG_DIR="$HOME/.claude-project" runcat-ai-usage agents setup claude
```

For linked settings or a linked config directory, use `agents run claude`
with the profile’s `CLAUDE_CONFIG_DIR`. Keep `OTEL_RESOURCE_ATTRIBUTES` in the
shell and out of shared settings so Claude Code can use the per-launch tag.

Untagged activity counts towards the default login. Past activity stays where
it was recorded. In telemetry mode the bar shows today's total for the first
configured row with data among `tokens` and `cost`. Use
`runcat-ai-usage claude remove project` to stop tracking a profile. Existing
snapshots, history and agent settings remain. Remove unused agent settings separately.

## What each value means

| Row | Meaning |
| --- | --- |
| **Rate** | Current plan utilization and, when available, used / limit |
| **Today / 1h** | Counter increase since local midnight / over the last 60 minutes |
| **Trend** | Seven oldest-to-newest buckets for the selected period; day-based periods of at least seven days align to local calendar dates, while shorter periods use equal time ranges. `·` means no history |

History starts when the monitor is installed; earlier usage cannot be
reconstructed. Today and trend rows require an absolute usage counter from the
provider.

Provider plans expose different values:

| Provider | Value used |
| --- | --- |
| Claude Code | Separate 5-hour and 7-day utilization windows; monthly extra usage shows its amount and limit, or Disabled when unavailable |
| Codex | Workspace individual spend control; if absent, the higher available rolling utilization |
| GitHub Copilot | Monthly premium request (AI Credit) quota |

## Commands

Show the persistent display settings:

```sh
runcat-ai-usage config show
```

Change the visible rows, their order, Rate format, percentage precision, label
language, and trend period:

```sh
runcat-ai-usage config set \
  --rows rate,change,trend \
  --rate-format full \
  --percentage-precision 1 \
  --language en \
  --trend-period 1w
```

- `--rows` accepts `rate`, `change`, `trend`, `remaining`, `tokens`, and `cost` in any order.
  Native tokens and estimated USD cost show today / last-hour totals when received.
  Defaults are `rate,change,trend,tokens,cost`; existing saved settings are preserved.
- `--rate-format percentage` hides the absolute used / limit values.
- `--percentage-precision` accepts `0` through `3`.
- `--language` accepts `en` or `ja` for metric row labels.
- `--trend-period` accepts `1h`, `1d`, `1w`, `1mo`, or a custom duration such
  as `90m`, `12h`, or `14d` (7 minutes through 365 days; `1mo` is 30 days).
  Periods of seven or more whole days use local calendar-date buckets; shorter
  periods are rendered as seven equal time ranges.

Settings are saved in the state directory and take effect on the next monitor
update. Restore the original display with:

```sh
runcat-ai-usage config reset
```

For a manual installation, replace `runcat-ai-usage` in these examples with
the full monitor app executable path shown below.

Check automatic updates, credentials, and provider responses without printing secrets:

```sh
runcat-ai-usage --doctor
```

The doctor checks the installed app and LaunchAgent, whether the agent is loaded
and enabled with a 60-second schedule, its last exit status, and each JSON file's
write and successful-fetch timestamps (within three minutes). It also checks the
Collector, OTLP receiver, and recent delivery. Native agents may be idle. Waiting between
runs (`not running`) is normal. Missing, stale, or unavailable data is reported
as `FAIL`, even when a direct provider connection succeeds. The command exits
with status 1 if any check fails and prints recovery commands without changing
the installation or snapshots.

The snapshot directory is read from the installed LaunchAgent. `--output-dir`
or `RUNCAT_AI_USAGE_OUTPUT_DIR` overrides it. These checks show recent monitor
activity; they do not verify that RunCat Neo has loaded the files.

For a manual installation:

```sh
"$HOME/Library/Application Support/RunCat AI Usage/RunCat AI Usage Monitor.app/Contents/MacOS/RunCat AI Usage Monitor" --doctor
```

Run an immediate update:

```sh
launchctl kickstart -k "gui/$(id -u)/dev.runcat.ai-usage"
```

Use a different snapshot directory during installation:

```sh
RUNCAT_AI_USAGE_OUTPUT_DIR="$HOME/MyMetrics" runcat-ai-usage-install
```

## Troubleshooting

Start with `runcat-ai-usage --doctor`. If the background monitor is missing or
disabled, follow the printed setup command (`runcat-ai-usage-install --no-open`
for Homebrew, or `./scripts/install.sh --no-open` from a source checkout).
For a loaded monitor with stale output, follow the printed `launchctl kickstart`
command and inspect the error log. If restarting does not help, rerun setup.
After recovery, wait 1–2 minutes and run the doctor again. For provider connection
failures, follow the sign-in guidance shown for that provider.

Inspect the monitor without exposing credentials:

```sh
tail -n 50 "$HOME/Library/Logs/RunCat AI Usage/monitor.error.log"
launchctl print "gui/$(id -u)/dev.runcat.ai-usage"
```

- **Claude Code unavailable:** sign in with Claude Code once. The first
  background Keychain access may require macOS approval.
- **Codex unavailable:** sign in with Codex and confirm `~/.codex/auth.json`
  exists.
- **GitHub Copilot unavailable:** install `gh`, run `gh auth login`, and
  confirm the active account has a Copilot entitlement.
- **Old values:** provider APIs may cache or delay usage. The monitor polls
  once per minute and keeps the last successful value during temporary errors.
- **No Today or trend row:** the account endpoint exposed only a percentage,
  not an absolute counter.

## Uninstall

Homebrew:

```sh
runcat-ai-usage-uninstall
brew uninstall runcat-ai-usage
brew untrust --formula Simo-C3/runcat-ai-usage/runcat-ai-usage
brew untap Simo-C3/runcat-ai-usage
```

Manual installation:

```sh
./scripts/uninstall.sh
```

Both methods keep history and snapshots by default. To remove them as well,
pass `--purge` to the uninstall command before uninstalling the Formula:

```sh
runcat-ai-usage-uninstall --purge
# or: ./scripts/uninstall.sh --purge
```

Remove the three Custom Metrics sources from RunCat Neo separately.

A normal uninstall retains both directories for reinstallation or a later `--purge`.
Manual `serve` uses the same output path unless overridden by `--output-dir` or
`RUNCAT_AI_USAGE_OUTPUT_DIR`. Each destination has its own snapshot hashes.
If the state path is missing, cleanup skips history and snapshots.
Use an output path without symlinks, including parent directories. Updates
and cleanup skip linked paths. Standard macOS aliases such as `/tmp` are allowed.
Additional profiles require hard links to create new snapshots safely. If the
volume does not support them, the three standard snapshots still update.
Only snapshots matching the last recorded hash are removed, including those
from removed profiles. Linked output directories and files are skipped.
For a custom state directory, automatic cleanup requires an absolute path and
a directory created by the installer. Only reserved RunCat filenames in verified
directories are removed. Pre-existing directories, links and unrecognized files
are kept. Check any reported paths for remaining data.

Even with `--purge`, native agent OTel settings, backups, and the Copilot launcher
remain. There is no automatic agent-settings removal command yet. Before
uninstalling, [restore agent settings](docs/otel.md) and remove
`~/.local/bin/runcat-copilot` if no longer needed. Preserve later configuration
changes when restoring a backup.

## Privacy and API stability

The default pipeline and history storage are local. Configured remote Collector
exporters receive metrics and their resource attributes. Credentials are read only at
request time and are never included in metrics, caches, or history. Agent setup
backups retain the complete original configuration, including any secrets already
stored there, with owner-only permissions. Claude cache and history
are separated per sign-in with an opaque credential fingerprint. See
[SECURITY.md](SECURITY.md).

Claude and Codex usage endpoints and GitHub's Copilot endpoint are not stable
public APIs. Provider updates may require changes to this project.

This project is not affiliated with RunCat Neo, Anthropic, OpenAI, or GitHub.

## Development

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
sh -n scripts/install.sh
sh -n scripts/uninstall.sh
brew style Formula/runcat-ai-usage.rb
```

The project intentionally uses only the Python standard library.
Releases are automated from SemVer tags; see [RELEASING.md](RELEASING.md).

## License

[MIT](LICENSE)
