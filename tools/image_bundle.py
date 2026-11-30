#!/usr/bin/env python3
"""Transfer two explicitly selected local images with Docker save/load; never build or publish."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile

SERVICES = ('backend', 'website')
IMAGE_ID = re.compile(r'sha256:[0-9a-f]{64}')
PLATFORMS = {'linux/amd64', 'linux/arm64'}


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, stderr=subprocess.PIPE).strip()


def inspect_image(reference):
    image = json.loads(docker('image', 'inspect', reference))[0]
    image_id = image['Id']
    platform = image['Os'] + '/' + image['Architecture']
    if not IMAGE_ID.fullmatch(image_id) or platform not in PLATFORMS:
        raise ValueError('仅支持具有完整 image ID 的 linux/amd64 或 linux/arm64 镜像。')
    return {'id': image_id, 'platform': platform}


def file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def regular_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'需要普通文件：{path}')
    return path


def verify_archive(path, images):
    # Read metadata only, not layer contents. Docker classic and containerd
    # stores may identify the same image by config, manifest or index digest.
    with tarfile.open(path, 'r:') as archive:
        members = archive.getmembers()
        names = {member.name for member in members}
        if len(names) != len(members):
            raise ValueError('镜像归档包含重复文件名。')
        for member in members:
            name = member.name.rstrip('/') if member.isdir() else member.name
            normalized = PurePosixPath(name)
            if normalized.is_absolute() or '..' in normalized.parts or str(normalized) != name:
                raise ValueError('镜像归档包含非规范路径。')
        def read(name):
            member = archive.getmember(name)
            if not member.isfile() or member.size > 4 * 1024 * 1024:
                raise ValueError('镜像归档元数据无效。')
            return archive.extractfile(member).read()
        def layer(name, size=None):
            member = archive.getmember(name)
            if not member.isfile() or (size is not None and member.size != size):
                raise ValueError('镜像归档层文件缺失或大小不符。')
        manifest = json.loads(read('manifest.json'))
        if not isinstance(manifest, list) or not 1 <= len(manifest) <= 2:
            raise ValueError('归档必须只包含选定的后端和网站镜像。')
        configs, layers, references = {}, {}, {}
        for item in manifest:
            if item.get('RepoTags'):
                raise ValueError('归档包含可覆盖本机标签的镜像；请使用本工具按 image ID 重新导出。')
            config = read(item['Config'])
            image_id = 'sha256:' + hashlib.sha256(config).hexdigest()
            details = json.loads(config)
            configs[image_id] = details['os'] + '/' + details['architecture']
            layers[image_id] = item['Layers']
            for name in item['Layers']:
                layer(name)
            references[image_id] = {image_id}

        if 'index.json' in names:
            def unnamed(document):
                if isinstance(document, dict):
                    annotations = document.get('annotations') or {}
                    if any(annotations.get(key) for key in (
                            'org.opencontainers.image.ref.name', 'io.containerd.image.name')):
                        raise ValueError('归档 OCI 索引包含镜像标签，请按 image ID 重新导出。')
                    for value in document.values():
                        unnamed(value)
                elif isinstance(document, list):
                    for value in document:
                        unnamed(value)
            def blob(descriptor):
                digest = descriptor['digest']
                if not IMAGE_ID.fullmatch(digest):
                    raise ValueError('OCI 描述符摘要无效。')
                content = read('blobs/sha256/' + digest[7:])
                if hashlib.sha256(content).hexdigest() != digest[7:] or len(content) != descriptor['size']:
                    raise ValueError('OCI 描述符内容与摘要不符。')
                return json.loads(content)
            def resolve(descriptor, ancestors=()):
                unnamed(descriptor)
                digest = descriptor['digest']
                if digest in ancestors or len(ancestors) > 8 or len(references) > 32:
                    raise ValueError('OCI 索引结构超出支持范围。')
                document = blob(descriptor)
                unnamed(document)
                kind = descriptor['mediaType']
                if kind in ('application/vnd.oci.image.index.v1+json', 'application/vnd.docker.distribution.manifest.list.v2+json'):
                    found = set()
                    for child in document['manifests']:
                        found.update(resolve(child, ancestors + (digest,)))
                elif kind in ('application/vnd.oci.image.manifest.v1+json', 'application/vnd.docker.distribution.manifest.v2+json'):
                    details = blob(document['config'])
                    config_id = document['config']['digest']
                    if configs.get(config_id) != details['os'] + '/' + details['architecture']:
                        raise ValueError('OCI 索引的镜像 ID 或平台与 Docker 清单不符。')
                    oci_layers = []
                    for item in document['layers']:
                        if not IMAGE_ID.fullmatch(item['digest']):
                            raise ValueError('OCI 层摘要无效。')
                        name = 'blobs/sha256/' + item['digest'][7:]
                        layer(name, item['size'])
                        oci_layers.append(name)
                    if oci_layers != layers[config_id]:
                        raise ValueError('OCI 索引的层文件与 Docker 清单不符。')
                    found = {config_id}
                else:
                    raise ValueError('OCI 归档包含不支持的描述符类型。')
                references[digest] = found
                return found
            index = json.loads(read('index.json'))
            unnamed(index)
            oci_configs = set()
            for descriptor in index['manifests']:
                oci_configs.update(resolve(descriptor))
            if oci_configs != set(configs):
                raise ValueError('OCI 索引包含额外或缺失的镜像。')

        resolved, selected = {}, set()
        for service, image in images.items():
            matched = references.get(image['id'], set())
            if len(matched) != 1:
                raise ValueError('归档镜像 ID 无法唯一对应单平台镜像；请导出单平台镜像。')
            config_id = next(iter(matched))
            if configs[config_id] != image['platform']:
                raise ValueError('归档内镜像平台与清单不符。')
            selected.add(config_id)
            resolved[service] = [image['id']] + sorted(
                reference for reference, items in references.items()
                if items == matched and reference != image['id'])
        if selected != set(configs):
            raise ValueError('归档包含清单以外的镜像 ID。')
        return resolved


def save_bundle(directory, backend, website):
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(f'输出目录已存在，不覆盖：{directory}')
    images = {service: inspect_image(reference) for service, reference in zip(SERVICES, (backend, website))}
    if len({item['platform'] for item in images.values()}) != 1:
        raise ValueError('后端和网站镜像必须属于同一平台。')
    # Build beside the destination, and remove a partial multi-GB save on any
    # ordinary error or Ctrl+C. Only publish complete, validated files.
    with tempfile.TemporaryDirectory(prefix='.' + directory.name + '.partial-', dir=directory.parent) as temporary:
        staging = Path(temporary)
        archives = {}
        # One native save per image: some Docker versions emit an incomplete
        # OCI index when multiple untagged image IDs are saved together.
        for service, image in images.items():
            archive = staging / (service + '.tar')
            subprocess.run(['docker', 'image', 'save', '--output', str(archive), image['id']], check=True)
            verify_archive(archive, {service: image})
            archives[service] = {'file': archive.name, 'sha256': file_hash(archive), 'bytes': archive.stat().st_size}
        record = {
            'schemaVersion': 2,
            'createdAt': datetime.now(timezone.utc).isoformat(),
            'images': images,
            'archives': archives,
        }
        (staging / 'images.json').write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n')
        directory.mkdir(mode=0o700, parents=False, exist_ok=False)
        published = []
        try:
            for name in ('backend.tar', 'website.tar', 'images.json'):
                target = directory / name
                # The exclusive new directory is ours; rename also works on
                # removable filesystems (for example exFAT) without hard links.
                os.rename(staging / name, target)
                published.append(target)
        except BaseException:
            for target in published:
                target.unlink()
            directory.rmdir()
            raise
    print(f'已保存镜像包：{directory}\n平台：{images["backend"]["platform"]}\n仅含选定镜像；源码、配置和数据备份须另外准备。')


def check_bundle(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError('镜像包路径必须是普通目录。')
    record = json.loads(regular_file(directory / 'images.json').read_text())
    if record.get('schemaVersion') != 2 or set(record.get('images', {})) != set(SERVICES):
        raise ValueError('镜像包清单格式不受支持。')
    for item in record['images'].values():
        if not IMAGE_ID.fullmatch(item.get('id', '')) or item.get('platform') not in PLATFORMS:
            raise ValueError('镜像 ID 或平台无效。')
    if len({item['platform'] for item in record['images'].values()}) != 1:
        raise ValueError('后端和网站镜像平台不一致。')
    if set(record['archives']) != set(SERVICES):
        raise ValueError('镜像归档清单不完整。')
    record['resolvedReferences'] = {}
    for service, description in record['archives'].items():
        if description['file'] != service + '.tar':
            raise ValueError('镜像归档文件名无效。')
        archive = regular_file(directory / description['file'])
        if archive.stat().st_size != description['bytes'] or file_hash(archive) != description['sha256']:
            raise ValueError('镜像归档大小或 SHA-256 校验失败，请重新复制可信来源的镜像包。')
        record['resolvedReferences'].update(verify_archive(archive, {service: record['images'][service]}))
    return record


def load_bundle(directory):
    record = check_bundle(directory)
    platform = docker('info', '--format', '{{.OSType}}/{{.Architecture}}')
    platform = {'linux/x86_64': 'linux/amd64', 'linux/aarch64': 'linux/arm64'}.get(platform, platform)
    expected = record['images']['backend']['platform']
    if platform != expected:
        raise ValueError(f'目标 Docker 平台 {platform} 与镜像 {expected} 不同；请在目标平台重新构建，不自动启用模拟运行。')
    for service in SERVICES:
        subprocess.run(['docker', 'image', 'load', '--input', str(directory / (service + '.tar'))], check=True)
    runtime = {}
    for service, item in record['images'].items():
        candidates = record['resolvedReferences'][service]
        for reference in candidates:
            try:
                loaded = inspect_image(reference)
            except subprocess.CalledProcessError:
                continue
            if loaded['platform'] == item['platform'] and loaded['id'] in candidates:
                runtime[service] = loaded['id']
                break
        if service not in runtime:
            raise ValueError('加载后的镜像 ID 或平台与清单不符。')
    print('\n镜像已载入。先在匹配版本的源码目录初始化/核对配置，再在同一终端执行：')
    for service in SERVICES:
        print(f'export {service.upper()}_IMAGE={runtime[service]}')
    print('./dictionary start --no-build --pull never')
    print('已有 Traefik 部署改用：./dictionary --traefik start --no-build --pull never')
    print('为后续管理/重启保留这些镜像 ID：把 .env 中 BACKEND_IMAGE 与 WEBSITE_IMAGE 改为上面的值。')


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subparsers = parser.add_subparsers(dest='action', required=True)
    save = subparsers.add_parser('save', help='保存明确选择的本地镜像，不覆盖已有目录', allow_abbrev=False)
    save.add_argument('directory', type=Path)
    save.add_argument('--backend', required=True)
    save.add_argument('--website', required=True)
    for action in ('check', 'load'):
        command = subparsers.add_parser(action, allow_abbrev=False)
        command.add_argument('directory', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'save':
            save_bundle(args.directory, args.backend, args.website)
        elif args.action == 'load':
            load_bundle(args.directory)
        else:
            record = check_bundle(args.directory)
            print('镜像包校验通过：' + record['images']['backend']['platform'])
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, tarfile.TarError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'镜像复用失败：{error}\n')
    except KeyboardInterrupt:
        parser.exit(130, '已取消镜像操作。\n')


if __name__ == '__main__':
    main()
