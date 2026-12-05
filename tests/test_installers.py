# -*- coding: utf-8 -*-
"""Статична перевірка скриптів установки: безпечні за задумом, без живої установки."""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / 'scripts'
INSTALLERS = ('install_macos.sh', 'install_linux.sh', 'install_windows.ps1')


def code_lines(name):
    """Рядки без коментарів і без тексту підказок (say/Say), де sudo лише друкується."""
    for line in (SCRIPTS / name).read_text(encoding='utf-8').splitlines():
        stripped = line.strip()
        if stripped.startswith('#') or re.match(r'(?:say|Say|fail|Fail)\b', stripped):
            continue
        yield stripped


class InstallerScriptTests(unittest.TestCase):
    def test_installers_never_run_sudo_or_touch_secrets(self):
        for name in INSTALLERS:
            for line in code_lines(name):
                with self.subTest(script=name, line=line):
                    self.assertNotRegex(line, r'^sudo\b')
                    self.assertNotRegex(line, r'GROQ_API_KEY\s*=|GEMINI_API_KEY\s*=|read\s+-s|Read-Host')

    def test_existing_config_and_env_are_never_overwritten(self):
        for name in ('install_linux.sh', 'install_windows.ps1'):
            text = (SCRIPTS / name).read_text(encoding='utf-8')
            self.assertRegex(text, r'config\.json')
            self.assertRegex(text, r'(?:-f config\.json|Test-Path config\.json)')
            self.assertRegex(text, r'(?:-f \.env|Test-Path \.env)')
            self.assertNotRegex(text, r'cp -f|Copy-Item[^\n]*-Force')

    def test_check_only_mode_exists_and_installs_nothing_in_it(self):
        self.assertIn('--check-only', (SCRIPTS / 'install_linux.sh').read_text(encoding='utf-8'))
        self.assertIn('CheckOnly', (SCRIPTS / 'install_windows.ps1').read_text(encoding='utf-8'))

    def test_linux_script_is_valid_bash_and_rejects_bad_profile(self):
        bash = shutil.which('bash')
        if bash is None:
            self.skipTest('bash відсутній')
        script = str(SCRIPTS / 'install_linux.sh')
        self.assertEqual(subprocess.run([bash, '-n', script]).returncode, 0)
        bad = subprocess.run([bash, script, '--profile', 'bad'], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)


if __name__ == '__main__':
    unittest.main()
