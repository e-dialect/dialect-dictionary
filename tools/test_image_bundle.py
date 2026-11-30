"""Image transfer integrity and fail-before-load regressions; no Docker daemon needed."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('image_bundle', Path(__file__).with_name('image_bundle.py'))
bundle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle)


def fixture(directory, platform='linux/amd64', tags=None):
    os_name, architecture = platform.split('/')
    config = json.dumps({'os': os_name, 'architecture': architecture}).encode()
    image_id = 'sha256:' + hashlib.sha256(config).hexdigest()
    images = {name: {'id': image_id, 'platform': platform} for name in bundle.SERVICES}
    archive = directory / 'images.tar'
    with tarfile.open(archive, 'w') as tar:
        for name, content in {
            'manifest.json': json.dumps([{'Config': 'config.json', 'RepoTags': tags, 'Layers': []}]).encode(),
            'config.json': config,
        }.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
    record = {'schemaVersion': 1, 'images': images, 'archive': {
        'file': 'images.tar', 'bytes': archive.stat().st_size, 'sha256': bundle.file_hash(archive),
    }}
    (directory / 'images.json').write_text(json.dumps(record))
    return record


class ImageBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_check_without_docker_and_reject_changed_bytes(self):
        fixture(self.directory)
        with patch.object(bundle, 'docker', side_effect=AssertionError('check must stay offline')):
            self.assertEqual(bundle.check_bundle(self.directory)['schemaVersion'], 1)
        with (self.directory / 'images.tar').open('r+b') as stream:
            stream.seek(600)
            stream.write(b'changed')
        with patch.object(bundle.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                bundle.load_bundle(self.directory)
            run.assert_not_called()

    def test_reject_mismatched_platform_before_docker_load(self):
        fixture(self.directory)
        with patch.object(bundle, 'docker', return_value='linux/aarch64'), patch.object(bundle.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, '平台'):
                bundle.load_bundle(self.directory)
            run.assert_not_called()

    def test_load_exact_image_ids_and_emit_reusable_commands(self):
        record = fixture(self.directory)
        image = record['images']['backend']
        def docker(*args):
            if args[0] == 'info':
                return 'linux/x86_64'
            self.assertEqual(args, ('image', 'inspect', image['id']))
            return json.dumps([{'Id': image['id'], 'Os': 'linux', 'Architecture': 'amd64'}])
        with patch.object(bundle, 'docker', side_effect=docker), patch.object(bundle.subprocess, 'run') as run, patch('sys.stdout', new_callable=io.StringIO) as output:
            bundle.load_bundle(self.directory)
            run.assert_called_once_with(['docker', 'image', 'load', '--input', str(self.directory / 'images.tar')], check=True)
            self.assertIn('export BACKEND_IMAGE=' + image['id'], output.getvalue())
            self.assertIn('./dictionary start --no-build --pull never', output.getvalue())

    def test_reject_tags_and_unexpected_image_id(self):
        fixture(self.directory, tags=['unrelated:latest'])
        with self.assertRaisesRegex(ValueError, '标签'):
            bundle.check_bundle(self.directory)
        record = fixture(self.directory)
        record['images']['backend']['id'] = 'sha256:' + 'f' * 64
        (self.directory / 'images.json').write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, 'ID'):
            bundle.check_bundle(self.directory)

    def test_invalid_json_missing_file_and_symlink_never_load(self):
        with patch.object(bundle.subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                bundle.load_bundle(self.directory)
            fixture(self.directory)
            (self.directory / 'images.json').write_text('{')
            with self.assertRaises(ValueError):
                bundle.load_bundle(self.directory)
            fixture(self.directory)
            (self.directory / 'images.tar').rename(self.directory / 'elsewhere.tar')
            (self.directory / 'images.tar').symlink_to('elsewhere.tar')
            with self.assertRaises(ValueError):
                bundle.load_bundle(self.directory)
            run.assert_not_called()

    def test_save_never_overwrites_directory_or_runs_build_pull(self):
        metadata = {'id': 'sha256:' + '0' * 64, 'platform': 'linux/amd64'}
        with patch.object(bundle, 'inspect_image', return_value=metadata), patch.object(bundle.subprocess, 'run') as run:
            with self.assertRaises(FileExistsError):
                bundle.save_bundle(self.directory, 'backend', 'website')
            run.assert_not_called()
        output = self.directory / 'new'
        def save(command, check):
            self.assertEqual(command, ['docker', 'image', 'save', '--output', str(output / 'images.tar'), metadata['id']])
            fixture(output)
        with patch.object(bundle, 'inspect_image', return_value=metadata), patch.object(bundle.subprocess, 'run', side_effect=save), patch.object(bundle, 'verify_archive'):
            bundle.save_bundle(output, 'backend', 'website')
            self.assertEqual(json.loads((output / 'images.json').read_text())['images']['backend'], metadata)


if __name__ == '__main__':
    unittest.main()
