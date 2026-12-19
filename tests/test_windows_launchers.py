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
        self.assertIn('http://127.0.0.1:8765/api/health', text)
        self.assertIn('startup skipped.', text)
        self.assertIn('Port 8765 is occupied by an unhealthy process', text)
        self.assertLess(text.index('startup skipped.'), text.index('py -3 -u .\\\\microtask_monitor\\\\local_server.py'))

    def test_launchers_use_absolute_script_paths(self):
        text = (ROOT / "dashboard" / "open-dashboard.bat").read_text(encoding="ascii")
        self.assertIn("%~dp0", text)

    def test_autostart_replaces_instead_of_duplicating_task(self):
        text = (ROOT / "dashboard" / "install-autostart.bat").read_text(encoding="ascii")
        self.assertIn("-TaskName 'MicrotaskAutopilotLocalAgent'", text)
        self.assertIn("-Force", text)
        self.assertIn("-User $env:USERNAME", text)

    def test_autostart_builds_balanced_task_argument_quotes(self):
        # Regression: doubled quotes inside powershell -Command "..." were stripped,
        # leaving an unbalanced quote in the scheduled task arguments.
        text = (ROOT / "dashboard" / "install-autostart.bat").read_text(encoding="ascii")
        self.assertNotIn('""', text)
        self.assertIn("[char]34", text)

    def test_batch_files_are_checked_out_with_crlf(self):
        attrs = (ROOT / ".gitattributes").read_text(encoding="ascii")
        self.assertIn("*.bat text eol=crlf", attrs)


if __name__ == "__main__":
    unittest.main()
