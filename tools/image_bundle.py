#!/usr/bin/env python3
"""Transfer two explicitly selected local images with Docker save/load; never build or publish."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile

SERVICES = ('backend', 'website')
IMAGE_ID = re.compile(r'sha256:[0-9a-f]{64}')
PLATFORMS = {'linux/amd64', 'linux/arm64'}


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True).strip()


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
    # Read metadata only. Never extract Docker layers into the installation.
    with tarfile.open(path, 'r:') as archive:
        def read(name):
            member = archive.getmember(name)
            if not member.isfile() or member.size > 4 * 1024 * 1024:
                raise ValueError('镜像归档元数据无效。')
            return archive.extractfile(member).read()
        manifest = json.loads(read('manifest.json'))
        if not isinstance(manifest, list) or not 1 <= len(manifest) <= 2:
            raise ValueError('归档必须只包含选定的后端和网站镜像。')
        expected = {image['id']: image['platform'] for image in images.values()}
        actual = {}
        for item in manifest:
            if item.get('RepoTags'):
                raise ValueError('归档包含可覆盖本机标签的镜像；请使用本工具按 image ID 重新导出。')
            config = read(item['Config'])
            image_id = 'sha256:' + hashlib.sha256(config).hexdigest()
            details = json.loads(config)
            actual[image_id] = details['os'] + '/' + details['architecture']
        if actual != expected:
            raise ValueError('归档内镜像 ID 或平台与清单不符。')
        # Docker's modern save format also has an OCI index. Ref-name tags in
        # that index must not bypass the no-retag check above.
        if 'index.json' in archive.getnames():
            index = json.loads(read('index.json'))
            for item in index.get('manifests', []):
                if item.get('annotations', {}).get('org.opencontainers.image.ref.name'):
                    raise ValueError('归档 OCI 索引包含镜像标签，请按 image ID 重新导出。')


def save_bundle(directory, backend, website):
    images = {service: inspect_image(reference) for service, reference in zip(SERVICES, (backend, website))}
    if len({item['platform'] for item in images.values()}) != 1:
        raise ValueError('后端和网站镜像必须属于同一平台。')
    directory.mkdir(parents=False, exist_ok=False)
    archive = directory / 'images.tar'
    ids = sorted({item['id'] for item in images.values()})
    subprocess.run(['docker', 'image', 'save', '--output', str(archive), *ids], check=True)
    verify_archive(archive, images)
    record = {
        'schemaVersion': 1,
        'createdAt': datetime.now(timezone.utc).isoformat(),
        'images': images,
        'archive': {'file': 'images.tar', 'sha256': file_hash(archive), 'bytes': archive.stat().st_size},
    }
    (directory / 'images.json').write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n')
    print(f'已保存镜像包：{directory}\n平台：{images["backend"]["platform"]}\n仅含选定镜像；源码、配置和数据备份须另外准备。')


def check_bundle(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError('镜像包路径必须是普通目录。')
    record = json.loads(regular_file(directory / 'images.json').read_text())
    if record.get('schemaVersion') != 1 or set(record.get('images', {})) != set(SERVICES):
        raise ValueError('镜像包清单格式不受支持。')
    for item in record['images'].values():
        if not IMAGE_ID.fullmatch(item.get('id', '')) or item.get('platform') not in PLATFORMS:
            raise ValueError('镜像 ID 或平台无效。')
    if len({item['platform'] for item in record['images'].values()}) != 1:
        raise ValueError('后端和网站镜像平台不一致。')
    description = record['archive']
    if description['file'] != 'images.tar':
        raise ValueError('镜像归档文件名无效。')
    archive = regular_file(directory / 'images.tar')
    if archive.stat().st_size != description['bytes'] or file_hash(archive) != description['sha256']:
        raise ValueError('镜像归档大小或 SHA-256 校验失败，请重新复制可信来源的镜像包。')
    verify_archive(archive, record['images'])
    return record


def load_bundle(directory):
    record = check_bundle(directory)
    platform = docker('info', '--format', '{{.OSType}}/{{.Architecture}}')
    platform = {'linux/x86_64': 'linux/amd64', 'linux/aarch64': 'linux/arm64'}.get(platform, platform)
    expected = record['images']['backend']['platform']
    if platform != expected:
        raise ValueError(f'目标 Docker 平台 {platform} 与镜像 {expected} 不同；请在目标平台重新构建，不自动启用模拟运行。')
    subprocess.run(['docker', 'image', 'load', '--input', str(directory / 'images.tar')], check=True)
    for item in record['images'].values():
        if inspect_image(item['id']) != item:
            raise ValueError('加载后的镜像 ID 或平台与清单不符。')
    print('\n镜像已载入。先在匹配版本的源码目录初始化/核对配置，再在同一终端执行：')
    for service in SERVICES:
        print(f'export {service.upper()}_IMAGE={record["images"][service]["id"]}')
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


if __name__ == '__main__':
    main()
