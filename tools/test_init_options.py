"""Run first-install configuration commands in disposable trees, without Docker."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class InitOptionsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ['dictionary', 'VERSION', '.env.example', 'config/examples/coast.json']:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)

    def invoke(self, *arguments):
        # init should need neither Docker nor Git to create a usable configuration.
        env = {key: value for key, value in os.environ.items() if key in ['TMPDIR', 'SYSTEMROOT']}
        env['PATH'] = str(self.root / 'no-executables')
        return subprocess.run([sys.executable, str(self.root / 'dictionary'), 'init', *arguments],
                              cwd=self.root, env=env, capture_output=True, text=True)

    def config(self):
        environment = dict(line.split('=', 1) for line in (self.root / '.env').read_text().splitlines()
                           if line and not line.startswith('#'))
        return environment, json.loads((self.root / 'config/site.json').read_text())

    def test_custom_brand_dialect_and_port_are_generated_together(self):
        result = self.invoke('--name', '  家乡词典  ', '--dialect', '  客家话  ', '--port', '18081')
        self.assertEqual(result.returncode, 0, result.stderr)
        env, site = self.config()
        self.assertEqual(env['HTTP_PORT'], '18081')
        self.assertEqual(site['name'], '家乡词典')
        self.assertEqual(site['shortName'], '家乡词典')
        self.assertEqual(site['dialect'], {'name': '客家话', 'code': 'und'})
        self.assertEqual(site['webUrl'], 'http://localhost:18081')
        self.assertEqual(site['mobileUrl'], 'http://localhost:18081/mobile')
        self.assertEqual(site['apiBase'], '/api')
        self.assertIn('不含真实方言词典', site['contentSource']['notice'])
        self.assertRegex(env['COMPOSE_PROJECT_NAME'], r'^dictionary-[a-f0-9]{12}$')
        self.assertEqual(env['DICTIONARY_STANDALONE_PROJECT'], env['COMPOSE_PROJECT_NAME'] + '-standalone')
        self.assertIn('启动后的手机入口：http://localhost:18081/mobile/', result.stdout)

    def test_each_option_is_independent(self):
        for args, field, value in [
            (['--name', '我的词典'], 'name', '我的词典'),
            (['--dialect', '本地方言'], 'dialect', {'name': '本地方言', 'code': 'und'}),
            (['--port', '65535'], 'mobileUrl', 'http://localhost:65535/mobile'),
        ]:
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                env, site = self.config()
                self.assertEqual(site[field], value)
                if '--port' not in args:
                    self.assertEqual(env['HTTP_PORT'], '18080')
                    self.assertEqual(site['webUrl'], 'http://localhost:18080')
                (self.root / '.env').unlink()
                (self.root / 'config/site.json').unlink()

    def test_invalid_options_leave_no_generated_files(self):
        for arguments in [
            ['--name', '  '], ['--dialect', ''], ['--port', '0'], ['--port', '65536'],
            ['--port', 'abc'], ['--port', '80.5'], ['--na', 'bad'], ['--name'], ['unexpected'],
        ]:
            with self.subTest(arguments=arguments):
                result = self.invoke(*arguments)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('Traceback', result.stderr)
                for name in ['.env', 'config/site.json', 'config/version.json']:
                    self.assertFalse((self.root / name).exists(), name)

    def test_existing_or_partial_installation_is_never_rewritten(self):
        for existing in [('.env',), ('config/site.json',), ('.env', 'config/site.json')]:
            with self.subTest(existing=existing):
                for name in existing:
                    (self.root / name).write_text('operator-owned bytes\n')
                before = {path.relative_to(self.root): path.read_bytes()
                          for path in self.root.rglob('*') if path.is_file() and 'runtime' not in path.parts}
                result = self.invoke('--name', '新词典', '--port', '18081')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('本次未写入配置', result.stderr)
                self.assertIn('./dictionary init', result.stderr)
                self.assertIn('./dictionary check', result.stderr)
                after = {path.relative_to(self.root): path.read_bytes()
                         for path in self.root.rglob('*') if path.is_file() and 'runtime' not in path.parts}
                self.assertEqual(before, after)
                for name in existing:
                    (self.root / name).unlink()

    def test_no_options_keep_original_defaults_and_preserve_existing_config(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        env, site = self.config()
        self.assertEqual(site, json.loads((self.root / 'config/examples/coast.json').read_text()))
        self.assertEqual(env['HTTP_PORT'], '18080')
        first_env = (self.root / '.env').read_bytes()
        (self.root / 'config/site.json').unlink()
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / '.env').read_bytes(), first_env)
        (self.root / 'config/site.json').write_text('existing custom content\n')
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'config/site.json').read_text(), 'existing custom content\n')

    def test_init_help_describes_local_options_without_writing(self):
        result = self.invoke('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        for option in ['--name', '--dialect', '--port']:
            self.assertIn(option, result.stdout)
        self.assertFalse((self.root / '.env').exists())

    def test_second_file_failure_rolls_back_the_new_environment(self):
        initialize = runpy.run_path(str(self.root / 'dictionary'))['initialize']
        original_open = Path.open

        def interrupted_open(path, *args, **kwargs):
            if path.resolve() == (self.root / 'config/site.json').resolve() and args == ('x',):
                raise OSError('synthetic second-file failure')
            return original_open(path, *args, **kwargs)

        with patch.object(Path, 'open', interrupted_open), self.assertRaises(OSError):
            initialize(['--name', '家乡词典'])
        for name in ['.env', 'config/site.json', 'config/version.json']:
            self.assertFalse((self.root / name).exists(), name)

    def paused_process(self, script):
        process = subprocess.Popen([sys.executable, '-c', script, str(self.root)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.kill() if process.poll() is None else None)
        deadline = time.monotonic() + 15
        while not (self.root / 'paused').exists():
            if process.poll() is not None:
                self.fail('Initialization exited before the test pause: ' + process.communicate()[1])
            if time.monotonic() >= deadline:
                self.fail('Initialization did not reach the test pause')
            time.sleep(0.02)
        return process

    def test_concurrent_default_init_cannot_interleave_between_custom_files(self):
        process = self.paused_process('''
import runpy, sys
from pathlib import Path
root = Path(sys.argv[1])
initialize = runpy.run_path(str(root / 'dictionary'))['initialize']
original_open = Path.open
def paused_open(path, *args, **kwargs):
    if path.name == 'site.json' and args == ('x',):
        (root / 'paused').write_text('ready')
        sys.stdin.readline()
    return original_open(path, *args, **kwargs)
Path.open = paused_open
initialize(['--name', '并发词典', '--port', '18081'])
''')
        environment = (self.root / '.env').read_bytes()
        for arguments in [(), ('--name', '另一个词典')]:
            result = self.invoke(*arguments)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('另一个初始化正在进行', result.stderr)
            self.assertEqual((self.root / '.env').read_bytes(), environment)
            self.assertFalse((self.root / 'config/site.json').exists())
            self.assertFalse((self.root / 'config/version.json').exists())
        stdout, stderr = process.communicate('\n', timeout=15)
        self.assertEqual(process.returncode, 0, stdout + stderr)
        env, site = self.config()
        self.assertEqual(env['HTTP_PORT'], '18081')
        self.assertEqual(site['name'], '并发词典')
        self.assertEqual(site['mobileUrl'], 'http://localhost:18081/mobile')
        self.assertEqual(self.invoke().returncode, 0, 'successful initialization releases its lock')

    def test_process_exit_releases_the_lock_without_removing_its_file(self):
        process = self.paused_process('''
import runpy, sys
from pathlib import Path
root = Path(sys.argv[1])
lock = runpy.run_path(str(root / 'dictionary'))['initialization_lock']
with lock():
    (root / 'paused').write_text('ready')
    sys.stdin.readline()
''')
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        process.kill()
        process.communicate(timeout=15)
        self.assertTrue((self.root / 'runtime/init-lock.sqlite3').exists())
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / 'config/version.json').exists())


if __name__ == '__main__':
    unittest.main()
