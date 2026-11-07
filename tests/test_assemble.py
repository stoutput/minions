import errno
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import tempfile
import time
import unittest

REPO = Path(__file__).resolve().parents[1]


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='minions bootstrap ')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.bins = self.root / 'bin'
        self.bins.mkdir()
        shutil.copy2(REPO / 'assemble', self.root / 'assemble')
        self.env = dict(os.environ, PATH=str(self.bins), TEST_ROOT=str(self.root), TEST_OS='Darwin',
                        TEST_READY='0', TEST_INSTALL_FAIL='0', TEST_USER_ID='0')
        (self.bins / 'dirname').symlink_to(shutil.which('dirname'))
        (self.bins / 'cp').symlink_to(shutil.which('cp'))
        self.executable('uname', 'printf "%s\\n" "$TEST_OS"\n')
        self.executable('id', 'printf "%s\\n" "$TEST_USER_ID"\n')
        self.executable('python3', '''if [ "$1" = -c ]; then
  [ "$TEST_READY" = 1 ] || [ -f "$TEST_ROOT/installed" ]
else
  printf 'LAUNCHED'
  printf ' <%s>' "$@"
  printf '\\n'
fi
''')
        shutil.copy2(self.bins / 'python3', self.root / 'python-template')
        self.executable('brew', '''if [ "$1" = --prefix ]; then
  printf '%s\\n' "$TEST_ROOT"
else
  printf '%s\\n' "$*" >> "$TEST_ROOT/package.log"
  [ "$TEST_INSTALL_FAIL" != 1 ] || exit 7
  if [ "${TEST_INSTALL_UNUSABLE:-0}" != 1 ]; then
    : > "$TEST_ROOT/installed"
  fi
  cp "$TEST_ROOT/python-template" "$TEST_ROOT/bin/python3"
fi
''')

    def executable(self, name, body):
        path = self.bins / name
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o755)

    def run_bootstrap(self, *args, terminal=False, response=''):
        command = ['/bin/sh', str(self.root / 'assemble'), *args]
        if not terminal:
            result = subprocess.run(command, env=self.env, input=response, text=True, capture_output=True)
            return result.returncode, result.stdout + result.stderr
        master, slave = pty.openpty()
        process = subprocess.Popen(command, env=self.env, stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)
        transcript = b''
        deadline = time.monotonic() + 5
        try:
            if response:
                os.write(master, response.encode())
            while time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError as error:
                        if error.errno == errno.EIO:
                            break
                        raise
                    if not chunk:
                        break
                    transcript += chunk
                elif process.poll() is not None:
                    break
            return process.wait(timeout=1), transcript.decode()
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            os.close(master)

    def test_valid_python_launches_without_installing(self):
        self.env['TEST_READY'] = '1'
        status, text = self.run_bootstrap('codex', '--skill', 'a skill')
        self.assertEqual(status, 0, text)
        self.assertIn('<codex> <--skill> <a skill>', text)
        self.assertFalse((self.root / 'package.log').exists())

    def test_missing_python_noninteractive_never_installs_even_with_yes(self):
        (self.bins / 'python3').unlink()
        status, text = self.run_bootstrap('--yes', response='yes\n')
        self.assertEqual(status, 1, text)
        self.assertIn('rerun ./assemble in a terminal', text)
        self.assertFalse((self.root / 'package.log').exists())

    def test_declining_or_empty_answer_does_not_install(self):
        for response in ('n\n', '\n'):
            status, text = self.run_bootstrap(terminal=True, response=response)
            self.assertEqual(status, 1, text)
            self.assertIn('Proposed command: brew install python', text)
            self.assertFalse((self.root / 'package.log').exists())

    def test_approved_brew_install_rechecks_python_and_preserves_args(self):
        status, text = self.run_bootstrap('codex', '--no-skills', terminal=True, response='yes\n')
        self.assertEqual(status, 0, text)
        self.assertEqual((self.root / 'package.log').read_text(), 'install python\n')
        self.assertIn('<codex> <--no-skills>', text)

    def test_approved_apt_install_uses_sudo_for_nonroot(self):
        self.env.update(TEST_OS='Linux', TEST_USER_ID='1000')
        self.executable('apt-get', (self.bins / 'brew').read_text().split('\n', 1)[1])
        self.executable('sudo', 'printf "%s\\n" "$*" > "$TEST_ROOT/sudo.log"\nexec "$@"\n')
        status, text = self.run_bootstrap('dsh', terminal=True, response='y\n')
        self.assertEqual(status, 0, text)
        self.assertEqual((self.root / 'sudo.log').read_text(), 'apt-get install python3\n')

    def test_approved_install_can_supply_missing_python(self):
        (self.bins / 'python3').unlink()
        status, text = self.run_bootstrap('codex', terminal=True, response='y\n')
        self.assertEqual(status, 0, text)
        self.assertIn('LAUNCHED', text)

    def test_successful_package_command_still_requires_working_python(self):
        self.env['TEST_INSTALL_UNUSABLE'] = '1'
        status, text = self.run_bootstrap(terminal=True, response='y\n')
        self.assertEqual(status, 1, text)
        self.assertIn('still unavailable', text)
        self.assertNotIn('LAUNCHED', text)

    def test_failed_install_does_not_launch_setup(self):
        self.env['TEST_INSTALL_FAIL'] = '1'
        status, text = self.run_bootstrap(terminal=True, response='y\n')
        self.assertEqual(status, 1, text)
        self.assertIn('Python installation failed', text)
        self.assertNotIn('LAUNCHED', text)

    def test_dry_run_never_installs_python(self):
        status, text = self.run_bootstrap('--dry-run', terminal=True, response='y\n')
        self.assertEqual(status, 1, text)
        self.assertIn('Dry runs do not install Python', text)
        self.assertFalse((self.root / 'package.log').exists())

    def test_no_supported_manager_gives_manual_guidance(self):
        (self.bins / 'brew').unlink()
        status, text = self.run_bootstrap(terminal=True)
        self.assertEqual(status, 1, text)
        self.assertIn('https://www.python.org/downloads/', text)
        self.assertFalse((self.root / 'package.log').exists())


if __name__ == '__main__':
    unittest.main()
