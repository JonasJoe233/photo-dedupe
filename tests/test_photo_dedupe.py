"""photo-dedupe 的核心行为测试（纯标准库 + pytest）。

运行: python3 -m pytest -q
"""
from __future__ import annotations

import importlib.util
import json
import os
import struct
import threading
import urllib.request
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("photo_dedupe", ROOT / "scripts" / "photo_dedupe.py")
pd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pd)


def png_1x1(color: bytes = b"\xff\x00\x00") -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00" + color)) + chunk(b"IEND", b"")


@pytest.fixture()
def env(tmp_path: Path):
    root = tmp_path / "Downloads"
    root.mkdir()
    data = tmp_path / "data"
    trash = tmp_path / "Trash"
    trash.mkdir()
    return {"root": root, "data": data, "trash": trash}


def write(root: Path, rel: str, content: bytes, mtime: float | None = None) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


def build_fixture(env) -> Path:
    root = env["root"]
    write(root, "a.jpg", b"A" * 1000, 1_700_000_000)
    write(root, "sub/a.jpg", b"A" * 1000, 1_700_100_000)          # 同名副本，子目录胜出
    write(root, "175.jpg", b"B" * 500)
    write(root, "175_副本.jpg", b"B" * 500)                        # 副本标记
    write(root, "IMG_1.jpg", b"C" * 700)
    write(root, "IMG_1 2.jpg", b"C" * 700)                         # 空格+序号
    write(root, "pic (1).png", b"D" * 300)
    write(root, "sub/pic (1).png", b"E" * 300)                     # 同名不同内容 -> 不重复
    write(root, "promo.mp4", b"F" * 800)
    write(root, "promo_final.mp4", b"F" * 800)                     # 改名副本
    write(root, "_build/promo.mp4", b"F" * 800)                    # _build 版本应被淘汰
    write(root, "kb.png", png_1x1())
    write(root, "sub/kb.png", png_1x1())                           # 真图片，用于缩略图
    write(root, "AI能力探索/repo/a.jpg", b"A" * 1000)               # 被排除
    return root


def test_scan_groups_and_false_positive(env):
    build_fixture(env)
    res = pd.scan([env["root"]], pd.DEFAULT_EXCLUDE_NAMES, env["data"])
    stats = res["stats"]
    assert stats["media_files"] == 13
    assert stats["groups"] == 5
    assert stats["same_name_diff_content_groups"] == 1

    by_name = {g["files"][0]["name"]: g for g in res["groups"]}
    assert by_name["a.jpg"]["tier"] == "same_name"
    assert by_name["a.jpg"]["files"][0]["display"].endswith("sub/a.jpg")   # 子目录胜出
    assert by_name["175.jpg"]["tier"] == "copy_marker"
    assert by_name["promo.mp4"]["tier"] == "renamed"
    assert by_name["promo.mp4"]["auto_select"] is False

    all_paths = {f["path"] for g in res["groups"] for f in g["files"]}
    assert not any("pic (1).png" in p for p in all_paths)   # 同名但内容不同 -> 不进重复列表
    assert not any("AI能力探索" in p for p in all_paths)


def test_refuses_to_empty_group(env):
    build_fixture(env)
    res = pd.scan([env["root"]], pd.DEFAULT_EXCLUDE_NAMES, env["data"])
    g = next(g for g in res["groups"] if g["files"][0]["name"] == "a.jpg")
    with pytest.raises(pd.ApplyError):
        pd.apply_selection(res, [f["id"] for f in g["files"]], env["data"], env["trash"])


def test_apply_moves_to_trash_and_undo_restores(env):
    build_fixture(env)
    res = pd.scan([env["root"]], pd.DEFAULT_EXCLUDE_NAMES, env["data"])
    g = next(g for g in res["groups"] if g["files"][0]["name"] == "a.jpg")
    victim = [f for f in g["files"] if not f["suggested"]][0]

    out = pd.apply_selection(res, [victim["id"]], env["data"], env["trash"])
    assert out["moved"] == 1 and not out["skipped"]
    assert not Path(victim["path"]).exists()
    assert any(env["trash"].iterdir())

    manifests = sorted((env["data"] / "manifests").glob("*.json"))
    result = pd.undo_manifest(manifests[-1])
    assert result["restored"] == 1 and not result["conflicts"]
    assert Path(victim["path"]).exists()


def test_skips_file_changed_after_scan(env):
    build_fixture(env)
    res = pd.scan([env["root"]], pd.DEFAULT_EXCLUDE_NAMES, env["data"])
    g = next(g for g in res["groups"] if g["files"][0]["name"] == "175.jpg")
    victim = [f for f in g["files"] if not f["suggested"]][0]
    Path(victim["path"]).write_bytes(b"CHANGED" * 100)

    out = pd.apply_selection(res, [victim["id"]], env["data"], env["trash"])
    assert out["moved"] == 0
    assert out["skipped"] and "不一致" in out["skipped"][0]["reason"]
    assert Path(victim["path"]).exists()


def test_http_state_apply_undo(env):
    build_fixture(env)
    res = pd.scan([env["root"]], pd.DEFAULT_EXCLUDE_NAMES, env["data"])
    state = pd.State(env["data"], env["trash"])
    srv = pd.ThreadingHTTPServer(("127.0.0.1", 0), pd.make_handler(state))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        html = urllib.request.urlopen(base + "/").read().decode()
        assert "照片查重" in html

        st = json.loads(urllib.request.urlopen(base + "/api/state").read())
        assert len(st["groups"]) == len(res["groups"])
        assert st["trashed_paths"] == []

        fid_real = next(f["id"] for g in st["groups"] for f in g["files"] if f["name"] == "kb.png")
        with urllib.request.urlopen(f"{base}/api/thumb/{fid_real}") as r:
            assert r.status == 200 and len(r.read()) > 0

        g = next(g for g in st["groups"] if g["files"][0]["name"] == "175.jpg")
        victim_id = [f["id"] for f in g["files"] if not f["suggested"]][0]
        req = urllib.request.Request(
            base + "/api/apply", data=json.dumps({"file_ids": [victim_id]}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        out = json.loads(urllib.request.urlopen(req).read())
        assert out["moved"] == 1

        st2 = json.loads(urllib.request.urlopen(base + "/api/state").read())
        assert len(st2["trashed_paths"]) == 1

        req = urllib.request.Request(base + "/api/undo", data=b"{}",
                                     headers={"Content-Type": "application/json"}, method="POST")
        out2 = json.loads(urllib.request.urlopen(req).read())
        assert out2["restored"] == 1
    finally:
        srv.shutdown()
        srv.server_close()
