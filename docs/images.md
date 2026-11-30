# 复用已构建镜像

同一台电脑日常启停已经可以运行 `./dictionary start --no-build --pull never`。另一台同架构电脑部署相同版本时，也可以复制已经验证过的后端和网站镜像，省去基础镜像下载、依赖安装以及 Web/H5 编译。下面的工具调用 Docker 原生 `image save` / `image load`，不构建、不拉取、不发布到注册表，不自动启动或停止服务。

## 1. 在已验证的部署上保存镜像

在原部署源码目录执行。先检查实际运行镜像，不把当前源码提交当作镜像来源的证明：

```sh
docker compose images backend website
backend_image=$(docker inspect --format '{{.Image}}' "$(docker compose ps -q backend)")
website_image=$(docker inspect --format '{{.Image}}' "$(docker compose ps -q website)")
python3 tools/image_bundle.py save /你的路径/dictionary-images \
  --backend "$backend_image" --website "$website_image"
```

`ps` 需要对应服务正在运行；这里读取容器实际使用的完整 image ID，因此不会误用后来覆盖的 `latest`。使用独立 Traefik 或其他 Compose 项目覆盖配置时，将上面的 `docker compose` 替换为该部署实际使用的 Compose 参数（见[备份指南](backup.md)中的 `DC`）；不要从其他项目取镜像。如果只保存本地构建、尚未启动的镜像，也可把 `--backend`、`--website` 明确指定为自己确认过的本地标签或 image ID。

输出目录必须不存在，其父目录必须已存在。目录里包含分别由 Docker 原生导出的 `backend.tar`、`website.tar`，以及记录 ID、平台、大小及 SHA-256 的 `images.json`，不包含数据库、录音、`.env` 或站点配置。保存和校验成功后才创建最终目录；普通错误或 Ctrl+C 会清理临时文件，可以用同一路径重试。断电或强制杀进程可能留下同级的 `.目录名.partial-*` 临时目录，确认进程已退出后可手动删除。工具不会覆盖旧包。

复制整个目录到新电脑，同时准备与镜像对应的源码版本。镜像包不判断源码与镜像的对应关系；请由构建者记录和提供匹配版本。迁移原词典的数据另外按[备份恢复指南](backup.md)处理。

## 2. 在目标电脑校验和加载

```sh
python3 tools/image_bundle.py check /你的路径/dictionary-images
python3 tools/image_bundle.py load /你的路径/dictionary-images
```

`check` 不需要 Docker，也不写文件。`load` 先检查两个归档的 SHA-256、镜像 ID 和平台，以及目标 Docker 的平台，两份都通过后再分别调用 Docker 导入；损坏包和不匹配的平台不会导入。当前支持 `linux/amd64` 和 `linux/arm64`，要求后端、网站和目标 Docker 平台相同。不会自动启用跨架构模拟，也不能用这个包跨架构迁移。

镜像按 ID 保存和加载，不带可覆盖本机 `latest` 的标签。工具校验 Docker 清单与 OCI 索引的对应关系；不同镜像存储可能使用 config、manifest 或 index 摘要作为 ID，加载后会检查接收端实际可用的对应 ID 再输出命令。仅接受能唯一对应单平台的镜像归档，不支持多平台索引或含构建证明等额外描述符的归档。本机已实测传统 overlay2 存储，其他存储的格式映射有回归测试，尚未做真实跨存储传递。SHA-256 用于发现传输损坏，不是发布者签名；只加载可信构建者提供的包。镜像本身包含构建时的代码与文件，自行修改镜像时不要把密钥或真实资料烘焙进去。

## 3. 使用输出的命令启动

在匹配版本的源码目录先执行 `./dictionary init`，按[安装指南](install.md)配置新实例。`load` 成功后会打印两条带完整 image ID 的 `export` 和启动命令；直接复制到同一终端执行，例如输出的最后一行是：

```sh
./dictionary start --no-build --pull never
```

已有 Traefik 的部署使用输出的 `./dictionary --traefik start --no-build --pull never`。镜像包仅包含 backend 和 website；若使用 `--traefik-standalone`，接收方还必须另行准备 `ops/compose/traefik-standalone.yaml` 指定的 Traefik 镜像，才可使用 `--pull never`。没有代理镜像时，先用本机端口模式，或接入已经部署好的代理。为以后换终端、管理账号、导入或重启仍使用同一镜像，将 `.env` 的 `BACKEND_IMAGE`、`WEBSITE_IMAGE` 分别改为工具输出的完整 ID。设置后仍需保留 `--no-build --pull never`；普通 `start` 的默认行为是源码构建。

更新时，由构建者构建并验证新版本后重新保存一个新目录。先按备份指南停写并保留匹配的旧镜像和数据快照，再加载并显式切换 ID。加载镜像不会替你升级运行中的容器；旧镜像也不能直接读取经过新版本迁移的数据库。

本仓库目前没有配置镜像发布工作流，也不在此提供公共镜像地址。你不需要注册表账号即可使用以上本地传递流程。Docker 原生命令说明：[保存镜像](https://docs.docker.com/reference/cli/docker/image/save/)、[加载镜像](https://docs.docker.com/reference/cli/docker/image/load/)。
