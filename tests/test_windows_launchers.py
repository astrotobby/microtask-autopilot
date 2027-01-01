import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class WindowsLauncherTests(unittest.TestCase):
    def test_check_runner_changes_to_its_own_folder_first(self):
        text = (ROOT / "run-windows-checks.bat").read_text(encoding="ascii")
        self.assertIn('cd /d "%~dp0"', text)
        self.assertLess(text.index('cd /d "%~dp0"'), text.index("py -3"))
        self.assertIn("unittest discover -s tests", text)
        self.assertEqual(text.count("microtask_monitor\\sync_reports.py") >= 2, True)

    def test_agent_startup_reuses_healthy_server_and_refuses_duplicate_listener(self):
        text = (ROOT / "start-autopilot.ps1").read_text(encoding="utf-8")
        self.assertIn('http://127.0.0.1:8765/api/healthz', text)
        self.assertIn('startup skipped.', text)
        self.assertIn('Port 8765 is occupied by an unhealthy process', text)
        self.assertLess(text.index('startup skipped.'), text.index(r'py -3 -u .\microtask_monitor\local_server.py'))

    def test_launchers_use_absolute_script_paths(self):
        text = (ROOT / "dashboard" / "open-dashboard.bat").read_text(encoding="ascii")
        self.assertIn("%~dp0", text)

    def test_autostart_installs_agent_and_continuous_watchdog(self):
        bat = (ROOT / "dashboard" / "install-autostart.bat").read_text(encoding="ascii")
        self.assertIn("install-autopilot-24x7.ps1", bat)
        script = (ROOT / "dashboard" / "install-autopilot-24x7.ps1").read_text(encoding="utf-8")
        self.assertIn('TaskName "MicrotaskAutopilotLocalAgent"', script)
        self.assertIn('TaskName "MicrotaskAutopilotWatchdog"', script)
        self.assertIn("New-ScheduledTaskTrigger -AtLogOn", script)
        self.assertIn("-RestartCount 999", script)
        self.assertIn("-StartWhenAvailable", script)
        self.assertIn("-AllowStartIfOnBatteries", script)
        self.assertIn("-DontStopIfGoingOnBatteries", script)


    def test_watchdog_checks_scheduler_heartbeat_and_has_single_cycle_mode(self):
        text = (ROOT / "watchdog-autopilot.ps1").read_text(encoding="utf-8")
        self.assertIn("/api/healthz", text)
        self.assertNotIn("/api/engine/agent", text)
        self.assertIn("$health.scheduler.alive -eq $true", text)
        self.assertIn("Health check failed $failures consecutive times", text)
        self.assertIn("local_server.py process", text)
        self.assertIn("Port 8765 is owned by an unrecognized process", text)
        self.assertIn("[switch]$Once", text)
        self.assertIn("Start-Sleep -Seconds $IntervalSeconds", text)
        self.assertIn("AUTOPILOT_RUNTIME", text)
        self.assertIn("AUTOPILOT_ALLOW_PAID_RUNNER", text)
        self.assertIn("AUTOPILOT_ENABLE_CLOUD_AI", text)

    def test_scripts_watchdog_registers_logon_unlock_and_five_minute_checks(self):
        install = (ROOT / "scripts" / "install-watchdog.ps1").read_text(encoding="utf-8")
        watch = (ROOT / "scripts" / "watchdog-autopilot.ps1").read_text(encoding="utf-8")
        self.assertIn('TaskName "MicrotaskAutopilotWatchdog"', install)
        self.assertIn("New-ScheduledTaskTrigger -AtLogOn", install)
        self.assertIn("RepetitionInterval (New-TimeSpan -Minutes 5)", install)
        self.assertIn("StateChange = 8", install)
        self.assertIn("-Force", install)
        self.assertIn("http://127.0.0.1:8765/", watch)
        self.assertIn("microtask_monitor.dealwork_receiver", watch)
        self.assertIn("scripts\\start-autopilot.ps1", watch)
        self.assertIn("duplicate launcher skipped", watch)
        self.assertIn("[switch]$Once", watch)

    def test_linux_watchdog_checks_scheduler_heartbeat(self):
        text = (ROOT / "watchdog-autopilot.sh").read_text(encoding="utf-8")
        self.assertIn("/api/healthz", text)
        self.assertIn("scheduler", text)
        self.assertIn("local_server.py", text)
        self.assertIn("--once", text)
        self.assertIn("AUTOPILOT_RUNTIME", text)
        self.assertIn("AUTOPILOT_ALLOW_PAID_RUNNER", text)
        self.assertIn("AUTOPILOT_ENABLE_CLOUD_AI", text)

    def test_batch_files_are_checked_out_with_crlf(self):
        attrs = (ROOT / ".gitattributes").read_text(encoding="ascii")
        self.assertIn("*.bat text eol=crlf", attrs)


if __name__ == "__main__":
    unittest.main()