# 让电脑和手机网页按需显示生僻字

如果词条中的字在部分设备上显示为空框，可以先查清原文保存了什么，再决定要不要补字体。已有设备能正常显示时，跳过本页即可。默认使用系统字体。

## 1. 先区分原文缺字和设备缺字

在项目根目录，用 Python 3 扫描准备公开的 [五列词表](packages/README.md) 或纯文本。只读取命令中列出的文件，不连接数据库，不上传词表。可指定多个文件，支持 UTF-8 和带 BOM 的 UTF-16。

```sh
python3 tools/fonts/scan_rare_han.py /path/to/words.tsv
```

例如，原文为 `𠀀□〇𠀀` 时，结果是 `{"codepoints": ["U+20000"], "placeholder_count": 1}`。

- `𠀀` 对应 U+20000。工具按 Unicode 码位去重列出扩展 B–I 区块内的字符，包含区块中的保留位置。它不判断哪台设备已有字形。
- `□` 是原文中的 U+25A1，单独计数。补字体不能推断框内应填什么字。`〇` 是 U+3007，保留原样，不算缺字框。
- TSV 略过编号，扫描普通话、方言、发音、注释。结果不列词句。请把原始资料、码位清单和字体留在本地，不要提交到仓库。

## 2. 准备一份可公开的字体

已有合适的 WOFF2 子集可直接到第 3 步。浏览器能下载整份子集。请先确认授权覆盖修改、网页使用与公开分发，按实际许可处理署名、保留名称和许可文本。不要将未公开的字符清单用于公开子集。

可选的制作步骤仅在装有 FontTools 和 Brotli 的本地环境运行。网站服务器无需安装它们。将下方路径换成实际文件，输出写入新建的临时目录，不会替换在线字体。

```sh
work=$(mktemp -d) &&
python3 tools/fonts/scan_rare_han.py --unicodes /path/to/words.tsv > "$work/han.txt" &&
test -s "$work/han.txt" &&
python3 -m fontTools.subset /path/to/authorized.ttf \
  --unicodes-file="$work/han.txt" --no-ignore-missing-unicodes \
  --flavor=woff2 --name-IDs='*' --name-languages='*' \
  --output-file="$work/rare-han.woff2" &&
printf '%s\n' "$work/rare-han.woff2"
```

空清单会在 `test -s` 处停止，不需要制作字体。如果制作工具报告缺少码位，先核实源字体覆盖范围。请人工核对实际字形，异体字选择符、组合序列和地区字形差异不在自动检查范围内。

## 3. 挂载或撤回

使用含本功能的独立部署版。在仓库根目录创建 `runtime/fonts/`，只将审核好的文件放在 `runtime/fonts/rare-han.woff2`。该目录已从版本控制、镜像构建上下文和源码交付包排除。原始字体和授权记录请另行保管，恢复实例时单独补回。

```sh
mkdir -p runtime/fonts
cp /path/to/rare-han.woff2 runtime/fonts/rare-han.woff2
```

首次启动按原有安装流程操作。从旧版本升级时，需先按原部署方式更新网站镜像并重新创建网站容器，让新挂载生效。以后更换字体只需重启同一实例的 `website` 服务。默认本地 Compose 实例可以在根目录运行以下命令，使用自定义项目名或代理配置的实例请沿用原来的 Compose 参数。

```sh
docker compose --env-file .env -f compose.yaml restart website
```

网页启动时检查普通文件的 WOFF2 文件头和长度。只将这一个文件复制到网站临时目录。没有文件、符号链接或文件头检查失败时保持系统字体。文件头检查不保证浏览器能解码，也不证明每个字都有字形。

在新浏览器窗口打开首页，先查普通词，再查含目标字的词。电脑网页和 `/mobile/` 共用同源的 `/rare-han.woff2`，浏览器遇到匹配扩展区的文字才按需取用。首次加载后，查看浏览器开发者工具中的实际渲染字体，并核对□与原文一致。未覆盖的字仍可能显示为空框。此功能不适用于原生小程序。

撤回时将文件移出该目录，重启同一网站服务并刷新页面。词条、录音和数据库均不会改变。
