"""Read-only runtime diagnostics for the CLI's already selected Compose project."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def json_rows(output):
    """Compose versions emit either a JSON array or one JSON object per line."""
    output = output.strip()
    if not output:
        return []
    if output.startswith('['):
        return json.loads(output)
    return [json.loads(line) for line in output.splitlines() if line.strip()]


def project_containers(project, root):
    # Only request labels needed for identity and one-off filtering, never env
    # variables, command arguments, healthcheck output, or application logs.
    template = ('{"id":{{json .ID}},"directory":'
                '{{json (.Label "com.docker.compose.project.working_dir")}},'
                '"oneoff":{{json (.Label "com.docker.compose.oneoff")}}}')
    output = subprocess.check_output([
        'docker', 'ps', '-a', '--no-trunc', '--filter',
        f'label=com.docker.compose.project={project}', '--format', template,
    ], text=True)
    containers = json_rows(output)
    for item in containers:
        directory = item.get('directory')
        if directory and Path(directory).resolve() != root.resolve():
            raise SystemExit(f'项目 {project} 已用于 {directory}。请在原安装目录查看状态和日志，避免查错实例。')
    return containers


def runtime_status(compose, config, containers, invocation):
    rows = json_rows(subprocess.check_output(
        compose + ['ps', '--all', '--no-trunc', '--format', 'json'], text=True))
    oneoffs = {item['id'] for item in containers if str(item.get('oneoff', '')).lower() == 'true'}
    by_service = {}
    for row in rows:
        identifier = row.get('ID', '')
        if not any(identifier and full.startswith(identifier) for full in oneoffs):
            by_service.setdefault(row.get('Service'), []).append(row)
    ready = True
    for service, definition in config['services'].items():
        instances = by_service.get(service, [])
        if not instances:
            print(f'{service}：未创建容器')
            ready = False
            continue
        healthcheck = definition.get('healthcheck') or {}
        needs_health = bool(healthcheck) and not healthcheck.get('disable') and healthcheck.get('test', [])[:1] != ['NONE']
        for row in instances:
            state, health = row.get('State', 'unknown'), row.get('Health', '')
            details = f'{state}；健康检查：{health or ("未报告" if needs_health else "未配置")}'
            if state == 'exited':
                details += f'；退出码：{row.get("ExitCode", "未知")}'
            print(f'{service}（{row.get("Name", "未知容器")}）：{details}')
            ready = ready and state == 'running' and (health == 'healthy' if needs_health else health not in ('unhealthy', 'starting'))
    if ready:
        print('容器已就绪。公网域名、证书及业务操作仍需从访问端验证。')
        return 0
    print('服务尚未全部就绪。查看本实例日志：' + invocation + ' logs')
    print('若尚未启动，请使用同一模式运行：' + invocation + ' start')
    return 1


def diagnose(action, rest, compose, config, root, invocation):
    parser = argparse.ArgumentParser(prog=invocation + ' ' + action, allow_abbrev=False)
    if action == 'logs':
        parser.add_argument('services', nargs='*', metavar='服务名', help='不填时显示本实例全部服务')
        parser.add_argument('--tail', type=int, default=80, metavar='行数', help='每个服务最近的日志行数（默认80）')
        parser.add_argument('-f', '--follow', action='store_true', help='持续查看新日志，Ctrl+C 退出')
    options = parser.parse_intermixed_args(rest)
    if action == 'logs' and any(service not in config['services'] for service in options.services):
        parser.error('服务名须为：' + '、'.join(config['services']))
    if action == 'logs' and options.tail < 0:
        parser.error('--tail 必须是大于或等于0的整数')
    containers = project_containers(config['name'], root)
    print(f'项目：{config["name"]}  安装目录：{root}',
          file=sys.stderr if action == 'logs' else sys.stdout, flush=True)
    if action == 'status':
        return runtime_status(compose, config, containers, invocation)
    command = compose + ['logs', '--no-color', '--tail', str(options.tail)]
    if options.follow:
        command.append('--follow')
    command += options.services or list(config['services'])
    try:
        return subprocess.run(command).returncode
    except KeyboardInterrupt:
        return 130
