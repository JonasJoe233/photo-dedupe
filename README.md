# photo-dedupe · 本地重复照片清理

macOS 上清理重复图片和视频的小工具。**不联网、不上传、不直接删除**；所有被清掉的文件都进系统废纸篓，一键可撤销。

- 只用 Python 标准库，不用 pip 装任何东西
- 文件名用来找候选，SHA-256 用来确认，避免「同名不同图」被误删
- 在浏览器里逐组看缩略图，点一次就清完，随时后悔

## 为什么不是「只扫文件名」

在一台真实的 Mac 上跑了 2,577 个媒体文件，结果很反直觉：

| 现象 | 数量 |
|------|------|
| 文件名相同、内容不同（按名字清理会误删） | 211 组 |
| 文件名完全不同、内容相同（按名字清理会漏掉） | 83 组 |

所以这个工具的做法是：**文件名负责找线索，哈希负责下结论**。大小不同的文件不可能逐字节相同，所以只对「存在同大小伙伴」的文件算 SHA-256——2 GB 的下载目录 1.1 秒扫完，100 GB 的图库也不至于跑一整夜。

## 安装

需要 macOS 自带的 Python 3.9+（`python3 --version` 能显示版本即可）。不需要装依赖。

```bash
git clone https://github.com/JonasJoe233/photo-dedupe.git
cd photo-dedupe
```

## 用起来

```bash
python3 scripts/photo_dedupe.py scan     # 扫描，生成重复分组
python3 scripts/photo_dedupe.py serve --open   # 打开审查页
```

也可以在 Finder 里双击 `scripts/run.command`，扫描完自动打开页面。

默认扫描 `~/Downloads`、`~/Documents/个人材料`、`~/Pictures`，并跳过剪映 / CapCut 缓存、浏览器配置、`.git`、`node_modules` 这类目录。换目录用 `--root`：

```bash
python3 scripts/photo_dedupe.py scan --root ~/Pictures --root ~/Desktop
```

## 审查页怎么用

- 每组显示缩略图、文件大小、修改时间和所在目录
- 标「保留」的那个是按规则给出的建议（没有副本标记、不在 `_build` 之类的临时目录、不在 Downloads 根目录、修改时间更早）
- 单选换保留项；取消整组勾选就不处理这组
- 顶部可按「全部 / 同名副本 / 改名副本」筛选，也能搜索文件名和目录
- 点「移到废纸篓」，确认后逐个重新校验 SHA-256 再移动；移动完右上角出现「撤销上一批」

默认只勾选 Downloads 里同名或带 `(1)`、`副本` 标记的组。个人证件、Pictures 目录一律留给你自己判断。

## 安全边界

- 只监听 `127.0.0.1`，不对外暴露
- 文件只移动到 `~/.Trash`，不做永久删除
- 每组至少保留一个校验通过的原件；要清空一整组会被拒绝
- 扫描后被改过的文件会被跳过，不会误清
- 每次操作写一份 manifest 到 `~/.photo_dedupe/manifests/`，撤销就是按它移回去

## 数据结构

扫描结果在 `~/.photo_dedupe/scan.json`，缩略图缓存在 `~/.photo_dedupe/thumbs/`。删掉这个目录不影响照片。

## 已验证 / 未验证

- 已验证：合成数据上的分组、保留规则、拒绝清空、改动跳过、移废纸篓、撤销、HTTP 接口；真实 2,577 文件的扫描与页面渲染
- 未验证：Windows 与 Linux（缩略图依赖 macOS 的 `sips` / `qlmanage`，其他平台会退化成占位图标）；超过 10 万文件的图库性能

## 演示视频

`assets/video-9x16.mp4`（竖版，1080×1920）和 `assets/video-16x9.mp4`（横版，1920×1080），约 65 秒，带中文口播和配乐。叙事顺序：痛点场景（同一张照片存了好几个地方、名字各不相同）→ 为什么不敢删 → 云端识图的隐私顾虑 → 本地方案：文件名找线索、哈希下结论 → 真实数据 → 结果 → 逐组确认可撤销 → 开源地址。

- 画面由 `video/scene.html` 渲染成 8 张截图（`video/frames/`，不入库）
- 口播用 CapCut MCP（剪映官方海外版）的同一个音色「亲切女声」生成 8 句，文字在 `video/voice/lines.txt`，用 `video/make_voice.mjs` 生成（需要已登录 CapCut MCP 的本地客户端；音频文件不入库）
- 配乐由 `video/make_music.py` 纯代码合成，没有使用任何版权素材
- 合成脚本：`video/build_voiced.py`

```bash
node video/make_voice.mjs            # 生成 video/voice/s1..8.wav（需 CapCut MCP）
python3 video/build_voiced.py        # 需要先有 video/frames/{v,h}/s1..8.png
```

## 作为 Agent 技能使用

仓库根目录的 `SKILL.md` 描述了让 Agent 代跑扫描、解读结果、执行清理的约定，可直接放进支持技能包的客户端（Claude Code、Ducc 等）。没有技能机制的客户端，按 README 的三条命令用即可。

## License

MIT
