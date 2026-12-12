# 常见错误与排查

先确认终端位于项目根目录。以下原始英文提示保留原样，便于对照；不要把完整日志中的邮箱、重置链接、私有路径或密钥公开发出。

## 安装与启动

| 现象/提示 | 含义与处理 |
| --- | --- |
| `./dictionary: No such file or directory` | 当前目录不对，进入包含 `dictionary` 和 `compose.yaml` 的目录 |
| `Permission denied`（执行入口时） | 可先用 `python3 dictionary init` / `python3 dictionary start`；不要为此修改系统安全策略 |
| `Cannot connect to the Docker daemon` | Docker服务未启动或当前用户无已有访问权限；先用 `docker version` 检查，不自动提升账号权限 |
| 提示先执行 `./dictionary init` | 尚无 `.env`；初始化后编辑配置，再 `./dictionary check` |
| `port is already allocated` | 端口占用；同步修改 `.env` 的 `HTTP_PORT` 和站点JSON的两个网页URL |
| `all predefined address pools have been fully subnetted` | 本机自动网络池耗尽；按[安装指南](install.md#遇到问题)核验空闲子网后使用现有network组合，不删除其他项目网络 |
| 不识别 `!override` | Traefik组合需要 Compose 2.24.4或更新版本；不要删除该标记，否则可能保留本机端口 |
| `network ... declared as external, but could not be found` | 已有Traefik网络名称不对或尚不存在；找管理员核对，不自动创建同名替代网络 |
| `DOMAIN必须是小写ASCII域名` / HTTPS地址不一致 | `DOMAIN`不填scheme或端口；JSON的 `webUrl`、`mobileUrl` 与同一域名对应，API为同域 `/api` |

下载依赖较慢时先看构建日志，不同时重复启动多套构建。失败后修复具体问题；已有两张完整本地镜像时，可用 `./dictionary start --no-build --pull never`，这不会替你补上缺失镜像。

网站未就绪时，先用与启动时相同的模式查看状态和日志：

```sh
# 普通本机实例
./dictionary status
./dictionary logs

# 复用已有 Traefik
./dictionary --traefik status
./dictionary --traefik logs

# 独立 Traefik（仅适用于按该模式启动的实例）
./dictionary --traefik-standalone status
./dictionary --traefik-standalone logs
```

`status` 显示当前安装的项目名、每个服务的容器状态和健康检查结果，不自动输出应用日志。`check` 只校验配置，成功不代表服务正在运行。容器均为运行状态且已有健康检查通过时，`status` 返回 0；未创建、已停止、仍在启动或不健康时返回非零，并显示同模式的下一步命令。独立代理没有配置健康检查，状态中会明确列出；“容器已就绪”不等于公网域名、证书或全部业务已通过验证。

`logs` 默认显示本实例各服务最近 80 行日志；只在主动运行此命令时输出。可以指定服务、行数，或持续查看新日志：

```sh
./dictionary logs backend --tail 120
./dictionary --traefik logs website --follow
./dictionary --traefik-standalone logs proxy --tail 80
```

持续查看时按 Ctrl+C 退出，不会停止服务。日志可能包含邮箱、重置链接或私有内容，分享前先检查并去除这些信息。不要用 `logs` 的输出作为可公开的诊断报告。

| 状态 | 下一步 |
| --- | --- |
| `未创建容器` | 核对显示的项目名及模式；若尚未启动，使用相同模式执行 `start` |
| `exited` | 查看退出码和对应服务日志；主动 `stop` 后出现此状态属于预期 |
| `starting` | 初始化或迁移可能仍在进行，稍后再次运行 `status`；持续不变时查看日志 |
| `unhealthy` | 查看该服务日志，按具体错误处理；健康检查失败不一定会触发容器重启 |
| 提示项目已用于其他安装目录 | 到提示的原目录操作，避免读取另一套词典的状态或日志；已有数据实例不要随意改项目名 |

这两个诊断命令只读取现有容器，不启动、重建或删除服务；即使站点 JSON 损坏，也能查看容器状态及错误日志。仍须有可解析的 `.env` 和 Compose 配置。若启动时导出了 `DICTIONARY_SUBNET`，诊断时保留该变量。使用 CLI 三种模式之外的自定义 `-p` / `-f` 组合时，继续沿用自己的完整 Compose 命令；[备份指南](backup.md)提供各模式的组合说明。

## 资料包

| 提示中的关键词 | 含义与处理 |
| --- | --- |
| `expected five-column header` | 词表必须是五列TSV，首行为“编号、普通话、方言、发音、注释”，用真正TAB分隔 |
| `decode/parse failed` | 按[资料包格式](packages/README.md)保存UTF-8或带BOM的UTF-16，不猜编码、不静默改音标 |
| `missing audio` / `Extra audio` / `Duplicate` | 编号与音频缺失、多余或冲突；根据预览的行号和文件名修正 |
| `Unsupported/extra file` / `FLV` | 不支持该文件或多了一层ZIP根目录；只支持声明的格式，不自动转码 |
| `exceeds limits` | 超过5000个条目、32MiB单文件或128MiB总量；不能宣称大包已适配 |
| `Unsafe package path` / `Symlink forbidden` | 路径不安全或存在链接；保留原件，整理有权使用的普通文件，不绕过校验 |
| `Importer ... does not exist` | 需要已存在的登录用户名；先按指南建立自己的账号，不填数据库ID |
| `different digest` | 同包ID的内容发生变化；核对来源，为新的资料版本使用新ID，不覆盖旧包 |
| `different publication state` | 同包已按另一公开状态导入；当前不提供就地切换，不改ID制造一份意外公开副本 |
| `Import busy` | 同包正在被另一进程导入，等待结束再重试；不要删除正在使用的锁文件 |
| `Residual import ...` | 上次中断的残留与本次包不完全一致；停写、备份并核对，不直接删除有价值资料 |

`preview` 无写入；`--publish` 的预览也不会发布。默认导入是私有，成功后匿名详情403/录音404可能是正确行为。公开包也须保持包回执、词条和语音都公开，不能把隐藏按钮当成媒体权限。

## 备份与恢复

`./dictionary verify-backup` 只接收本机的私有快照文件。出现“不支持命令”时，先在新包目录执行 `cat VERSION`，应为 `0.2.0-candidate.2` 或支持该命令的后续版本。无需初始化或启动服务。

- **SHA256 不符**：先核对是否拿错站点、日期或回执；检查复制是否中断。不要为了显示通过而改填刚从这个文件算出的摘要。
- **压缩包、路径或清单异常**：确认不是源码交付包、资料 ZIP 或镜像包。从原件重新复制；原件也损坏时，保留原件并核对另一份备份。
- **数据库或外键异常**：即使压缩包摘要相符也不能直接启用。保留当前实例，先排查原数据库，再生成新快照。
- **无法读取或创建临时数据库**：使用可读的普通文件而非符号链接，检查本机临时目录的权限和可用空间。不要为排错公开快照。

`FileExistsError` 或目标已存在时换一个新的快照文件名/恢复目录，不覆盖旧备份。校验和、SQLite完整性或外键检查失败时保留原件，停止恢复；不要重写清单让错误“通过”。

恢复后站点可用但录音仍指向旧域名时，检查数据库中保留的绝对媒体URL。修改站点JSON不会重写已有URL；保留旧地址兼容或另外制定可回滚的URL迁移，不对原库批量替换。完整步骤见[备份恢复指南](backup.md)。
