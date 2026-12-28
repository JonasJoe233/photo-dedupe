# 演示数据

`make_demo_data.py` 生成一套合成素材，用来试跑和截图，不涉及任何真实照片。

```bash
python3 demo/make_demo_data.py --out demo/sample
python3 scripts/photo_dedupe.py scan --root demo/sample/inbox --data-dir demo_out
python3 scripts/photo_dedupe.py serve --data-dir demo_out --open
```

覆盖的情形：

- 与归档目录重复（`archive/2024/07 - 海边/IMG_3301.jpg`）
- 同名副本放在不同子目录（`手机备份/`、`归档待整理/`）
- 副本标记（`海报-终稿 (1).png`、`IMG_4501 2.jpg`、`IMG_4502_副本.jpg`）
- 改名副本（`poster_final_v2.png`、`birthday_export_01.jpg`、`海边视频_导出版.MOV`）
- 同名但内容不同（`子目录/IMG_4501.jpg`，应被排除）
- 若干互不重复的干扰文件

生成后可省空间会很小，这是正常的：演示数据只有几百 KB，重点看分组和保留建议。
