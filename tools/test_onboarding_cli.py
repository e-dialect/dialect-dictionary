"""Exercise the real novice preview entry point in a fresh tree, without Django."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]

class PreviewCliTests(unittest.TestCase):
    def test_preview_writes_nothing_and_zip_errors_have_no_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            shutil.copyfile(ROOT / 'dictionary', target / 'dictionary')
            module = target / 'apps/backend/hinghwa-dict-backend/word/resource_packages.py'
            module.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / 'apps/backend/hinghwa-dict-backend/word/resource_packages.py', module)
            package = target / 'package'
            shutil.copytree(ROOT / 'packages/examples/synthetic-legacy-v1', package)
            before = {p.relative_to(target): p.read_bytes() for p in target.rglob('*') if p.is_file()}
            env = dict(os.environ)
            env.pop('PYTHONDONTWRITEBYTECODE', None)
            result = subprocess.run([sys.executable, str(target/'dictionary'), 'preview', str(package)], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['errors'], [])
            self.assertEqual(json.loads(result.stdout)['previewMode'], 'private')
            for invalid in ['--publsih', '--publ', 'another.zip']:
                result = subprocess.run([sys.executable, str(target/'dictionary'), 'preview', str(package), invalid], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('--publish', result.stderr)
                self.assertFalse(result.stdout)
            self.assertEqual(before, {p.relative_to(target): p.read_bytes() for p in target.rglob('*') if p.is_file()})
            (target/'broken.zip').write_bytes(b'PK\x03\x04truncated')
            result = subprocess.run([sys.executable, str(target/'dictionary'), 'preview', str(target/'broken.zip')], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('Traceback', result.stderr)

class OperatorPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copyfile(ROOT / 'dictionary', self.root / 'dictionary')
        (self.root / '.env').touch()
        self.marker = self.root / 'docker-called'
        docker = self.root / 'docker'
        docker.write_text('#!/bin/sh\ntouch docker-called\necho compose-diagnostic >&2\nexit 1\n')
        docker.chmod(0o700)
        self.env = dict(PATH=str(self.root) + os.pathsep + os.environ['PATH'])

    def invoke(self, *args):
        return subprocess.run([sys.executable, str(self.root / 'dictionary'), *args],
                              cwd=self.root, env=self.env, text=True, capture_output=True)

    def test_check_rejects_extra_arguments_before_docker(self):
        for command, extra in [
            (('check', '--treafik'), '--treafik'),
            (('--treafik', 'check'), '--treafik'),
            (('check', 'config/site.json'), 'config/site.json'),
        ]:
            with self.subTest(command=command):
                result = self.invoke(*command)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(extra, result.stderr)
                self.assertIn('./dictionary check', result.stderr)
                self.assertIn('./dictionary --traefik check', result.stderr)
                self.assertIn('./dictionary --traefik-standalone check', result.stderr)
        self.assertFalse(self.marker.exists())

    def test_proxy_validates_before_docker(self):
        for mode in ['traefik', 'traefik-standalone']:
            for action in ['check', 'status', 'logs', 'start']:
                result = self.invoke('--' + mode, action)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('.env.' + mode + '.example', result.stderr)
                self.assertFalse(self.marker.exists())
            path = self.root / ('.env.' + mode)
            template = (ROOT / (path.name + '.example')).read_text()
            for key in ['DOMAIN', 'TRAEFIK_NETWORK'] + (['ACME_EMAIL'] if mode.endswith('standalone') else []):
                path.write_text('\n'.join(line if not line.startswith(key + '=') else key + '='
                                          for line in template.splitlines()))
                result = self.invoke('--' + mode, 'status')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(key, result.stderr)
                self.assertFalse(self.marker.exists())
        result = self.invoke('status')
        self.assertIn('无法读取 Docker Compose 配置', result.stderr)
        self.assertIn('compose-diagnostic', result.stderr)
        self.assertTrue(self.marker.exists())

    def test_import_accepts_proxy_mode_before_or_after_action(self):
        for mode in ['traefik', 'traefik-standalone']:
            args = ['import', str(self.root), '--importer', 'alice']
            for command in [['--' + mode, *args], [*args, '--' + mode]]:
                with self.subTest(command=command):
                    result = self.invoke(*command)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('.env.' + mode + '.example', result.stderr)
                    self.assertFalse(self.marker.exists())

    def test_import_help_errors_and_mount(self):
        package = self.root / '资料包'
        package.mkdir()
        (self.root / 'link').symlink_to(package)
        for help_flag in ['--help', '-h']:
            result = self.invoke('--traefik', 'import', help_flag)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('已有用户', result.stdout)
        for args in [[str(package)], [str(package), '--importer', ' '],
                     [str(package), '--importer', 'alice', '--pubish'],
                     ['missing', '--importer', 'alice'], ['link', '--importer', 'alice']]:
            result = self.invoke('import', *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('资料包路径', result.stderr)
        self.assertFalse(self.marker.exists())
        parse = runpy.run_path(str(ROOT / 'dictionary'))['import_arguments']
        first = parse(['--importer', 'alice', str(package)])
        self.assertEqual(first, parse([str(package), '--importer', 'alice']))
        self.assertIn(str(package.resolve()) + ':/import-package:ro', first)
        self.assertEqual(first[-4:], ['/import-package', '--apply', '--importer', 'alice'])
        archive = self.root / 'sample.zip'
        archive.touch()
        publish = parse(['--publish', str(archive), '--importer', 'alice'])
        self.assertIn(str(archive.resolve()) + ':/import-package.zip:ro', publish)
        self.assertEqual(publish[-1], '--publish')


class VersionCliTests(unittest.TestCase):
    def test_unpacked_source_never_inherits_parent_git_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            subprocess.run(['git', 'init', '--quiet', str(parent)], check=True)
            (parent / 'parent.txt').write_text('synthetic parent repository')
            subprocess.run(['git', '-C', str(parent), 'add', 'parent.txt'], check=True)
            subprocess.run(['git', '-C', str(parent), '-c', 'user.name=Synthetic Test', '-c', 'user.email=synthetic@example.test', 'commit', '--quiet', '-m', 'synthetic fixture'], check=True)
            target = parent / 'unpacked-release'
            target.mkdir()
            shutil.copyfile(ROOT / 'dictionary', target / 'dictionary')
            (target / 'VERSION').write_text('synthetic-version')
            def version():
                result = subprocess.run([sys.executable, str(target / 'dictionary'), 'version'], capture_output=True, text=True, check=True)
                return json.loads(result.stdout)
            record = version()
            self.assertEqual(record['sourceCommit'], 'unknown')
            self.assertIsNone(record['sourceDirty'])
            (target / 'RELEASE.json').write_text(json.dumps({'sourceCommit': 'synthetic-release-source'}))
            self.assertEqual(version()['sourceCommit'], 'synthetic-release-source')

if __name__ == '__main__': unittest.main()
