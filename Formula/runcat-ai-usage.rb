# frozen_string_literal: true

# Homebrew Formula for the RunCat AI Usage monitor.
class RuncatAiUsage < Formula
  desc "AI plan usage cards for RunCat Neo"
  homepage "https://github.com/Simo-C3/runcat-ai-usage"
  url "https://github.com/Simo-C3/runcat-ai-usage/releases/download/v0.6.0/runcat-ai-usage-0.6.0.tar.gz"
  version "0.6.0"
  sha256 "4ac183a1c2d06781bc80dfa98d80b4393517a008c9d4921755667e3fbb6a2406"
  license "MIT"

  depends_on :macos
  depends_on "python@3.13"

  def install
    libexec.install "scripts", "src"
    libexec.install "otel" if (buildpath/"otel").directory?

    python = formula_opt_bin("python@3.13")/"python3.13"
    (bin/"runcat-ai-usage").write <<~SH
      #!/bin/sh
      export PYTHONPATH="#{libexec}/src"
      export PYTHONDONTWRITEBYTECODE=1
      exec "#{python}" -m runcat_ai_usage "$@"
    SH
    (bin/"runcat-ai-usage-install").write <<~SH
      #!/bin/sh
      export RUNCAT_AI_USAGE_PYTHON="#{python}"
      exec "#{libexec}/scripts/install.sh" "$@"
    SH
    (bin/"runcat-ai-usage-uninstall").write <<~SH
      #!/bin/sh
      export RUNCAT_AI_USAGE_PYTHON="#{python}"
      exec "#{libexec}/scripts/uninstall.sh" "$@"
    SH
    chmod 0755, bin/"runcat-ai-usage"
    chmod 0755, bin/"runcat-ai-usage-install"
    chmod 0755, bin/"runcat-ai-usage-uninstall"
  end

  def caveats
    <<~EOS
      Install or update the background monitor from your user session:
        runcat-ai-usage-install --no-open

      This starts the Collector, RunCat adapter, and automatic quota updates.

      Add the JSON files from ~/RunCatMetrics in RunCat Neo:
        Settings > Metrics > Custom Metrics > Add Custom Metrics Source

      To repair or restart the background monitor, run the same command:
        runcat-ai-usage-install

      Before uninstalling this Formula, stop the monitor with:
        runcat-ai-usage-uninstall
    EOS
  end

  test do
    assert_match "runcat-ai-usage 0.6.0", shell_output("#{bin}/runcat-ai-usage --version")
  end
end
