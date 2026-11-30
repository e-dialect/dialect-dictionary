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
    images, archives = {}, {}
    for service in bundle.SERVICES:
        config = json.dumps({'os': os_name, 'architecture': architecture, 'role': service}).encode()
        image_id = 'sha256:' + hashlib.sha256(config).hexdigest()
        images[service] = {'id': image_id, 'platform': platform}
        archive = directory / (service + '.tar')
        with tarfile.open(archive, 'w') as tar:
            for name, content in {
                'manifest.json': json.dumps([{'Config': 'config.json', 'RepoTags': tags, 'Layers': []}]).encode(),
                'config.json': config,
            }.items():
                member = tarfile.TarInfo(name)
                member.size = len(content)
                tar.addfile(member, io.BytesIO(content))
        archives[service] = {'file': archive.name, 'bytes': archive.stat().st_size, 'sha256': bundle.file_hash(archive)}
    record = {'schemaVersion': 2, 'images': images, 'archives': archives}
    (directory / 'images.json').write_text(json.dumps(record))
    return record


def add_oci(directory, annotation=None, platform='linux/amd64', wrong_digest=False):
    os_name, architecture = platform.split('/')
    config = json.dumps({'os': os_name, 'architecture': architecture, 'role': 'backend'}).encode()
    entries = {}
    def descriptor(content, media_type):
        digest = hashlib.sha256(content).hexdigest()
        entries['blobs/sha256/' + digest] = content
        return {'mediaType': media_type, 'digest': 'sha256:' + digest, 'size': len(content)}
    config_desc = descriptor(config, 'application/vnd.oci.image.config.v1+json')
    manifest = json.dumps({'schemaVersion': 2, 'config': config_desc, 'layers': []}).encode()
    image = descriptor(manifest, 'application/vnd.oci.image.manifest.v1+json')
    if annotation:
        image['annotations'] = {annotation: 'review-fixture:latest'}
    if wrong_digest:
        entries['blobs/sha256/' + image['digest'][7:]] = b'{}'
    nested = descriptor(json.dumps({'schemaVersion': 2, 'manifests': [image]}).encode(), 'application/vnd.oci.image.index.v1+json')
    entries['index.json'] = json.dumps({'schemaVersion': 2, 'manifests': [nested]}).encode()
    archive = directory / 'backend.tar'
    with tarfile.open(archive, 'a') as tar:
        for name, content in entries.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
    record = json.loads((directory / 'images.json').read_text())
    record['archives']['backend']['bytes'] = archive.stat().st_size
    record['archives']['backend']['sha256'] = bundle.file_hash(archive)
    (directory / 'images.json').write_text(json.dumps(record))
    return image, nested


class ImageBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_check_without_docker_and_reject_changed_bytes(self):
        fixture(self.directory)
        with patch.object(bundle, 'docker', side_effect=AssertionError('check must stay offline')):
            self.assertEqual(bundle.check_bundle(self.directory)['schemaVersion'], 2)
        with (self.directory / 'website.tar').open('r+b') as stream:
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
            self.assertEqual(args[:2], ('image', 'inspect'))
            self.assertIn(args[2], [value['id'] for value in record['images'].values()])
            return json.dumps([{'Id': args[2], 'Os': 'linux', 'Architecture': 'amd64'}])
        with patch.object(bundle, 'docker', side_effect=docker), patch.object(bundle.subprocess, 'run') as run, patch('sys.stdout', new_callable=io.StringIO) as output:
            bundle.load_bundle(self.directory)
            self.assertEqual([call.args[0] for call in run.call_args_list], [
                ['docker', 'image', 'load', '--input', str(self.directory / (service + '.tar'))]
                for service in bundle.SERVICES
            ])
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
            (self.directory / 'backend.tar').rename(self.directory / 'elsewhere.tar')
            (self.directory / 'backend.tar').symlink_to('elsewhere.tar')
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
            self.assertEqual(command[:4], ['docker', 'image', 'save', '--output'])
            self.assertEqual(command[5:], [metadata['id']])
            self.assertFalse(output.exists(), 'Final directory must not appear before save completes')
            fixture(Path(command[4]).parent)
        with patch.object(bundle, 'inspect_image', return_value=metadata), patch.object(bundle.subprocess, 'run', side_effect=save), patch.object(bundle, 'verify_archive'):
            bundle.save_bundle(output, 'backend', 'website')
            self.assertEqual(json.loads((output / 'images.json').read_text())['images']['backend'], metadata)

    def test_oci_graph_must_be_unnamed_and_match_legacy_manifest(self):
        fixture(self.directory)
        add_oci(self.directory)
        bundle.check_bundle(self.directory)
        for name in ('org.opencontainers.image.ref.name', 'io.containerd.image.name'):
            fixture(self.directory)
            add_oci(self.directory, annotation=name)
            with patch.object(bundle.subprocess, 'run') as run:
                with self.assertRaisesRegex(ValueError, '标签'):
                    bundle.load_bundle(self.directory)
                run.assert_not_called()
        for options in ({'platform': 'linux/arm64'}, {'wrong_digest': True}):
            fixture(self.directory)
            add_oci(self.directory, **options)
            with patch.object(bundle.subprocess, 'run') as run:
                with self.assertRaisesRegex(ValueError, 'OCI'):
                    bundle.load_bundle(self.directory)
                run.assert_not_called()

    def test_manifest_and_index_ids_map_to_receiver_available_id(self):
        record = fixture(self.directory)
        image, index = add_oci(self.directory)
        for reference in (image['digest'], index['digest']):
            saved = json.loads((self.directory / 'images.json').read_text())
            saved['images']['backend']['id'] = reference
            (self.directory / 'images.json').write_text(json.dumps(saved))
            checked = bundle.check_bundle(self.directory)
            self.assertIn(record['images']['backend']['id'], checked['resolvedReferences']['backend'])
        def inspect(reference):
            if reference not in (image['digest'], record['images']['website']['id']):
                raise bundle.subprocess.CalledProcessError(1, ['docker', 'image', 'inspect', reference])
            return {'id': reference, 'platform': 'linux/amd64'}
        with patch.object(bundle, 'docker', return_value='linux/amd64'), patch.object(bundle, 'inspect_image', side_effect=inspect), patch.object(bundle.subprocess, 'run'), patch('sys.stdout', new_callable=io.StringIO) as output:
            bundle.load_bundle(self.directory)
            self.assertIn('export BACKEND_IMAGE=' + image['digest'], output.getvalue())

    def test_duplicate_members_and_missing_layers_are_rejected_before_load(self):
        for duplicate in (True, False):
            fixture(self.directory)
            archive = self.directory / 'backend.tar'
            with tarfile.open(archive, 'a') as tar:
                content = b'[]' if duplicate else json.dumps([{
                    'Config': 'config.json', 'RepoTags': [], 'Layers': ['missing-layer.tar']
                }]).encode()
                member = tarfile.TarInfo('manifest.json')
                member.size = len(content)
                tar.addfile(member, io.BytesIO(content))
            if not duplicate:
                # Recreate a unique-member archive whose layer file is absent.
                with tarfile.open(archive) as tar:
                    config = tar.extractfile('config.json').read()
                with tarfile.open(archive, 'w') as tar:
                    for name, payload in [('manifest.json', content), ('config.json', config)]:
                        member = tarfile.TarInfo(name); member.size = len(payload)
                        tar.addfile(member, io.BytesIO(payload))
            record = json.loads((self.directory / 'images.json').read_text())
            record['archives']['backend'].update(bytes=archive.stat().st_size, sha256=bundle.file_hash(archive))
            (self.directory / 'images.json').write_text(json.dumps(record))
            with patch.object(bundle.subprocess, 'run') as run:
                with self.assertRaises((ValueError, KeyError)):
                    bundle.load_bundle(self.directory)
                run.assert_not_called()

    def test_path_alias_is_rejected_before_load(self):
        fixture(self.directory)
        archive = self.directory / 'backend.tar'
        with tarfile.open(archive, 'a') as tar:
            content = b'[]'
            member = tarfile.TarInfo('./manifest.json'); member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
        record = json.loads((self.directory / 'images.json').read_text())
        record['archives']['backend'].update(bytes=archive.stat().st_size, sha256=bundle.file_hash(archive))
        (self.directory / 'images.json').write_text(json.dumps(record))
        with patch.object(bundle.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, '非规范路径'):
                bundle.load_bundle(self.directory)
            run.assert_not_called()

    def test_failed_save_and_interrupt_cleanup_allow_same_destination_retry(self):
        metadata = {'id': 'sha256:' + '0' * 64, 'platform': 'linux/amd64'}
        output = self.directory / 'retry'
        for error in (OSError('disk full'), KeyboardInterrupt()):
            def fail(command, check):
                Path(command[4]).write_bytes(b'partial large archive')
                raise error
            with patch.object(bundle, 'inspect_image', return_value=metadata), patch.object(bundle.subprocess, 'run', side_effect=fail):
                with self.assertRaises(type(error)):
                    bundle.save_bundle(output, 'backend', 'website')
            self.assertFalse(output.exists())
            self.assertEqual(list(self.directory.iterdir()), [], 'No partial archive should remain')


if __name__ == '__main__':
    unittest.main()
