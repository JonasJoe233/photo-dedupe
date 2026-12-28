#!/usr/bin/env python3
"""photo_dedupe —— 本机照片/视频重复文件清理小工具（仅 Python 标准库）。

用法:
    python3 photo_dedupe.py scan  [--root DIR ...] [--exclude NAME ...] [--data-dir DIR]
    python3 photo_dedupe.py serve [--data-dir DIR] [--port 8765] [--open]

设计原则:
    1. 文件名为先: 同名 / 带副本标记( (1)、copy、副本 ) 是主要线索，用于分组解释和默认勾选。
    2. 内容为准: 任何删除前都必须通过 大小 + SHA-256 确认与保留文件逐字节一致。
    3. 永不直接删除: 只移动到系统废纸篓，并写 manifest，可一键撤销。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOME = Path.home()
TOOL_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = HOME / ".photo_dedupe"
DEFAULT_TRASH = Path(os.environ.get("PHOTO_DEDUPE_TRASH", str(HOME / ".Trash")))


def _review_html() -> Path:
    """审查页可能和脚本同目录（工作副本），也可能在仓库的 assets/ 下。"""
    for cand in (TOOL_DIR / "review.html", TOOL_DIR.parent / "assets" / "review.html"):
        if cand.exists():
            return cand
    raise FileNotFoundError("找不到 review.html（应在脚本同目录或 ../assets/）")


IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".tif", ".tiff", ".bmp", ".dng", ".raw"}
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".mts", ".3gp", ".webm"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT

# 默认跳过这些目录名（缓存、应用库、实验仓库）
DEFAULT_EXCLUDE_NAMES = {
    "MyChromeDevUserData", "ChromeDevSession", "cross-origin-chrome",
    "JianyingPro", "CapCut", "node_modules", ".git", "AI能力探索",
    "Library", "Photos Library.photoslibrary", "Photo Booth图库", "pap.er",
}
SKIP_SUFFIXES = (".photoslibrary", ".app", ".bundle", ".framework")

# 这些根目录下的重复不自动勾选：个人证件、照片库、文档库都要人工判断
AUTO_SELECT_SKIP_ROOTS = {"Pictures", "个人材料", "Documents", "Library", "Desktop"}

# 副本标记: 若去掉后与另一文件同名，则归为「同名副本」且优先保留未被标记的那个
COPY_MARKER_RE = re.compile(
    r"(?:\s*[\(（]\d+[\)）]|\s*[-_ ]?副本(?:\s*\d+)?|\s+copy(?:\s*\d+)?|\s+拷贝(?:\s*\d+)?|\s+\d+)\s*$",
    re.IGNORECASE,
)


def norm_stem(stem: str) -> str:
    s = COPY_MARKER_RE.sub("", stem).strip()
    return (s or stem).lower()


def has_copy_marker(name: str) -> bool:
    stem = Path(name).stem
    return norm_stem(stem) != stem.lower() and bool(COPY_MARKER_RE.search(stem))


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _skip_dir(name: str, excludes: set[str]) -> bool:
    if name.startswith("."):
        return True
    if name in excludes:
        return True
    return name.endswith(SKIP_SUFFIXES)


def iter_media(roots: list[Path], excludes: set[str]) -> list[Path]:
    out: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for dp, dn, fn in os.walk(root):
            dn[:] = sorted(d for d in dn if not _skip_dir(d, excludes))
            for f in fn:
                if f.startswith(".") or f.startswith("~$"):
                    continue
                p = Path(dp) / f
                if p.suffix.lower() in MEDIA_EXT:
                    out.append(p)
    return out


def _is_under_any(path: Path, roots: list[Path]) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    for r in roots:
        try:
            rp.relative_to(r.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


# ---------------------------------------------------------------- scan


def _keeper_rank(f: dict) -> tuple:
    """tuple 越小越适合保留。"""
    path_l = f["path"].lower()
    in_build = 1 if any(seg in path_l for seg in ("/_build/", "/old_shots/", "/temp/", "/tmp/")) else 0
    return (
        1 if has_copy_marker(f["name"]) else 0,
        in_build,
        1 if f.get("dump_root") else 0,   # 在 Downloads 根目录的是散落下载，不如子目录/档案目录里的那份
        f["mtime_ns"],                    # 越早越可能是原件
        f["path"].count("/"),             # 层级越浅越好
        len(f["path"]),
        f["path"],
    )


def _keeper_reason(chosen: dict, others: list[dict]) -> str:
    if not others:
        return ""
    ref = others[0]
    if has_copy_marker(chosen["name"]) != has_copy_marker(ref["name"]):
        return "文件名没有副本标记"
    cp_l, rf_l = chosen["path"].lower(), ref["path"].lower()
    pen = lambda p: any(seg in p for seg in ("/_build/", "/old_shots/", "/temp/", "/tmp/"))
    if pen(cp_l) != pen(rf_l):
        return "不在 _build / old_shots 里"
    if chosen.get("dump_root") != ref.get("dump_root"):
        return "不在扫描根目录（是整理过的位置）"
    if chosen["mtime_ns"] != ref["mtime_ns"]:
        return "修改时间更早"
    if chosen["path"].count("/") != ref["path"].count("/"):
        return "目录层级更浅"
    return "路径更短"


def scan(roots: list[Path], excludes: set[str], data_dir: Path) -> dict:
    started = time.time()
    resolved_roots = [r.expanduser().resolve() for r in roots]
    paths = iter_media(resolved_roots, excludes)
    entries: list[dict] = []
    for p in paths:
        try:
            st = p.stat()
        except OSError:
            continue
        rp = p.resolve()
        # 归属于哪个扫描根；是否直接躺在根目录（散落下载）
        root_name = ""
        rel_root = ""
        dump_root = False
        for r in resolved_roots:
            try:
                rel_cand = rp.relative_to(r)
                root_name = r.name
                rel_root = rel_cand.as_posix()
                dump_root = rp.parent == r
                break
            except ValueError:
                continue
        entries.append({
            "path": str(p),
            "abs": str(rp),
            "name": p.name,
            "stem": p.stem,
            "ext": p.suffix.lower(),
            "size": st.st_size,
            "mtime_ns": st.st_mtime_ns,
            "is_video": p.suffix.lower() in VIDEO_EXT,
            "root_name": root_name,
            "rel_root": rel_root,
            "dump_root": dump_root,
        })

    # 仅对「存在同大小伙伴」的文件算 SHA-256（明显不同大小的不可能逐字节重复）
    by_size: dict[int, list[dict]] = {}
    for e in entries:
        by_size.setdefault(e["size"], []).append(e)

    by_hash: dict[str, list[dict]] = {}
    hashed_files = 0
    hashed_bytes = 0
    for size, bucket in by_size.items():
        if len(bucket) < 2:
            continue
        for e in bucket:
            try:
                e["sha256"] = sha256_file(Path(e["abs"]))
            except OSError:
                continue
            hashed_files += 1
            hashed_bytes += size
            by_hash.setdefault(e["sha256"], []).append(e)

    dup_groups = [g for g in by_hash.values() if len(g) >= 2]

    # 同名不同内容（误报区，仅统计，不进列表）: 同名但大小不同，或大小相同但哈希不同
    by_name: dict[str, list[dict]] = {}
    for e in entries:
        by_name.setdefault(e["name"].lower(), []).append(e)
    same_name_diff_content = 0
    for name, g in by_name.items():
        if len(g) >= 2 and len({(e["size"], e.get("sha256")) for e in g}) > 1:
            same_name_diff_content += 1

    home_str = str(HOME) + "/"
    groups: list[dict] = []
    fid = 0
    for g in dup_groups:
        g = sorted(g, key=_keeper_rank)
        keeper = g[0]
        reasons = [_keeper_reason(keeper, [x]) for x in g[1:]]
        same_family = all(norm_stem(x["stem"]) == norm_stem(keeper["stem"]) for x in g)
        names_identical = all(x["name"].lower() == keeper["name"].lower() for x in g)
        # 默认勾选只在「散落区」生效（某个扫描根内、且不是个人材料/照片库/文档库）；
        # 跨根目录的重复、个人材料一律人工确认
        roots_in_group = {x.get("root_name") for x in g}
        same_root = len(roots_in_group) == 1
        root_name = next(iter(roots_in_group), "") or ""
        auto_root_ok = same_root and root_name not in AUTO_SELECT_SKIP_ROOTS
        files = []
        for i, x in enumerate(g):
            # 展示用路径：以扫描根名开头，避免把本机绝对路径带进页面和截图
            if x.get("root_name"):
                rel = f'{x["root_name"]}/{x["rel_root"]}' if x.get("rel_root") else x["root_name"]
            else:
                rel = x["abs"][len(home_str):] if x["abs"].startswith(home_str) else x["abs"]
            files.append({
                "id": fid,
                "path": x["abs"],
                "display": rel,
                "name": x["name"],
                "dir": str(Path(rel).parent),
                "size": x["size"],
                "mtime_ns": x["mtime_ns"],
                "sha256": x["sha256"],
                "suggested": i == 0,
                "is_video": x["is_video"],
            })
            fid += 1
        groups.append({
            "id": len(groups),
            "tier": "same_name" if names_identical else ("copy_marker" if same_family else "renamed"),
            "auto_select": bool(same_family and auto_root_ok),
            "count": len(files),
            "redundant": len(files) - 1,
            "redundant_bytes": sum(f["size"] for f in files[1:]),
            "keeper_id": files[0]["id"],
            "reason": reasons[0] if reasons else "",
            "files": files,
        })

    # 同系列（同名副本）优先排前，其次按可省空间
    order = {"same_name": 0, "copy_marker": 1, "renamed": 2}
    groups.sort(key=lambda g: (order[g["tier"]], -g["redundant_bytes"], g["files"][0]["name"].lower()))

    result = {
        "version": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "roots": [str(r) for r in roots],
        "excludes": sorted(excludes),
        "stats": {
            "media_files": len(entries),
            "media_bytes": sum(e["size"] for e in entries),
            "hashed_files": hashed_files,
            "hashed_bytes": hashed_bytes,
            "groups": len(groups),
            "redundant_files": sum(g["redundant"] for g in groups),
            "redundant_bytes": sum(g["redundant_bytes"] for g in groups),
            "same_name_groups": sum(1 for g in groups if g["tier"] != "renamed"),
            "renamed_groups": sum(1 for g in groups if g["tier"] == "renamed"),
            "auto_select_groups": sum(1 for g in groups if g["auto_select"]),
            "same_name_diff_content_groups": same_name_diff_content,
            "elapsed_sec": round(time.time() - started, 1),
        },
        "groups": groups,
    }
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp = data_dir / "scan.json.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, data_dir / "scan.json")
    return result


# ---------------------------------------------------------------- apply / undo (moved to trash, with manifest)


class ApplyError(RuntimeError):
    pass


def _trash_dest(trash_dir: Path, name: str) -> Path:
    dest = trash_dir / name
    if not dest.exists():
        return dest
    stem, ext = Path(name).stem, Path(name).suffix
    for i in range(2, 1000):
        cand = trash_dir / f"{stem} {i}{ext}"
        if not cand.exists():
            return cand
    raise ApplyError(f"废纸篓里同名文件过多: {name}")


def apply_selection(scan_data: dict, file_ids: list[int], data_dir: Path, trash_dir: Path) -> dict:
    """把选中文件移到废纸篓。每个文件移动前重新校验大小+SHA-256，并保证每组至少留一个可验证的副本。"""
    files_by_id: dict[int, dict] = {}
    group_of: dict[int, dict] = {}
    for g in scan_data["groups"]:
        for f in g["files"]:
            files_by_id[f["id"]] = f
            group_of[f["id"]] = g

    selected = set(file_ids)
    if not selected:
        raise ApplyError("没有选中任何文件")
    unknown = selected - set(files_by_id)
    if unknown:
        raise ApplyError(f"包含未知文件 id: {sorted(unknown)}")

    # 1) 安全检查: 每个被涉及的组，至少要留一个未选中且内容一致的副本
    for g in scan_data["groups"]:
        gids = {f["id"] for f in g["files"]}
        hit = gids & selected
        if not hit:
            continue
        remaining = [f for f in g["files"] if f["id"] not in selected]
        if not remaining:
            raise ApplyError(f"拒绝: 组「{g['files'][0]['name']}」会被全部清空，至少要保留一个副本")
        ok_remaining = False
        for rf in remaining:
            rp = Path(rf["path"])
            try:
                if rp.exists() and rp.stat().st_size == rf["size"] and sha256_file(rp) == rf["sha256"]:
                    ok_remaining = True
                    break
            except OSError:
                continue
        if not ok_remaining:
            raise ApplyError(f"拒绝: 组「{g['files'][0]['name']}」保留的副本在磁盘上校验不通过，未执行任何移动")

    # 2) 创建 manifest（增量写入，任一文件失败也能撤销已移走的）
    data_dir.mkdir(parents=True, exist_ok=True)
    trash_dir.mkdir(parents=True, exist_ok=True)
    manifest_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + os.urandom(2).hex()
    manifest_path = data_dir / "manifests" / f"{manifest_id}.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": manifest_id,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "trash_dir": str(trash_dir),
        "status": "in_progress",
        "entries": [],
        "skipped": [],
    }

    def _save():
        tmp = manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, manifest_path)

    _save()

    for fid in sorted(selected):
        f = files_by_id[fid]
        src = Path(f["path"])
        try:
            if not src.exists():
                manifest["skipped"].append({"path": f["path"], "reason": "文件已不存在"})
                continue
            st = src.stat()
            if st.st_size != f["size"]:
                manifest["skipped"].append({"path": f["path"], "reason": "文件大小与扫描时不一致，已跳过"})
                continue
            if sha256_file(src) != f["sha256"]:
                manifest["skipped"].append({"path": f["path"], "reason": "文件内容与扫描时不一致，已跳过"})
                continue
            dest = _trash_dest(trash_dir, f["name"])
            shutil.move(str(src), str(dest))
            manifest["entries"].append({
                "orig": f["path"],
                "trash": str(dest),
                "sha256": f["sha256"],
                "size": f["size"],
                "mtime_ns": f["mtime_ns"],
                "name": f["name"],
            })
            _save()
        except (OSError, ApplyError) as exc:
            manifest["skipped"].append({"path": f["path"], "reason": f"移动失败: {exc}"})
            _save()

    manifest["status"] = "applied"
    manifest["finished_at"] = datetime.now().isoformat(timespec="seconds")
    _save()

    return {
        "manifest_id": manifest_id,
        "moved": len(manifest["entries"]),
        "moved_bytes": sum(e["size"] for e in manifest["entries"]),
        "skipped": manifest["skipped"],
        "entries": manifest["entries"],
    }


def undo_manifest(manifest_path: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status") == "undone":
        raise ApplyError("这一批已经撤销过了")
    restored = 0
    conflicts = []
    for e in reversed(manifest.get("entries", [])):
        trash_p = Path(e["trash"])
        orig_p = Path(e["orig"])
        if not trash_p.exists():
            conflicts.append({"orig": e["orig"], "reason": "废纸篓里找不到该文件"})
            continue
        if orig_p.exists():
            conflicts.append({"orig": e["orig"], "reason": "原位置已有同名文件，未覆盖"})
            continue
        orig_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(trash_p), str(orig_p))
        restored += 1
    manifest["status"] = "undone" if not conflicts else "partially_undone"
    manifest["undone_at"] = datetime.now().isoformat(timespec="seconds")
    tmp = manifest_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, manifest_path)
    return {"manifest_id": manifest["id"], "restored": restored, "conflicts": conflicts, "status": manifest["status"]}


def list_manifests(data_dir: Path) -> list[dict]:
    mdir = data_dir / "manifests"
    if not mdir.exists():
        return []
    out = []
    for p in sorted(mdir.glob("*.json"), reverse=True):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({
                "id": d.get("id"), "created_at": d.get("created_at"),
                "status": d.get("status"), "moved": len(d.get("entries", [])),
                "moved_bytes": sum(e.get("size", 0) for e in d.get("entries", [])),
            })
        except Exception:
            continue
    return out


def list_trashed_paths(data_dir: Path) -> list[str]:
    """所有仍处于「已移入废纸篓」状态的原路径（供前端标灰）。"""
    mdir = data_dir / "manifests"
    out: list[str] = []
    if not mdir.exists():
        return out
    for p in mdir.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if d.get("status") != "applied":
            continue
        for e in d.get("entries", []):
            out.append(e["orig"])
    return out


# ---------------------------------------------------------------- thumbnails


def _thumb_path(data_dir: Path, sha: str) -> Path:
    cache = data_dir / "thumbs"
    cache.mkdir(parents=True, exist_ok=True)
    return cache / sha[:24]


def make_thumb(data_dir: Path, f: dict) -> Path | None:
    key = _thumb_path(data_dir, f["sha256"])
    for ext in (".jpg", ".png"):
        p = Path(str(key) + ext)
        if p.exists() and p.stat().st_size > 0:
            return p
    src = Path(f["path"])
    if not src.exists():
        return None
    tmpdir = Path(tempfile.mkdtemp(prefix="pd_thumb_"))
    try:
        if f.get("is_video"):
            r = subprocess.run(["qlmanage", "-t", "-s", "320", "-o", str(tmpdir), str(src)],
                               capture_output=True, timeout=25)
            pngs = list(tmpdir.glob("*.png"))
            if pngs and pngs[0].stat().st_size > 0:
                out = Path(str(key) + ".png")
                shutil.copyfile(pngs[0], out)
                return out
        else:
            out = Path(str(key) + ".jpg")
            r = subprocess.run(["sips", "-Z", "320", "-s", "format", "jpeg", str(src), "--out", str(out)],
                               capture_output=True, timeout=25)
            if out.exists() and out.stat().st_size > 0:
                return out
        # 兜底: qlmanage
        r = subprocess.run(["qlmanage", "-t", "-s", "320", "-o", str(tmpdir), str(src)],
                           capture_output=True, timeout=25)
        pngs = list(tmpdir.glob("*.png"))
        if pngs and pngs[0].stat().st_size > 0:
            out = Path(str(key) + ".png")
            shutil.copyfile(pngs[0], out)
            return out
    except Exception:
        pass
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return None


# ---------------------------------------------------------------- HTTP server


class State:
    def __init__(self, data_dir: Path, trash_dir: Path):
        self.data_dir = data_dir
        self.trash_dir = trash_dir
        self.lock = threading.Lock()

    def load_scan(self) -> dict:
        p = self.data_dir / "scan.json"
        if not p.exists():
            raise FileNotFoundError("还没有扫描结果，先运行 scan")
        return json.loads(p.read_text(encoding="utf-8"))

    def file_index(self, scan_data: dict) -> dict[int, dict]:
        return {f["id"]: f for g in scan_data["groups"] for f in g["files"]}


def make_handler(state: State):
    class Handler(BaseHTTPRequestHandler):
        server_version = "photo-dedupe/1"

        def log_message(self, fmt, *args):
            sys.stderr.write("[photo_dedupe] " + (fmt % args) + "\n")

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path == "/" or path == "/index.html":
                html = _review_html().read_bytes()
                self._send(200, html, "text/html; charset=utf-8")
                return
            if path == "/api/state":
                try:
                    scan_data = state.load_scan()
                except FileNotFoundError as exc:
                    self._json(404, {"error": str(exc)})
                    return
                self._json(200, {
                    "generated_at": scan_data["generated_at"],
                    "roots": scan_data["roots"],
                    "stats": scan_data["stats"],
                    "groups": scan_data["groups"],
                    "manifests": list_manifests(state.data_dir),
                    "trashed_paths": list_trashed_paths(state.data_dir),
                })
                return
            if path.startswith("/api/thumb/"):
                try:
                    fid = int(path.rsplit("/", 1)[1])
                    scan_data = state.load_scan()
                    f = state.file_index(scan_data).get(fid)
                    if not f:
                        self._send(404, b"", "text/plain")
                        return
                    tp = make_thumb(state.data_dir, f)
                    if not tp:
                        self._send(204, b"", "text/plain")
                        return
                    ctype = "image/png" if tp.suffix == ".png" else "image/jpeg"
                    self._send(200, tp.read_bytes(), ctype)
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path not in ("/api/apply", "/api/undo"):
                self._send(404, b"not found", "text/plain")
                return
            length = int(self.headers.get("Content-Length", "0") or 0)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                self._json(400, {"error": "invalid json"})
                return
            with state.lock:
                try:
                    if parsed.path == "/api/apply":
                        scan_data = state.load_scan()
                        ids = [int(x) for x in payload.get("file_ids", [])]
                        res = apply_selection(scan_data, ids, state.data_dir, state.trash_dir)
                        self._json(200, res)
                    else:
                        mid = payload.get("manifest_id")
                        mdir = state.data_dir / "manifests"
                        cands = sorted(mdir.glob("*.json"), reverse=True) if mdir.exists() else []
                        if mid:
                            target = mdir / f"{mid}.json"
                        else:
                            target = next((p for p in cands if json.loads(p.read_text()).get("status") != "undone"), None)
                        if not target or not target.exists():
                            self._json(400, {"error": "没有可撤销的批次"})
                            return
                        self._json(200, undo_manifest(target))
                except ApplyError as exc:
                    self._json(400, {"error": str(exc)})
                except Exception as exc:
                    self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

    return Handler


def serve(data_dir: Path, trash_dir: Path, port: int, open_browser: bool) -> None:
    state = State(data_dir, trash_dir)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    url = f"http://127.0.0.1:{port}/"
    print(f"photo_dedupe 审查页: {url}")
    print("Ctrl+C 退出")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


# ---------------------------------------------------------------- CLI


def _default_roots() -> list[Path]:
    return [HOME / "Downloads", HOME / "Documents" / "个人材料", HOME / "Pictures"]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="photo_dedupe")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ps = sub.add_parser("scan", help="扫描并生成重复分组")
    ps.add_argument("--root", action="append", default=None, help="扫描目录（可多次指定）；缺省为 ~/Downloads、~/Documents/个人材料、~/Pictures")
    ps.add_argument("--exclude", action="append", default=[], help="额外跳过的目录名（可多次指定）")
    ps.add_argument("--include-repos", action="store_true", help="不跳过 AI能力探索 实验目录")
    ps.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))

    pv = sub.add_parser("serve", help="启动本地审查页面")
    pv.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    pv.add_argument("--trash-dir", default=str(DEFAULT_TRASH))
    pv.add_argument("--port", type=int, default=8765)
    pv.add_argument("--open", action="store_true")

    args = ap.parse_args(argv)
    data_dir = Path(args.data_dir).expanduser()

    if args.cmd == "scan":
        roots = [Path(r).expanduser() for r in args.root] if args.root else _default_roots()
        excludes = set(DEFAULT_EXCLUDE_NAMES) | set(args.exclude)
        if args.include_repos:
            excludes.discard("AI能力探索")
        res = scan(roots, excludes, data_dir)
        s = res["stats"]
        print(f"扫描目录: {', '.join(res['roots'])}")
        print(f"媒体文件: {s['media_files']} 个 / {s['media_bytes']/1e6:.1f} MB（其中 {s['hashed_files']} 个同大小候选参与 SHA-256 校验）")
        print(f"确认重复组: {s['groups']} 组，可清理 {s['redundant_files']} 个文件 / {s['redundant_bytes']/1e6:.1f} MB")
        print(f"  同名/副本类: {s['same_name_groups']} 组（默认勾选 {s['auto_select_groups']} 组）")
        print(f"  改名类: {s['renamed_groups']} 组（需人工确认）")
        print(f"  同名但内容不同（已排除，不计入重复）: {s['same_name_diff_content_groups']} 组")
        print(f"结果: {data_dir/'scan.json'}  用时 {s['elapsed_sec']}s")
        return 0

    if args.cmd == "serve":
        serve(data_dir, Path(args.trash_dir).expanduser(), args.port, args.open)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
