"""CLI runtime contracts with real Compose configuration and a synthetic daemon.

No services, volumes, accounts, or networks are created by these tests.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('docker'), 'Docker Compose executable unavailable')
class RuntimeDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ['dictionary', 'compose.yaml']:
            shutil.copyfile(ROOT / name, self.root / name)
        (self.root / 'tools').mkdir()
        shutil.copyfile(ROOT / 'tools/runtime_diagnostics.py', self.root / 'tools/runtime_diagnostics.py')
        shutil.copytree(ROOT / 'ops/compose', self.root / 'ops/compose')
        (self.root / 'config').mkdir()
        # A broken public site file must not prevent reading runtime failures.
        (self.root / 'config/site.json').write_text('{broken json')
        (self.root / '.env').write_text((ROOT / '.env.example').read_text().replace(
            'COMPOSE_PROJECT_NAME=dictionary-demo', 'COMPOSE_PROJECT_NAME=diagnostics-test')
            + '\nDICTIONARY_STANDALONE_PROJECT=diagnostics-test-standalone\n')
        for mode in ['traefik', 'traefik-standalone']:
            (self.root / ('.env.' + mode)).write_text(
                (ROOT / ('.env.' + mode + '.example')).read_text()
                .replace('ACME_EMAIL=', 'ACME_EMAIL=synthetic@example.test'))
        self.state = self.root / 'fake-state.json'
        self.calls = self.root / 'fake-calls.jsonl'
        docker = self.root / 'docker'
        docker.write_text('#!' + sys.executable + '\n' + '''
import json, pathlib, subprocess, sys
root = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with (root / 'fake-calls.jsonl').open('a') as output:
    output.write(json.dumps(args) + '\\n')
state = json.loads((root / 'fake-state.json').read_text())
if args[0] == 'compose' and 'config' in args:
    raise SystemExit(subprocess.run([REAL_DOCKER] + args).returncode)
if args[0] == 'ps':
    print('\\n'.join(json.dumps(row) for row in state['containers']))
elif args[0] == 'compose' and 'ps' in args:
    rows = state['rows']
    print(json.dumps(rows) if state.get('array') else '\\n'.join(json.dumps(row) for row in rows))
elif args[0] == 'compose' and 'logs' in args:
    print('synthetic application log')
    raise SystemExit(state.get('logExit', 0))
else:
    raise SystemExit('Unexpected Docker command: ' + repr(args))
'''.replace('REAL_DOCKER', repr(shutil.which('docker'))))
        docker.chmod(0o700)
        self.env = {key: value for key, value in os.environ.items() if key in ['PATH', 'TMPDIR', 'SYSTEMROOT']}
        self.env['PATH'] = str(self.root) + os.pathsep + self.env['PATH']
        self.configure()

    def configure(self, rows=None, containers=None, **extra):
        self.state.write_text(json.dumps(dict(rows=rows or [], containers=containers or [], **extra)))
        self.calls.write_text('')

    def invoke(self, *args):
        return subprocess.run([sys.executable, str(self.root / 'dictionary'), *args],
                              cwd=self.root, env=self.env, capture_output=True, text=True)

    def commands(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def row(self, service, **extra):
        return dict(ID=service + '-id', Name='synthetic-' + service, Service=service,
                    State='running', Health='healthy', ExitCode=0, **extra)

    def test_status_uses_all_three_modes_and_bypasses_broken_site_json(self):
        for mode in ['', '--traefik', '--traefik-standalone']:
            with self.subTest(mode=mode):
                rows = [self.row('backend'), self.row('website')]
                if mode == '--traefik-standalone':
                    rows.append(dict(self.row('proxy'), Health=''))
                self.configure(rows, array=mode == '--traefik')
                result = self.invoke(*([mode] if mode else []), 'status')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('容器已就绪', result.stdout)
                project = 'diagnostics-test-standalone' if mode == '--traefik-standalone' else 'diagnostics-test'
                self.assertIn('项目：' + project, result.stdout)
                calls = self.commands()
                prefix = ['compose', '--env-file', '.env']
                if mode:
                    prefix += ['--env-file', '.env.' + mode[2:]]
                prefix += ['-f', 'compose.yaml']
                if mode:
                    prefix += ['-f', 'ops/compose/traefik.yaml']
                if mode == '--traefik-standalone':
                    prefix += ['-f', 'ops/compose/traefik-standalone.yaml']
                self.assertEqual(calls[-1], prefix + ['ps', '--all', '--no-trunc', '--format', 'json'])
                self.assertFalse(any('logs' in call for call in calls))
                self.assertFalse((self.root / 'config/version.json').exists())
                self.assertEqual((self.root / 'config/site.json').read_text(), '{broken json')

    def test_absent_stopped_starting_and_unhealthy_are_not_ready(self):
        cases = [([], '未创建容器'),
                 ([dict(self.row('backend'), State='exited', Health='', ExitCode=2)], '退出码：2'),
                 ([dict(self.row('backend'), Health='starting'), self.row('website')], 'starting'),
                 ([dict(self.row('backend'), Health='unhealthy'), self.row('website')], 'unhealthy'),
                 ([dict(self.row('backend'), Health=''), self.row('website')], '未报告')]
        for rows, expected in cases:
            with self.subTest(expected=expected):
                self.configure(rows)
                result = self.invoke('--traefik', 'status')
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(expected, result.stdout)
                self.assertIn('./dictionary --traefik logs', result.stdout)
                self.assertNotIn('容器已就绪', result.stdout)
                self.assertNotIn('synthetic application log', result.stdout)

    def test_oneoff_management_container_is_not_a_running_backend(self):
        rows = [self.row('backend'), self.row('website')]
        self.configure(rows, containers=[{'id': 'backend-id-full-identifier', 'directory': str(self.root), 'oneoff': 'True'}])
        result = self.invoke('status')
        self.assertEqual(result.returncode, 1)
        self.assertIn('backend：未创建容器', result.stdout)

    def test_project_collision_refuses_status_and_logs_before_reading_them(self):
        for action in ['status', 'logs']:
            self.configure([self.row('backend'), self.row('website')],
                           containers=[{'id': 'backend-id', 'directory': str(self.root / 'different-install'), 'oneoff': 'False'}])
            result = self.invoke(action)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('避免查错实例', result.stderr)
            self.assertEqual(len(self.commands()), 2)
            self.assertNotIn('synthetic application log', result.stdout)

    def test_logs_default_selected_services_follow_and_process_exit(self):
        for mode, services in [([], ['backend', 'website']),
                               (['--traefik'], ['backend', 'website']),
                               (['--traefik-standalone'], ['backend', 'proxy', 'website'])]:
            self.configure()
            result = self.invoke(*mode, 'logs')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('synthetic application log', result.stdout)
            self.assertIn('项目：', result.stderr)
            self.assertEqual(self.commands()[-1][-len(services)-4:], ['logs', '--no-color', '--tail', '80'] + services)
        self.configure(logExit=7)
        result = self.invoke('logs', 'website', '--tail', '12', '--follow', 'backend')
        self.assertEqual(result.returncode, 7)
        self.assertEqual(self.commands()[-1][-7:], ['logs', '--no-color', '--tail', '12', '--follow', 'website', 'backend'])
        for args in [('logs', 'unknown'), ('logs', '--tail', '-1'), ('status', '--follow')]:
            self.configure()
            result = self.invoke(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(len(self.commands()), 1, 'Bad arguments never query runtime state or logs')

    def test_network_overlay_is_kept_in_diagnostics(self):
        self.env['DICTIONARY_SUBNET'] = '10.253.23.0/24'
        self.configure([self.row('backend'), self.row('website')])
        result = self.invoke('status')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('ops/compose/network.yaml', self.commands()[-1])


if __name__ == '__main__':
    unittest.main()
