---
name: photo-dedupe
description: 清理本机重复的图片和视频。用户提到照片/图片/视频重复、下载文件夹太乱、清理截图或内存不够时使用。扫描后在本机审查页逐组确认，只移入废纸篓，可撤销。
---

# photo-dedupe

本机重复媒体文件清理。核心判断：**文件名只用于生成候选，SHA-256 才是删除依据**。

## 什么时候用

- 用户说「照片重复太多」「下载文件夹里全是重复图」「清理截图/素材」，或问磁盘为什么满了
- 用户给出具体目录，让你先把重复找出来

## 不要做什么

- 不要跳过审查页直接删文件。执行清理必须由用户在本机页面上点确认
- 不要用「文件名相同」当结论。同名不同内容是常见情况（实测 211 组）
- 不要碰 `~/Pictures/Photos Library.photoslibrary`，那里由照片 App 自己管理

## 步骤

1. 确认扫描范围。默认 `~/Downloads`、`~/Documents/个人材料`、`~/Pictures`；用户指定目录时加 `--root`。
2. 扫描（只读）：

   ```bash
   python3 scripts/photo_dedupe.py scan [--root DIR ...]
   ```

3. 读 `~/.photo_dedupe/scan.json` 的 `stats` 和 `groups`，向用户汇报：组数、可清理文件数、可释放空间，以及三类分布（同名 / 副本标记 / 改名）。
4. 启动审查页，让用户自己勾选和确认：

   ```bash
   python3 scripts/photo_dedupe.py serve --open
   ```

5. 用户确认后页面会调用 `/api/apply`，工具内部会逐个重算 SHA-256 再移入废纸篓，并写 manifest。

## 数据与接口

- 扫描结果：`~/.photo_dedupe/scan.json`
- 操作记录：`~/.photo_dedupe/manifests/*.json`
- `GET /api/state` 返回 groups、stats、manifests、trashed_paths
- `POST /api/apply` body `{"file_ids":[...]}`：移入废纸篓，返回 moved / skipped
- `POST /api/undo` body `{"manifest_id":"..."}` 或空对象：撤销最近一批

## 汇报口径

- 先给数字：多少组、多少个文件、多少 MB
- 明确说「默认只勾选 Downloads 里的同名副本；个人证件和 Pictures 未勾选」
- 提醒可撤销，并说明文件进的是系统废纸篓
