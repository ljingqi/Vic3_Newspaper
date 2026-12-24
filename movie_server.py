#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V3 Journal 本地剧本工坊与阅读页轻量 HTTP 服务 (movie_server.py)
==================================================================
纯 Python 标准库实现，零第三方依赖，仅监听本机回环地址 (127.0.0.1)。

职责：
1. 托管各战役会话阅读页 `output/<国名>/index.html` 与 `assets/`；
2. 提供剧本工坊 API（同时支持 HTTP 同源与 `file://` 跨域访问）：
   - `GET  /api/health`          服务健康与 API Key 就绪态检测
   - `GET  /api/movie/list`      读取指定战役与年份已生成的全部剧本
   - `POST /api/movie/preview`   离线预演玩家自定义配方生成的 StoryBible 蓝图
   - `POST /api/movie/optimize`  仿 HAC 爬山优化未锁定槽位
   - `POST /api/movie/generate`  调用 DeepSeek 生成三幕分场剧本并落盘刷新阅读页
   - `POST /api/movie/delete`    删除指定剧本草稿并刷新阅读页

用法：
    python movie_server.py --open
    python movie_server.py --folder 法兰西 --port 18360 --open
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
import socket
import sys
import threading
import urllib.parse
import webbrowser

import crime_game as CG
import journal
import journal_save as JS
import movie
import movie_catalog as MC

DEFAULT_PORT = 18360
_GEN_LOCK = threading.Lock()
_BG_SERVER = None


def _resolve_port(cfg=None, port=None):
    if port is not None:
        return int(port)
    cfg = cfg or journal.load_config()
    try:
        return int(cfg.get("movie_server_port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        return DEFAULT_PORT


def _is_port_open(port, host="127.0.0.1"):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.35)
        return s.connect_ex((host, int(port))) == 0


def _list_campaign_folders(journal_dir):
    if not os.path.isdir(journal_dir):
        return []
    rows = []
    for name in os.listdir(journal_dir):
        if name == "Archive" or name.startswith("."):
            continue
        p = os.path.join(journal_dir, name)
        if not os.path.isdir(p):
            continue
        idx = os.path.join(p, "index.html")
        if os.path.isfile(idx):
            rows.append((os.path.getmtime(idx), name))
    rows.sort(reverse=True)
    return [name for _, name in rows]


def _safe_folder(journal_dir, folder):
    f = str(folder or "").strip()
    if not f or "/" in f or "\\" in f or ".." in f:
        return None
    full = os.path.join(journal_dir, f)
    return f if os.path.isdir(full) else None


def _has_valid_api_key(cfg):
    key = (cfg.get("deepseek_api_key") or "").strip()
    return bool(key and "sk-" in key and "这里" not in key and "填写" not in key)


def _make_handler(default_folder=None):
    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            # 保持控制台清爽，关键动作由 movie/journal 记日志
            pass

        def _cors_headers(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")

        def _send_json(self, code, payload):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self._cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(self, code, data, ctype):
            self.send_response(code)
            self._cors_headers()
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self):
            try:
                clen = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                clen = 0
            if clen <= 0 or clen > 2 * 1024 * 1024:
                return {}
            body = self.rfile.read(clen)
            return json.loads(body.decode("utf-8"))

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parsed.path)
            qs = urllib.parse.parse_qs(parsed.query)
            cfg = journal.load_config()
            jdir = cfg["journal_dir"]

            if path == "/api/health":
                folders = _list_campaign_folders(jdir)
                self._send_json(200, {
                    "ok": True,
                    "service": "v3journal-movie-studio",
                    "model": cfg.get("deepseek_model") or "",
                    "has_api_key": _has_valid_api_key(cfg),
                    "folders": folders,
                })
                return

            if path == "/api/movie/list":
                folder = _safe_folder(jdir, (qs.get("folder") or [""])[0])
                year_s = (qs.get("year") or [""])[0]
                if not folder or not year_s.isdigit():
                    self._send_json(400, {"ok": False, "error": "缺少有效的 folder 或 year 参数"})
                    return
                base = os.path.join(jdir, folder)
                scripts = movie.list_year_scripts(base, int(year_s), include_html=True)
                self._send_json(200, {"ok": True, "folder": folder, "year": int(year_s), "scripts": scripts})
                return

            if path == "/api/crime/state":
                folder = _safe_folder(jdir, (qs.get("folder") or [""])[0])
                year_s = (qs.get("year") or [""])[0]
                if not folder or not year_s.isdigit():
                    self._send_json(400, {"ok": False, "error": "缺少有效的 folder 或 year 参数"})
                    return
                base = os.path.join(jdir, folder)
                yr = int(year_s)
                raw_b = JS.load_crime_case_bundle(base, yr)
                compiled = CG.compile_bundle(raw_b) if raw_b else None
                raw_recs = CG.load_game_records(base, yr).get("records") or {}
                recs = CG.publicize_records(raw_recs, raw_b)
                self._send_json(200, {
                    "ok": True, "folder": folder, "year": yr,
                    "bundle": compiled, "records": recs,
                })
                return

            # 静态阅读页托管：/ → 重定向到默认或最新战役
            if path in ("", "/"):
                folders = _list_campaign_folders(jdir)
                target = default_folder if (default_folder and default_folder in folders) else (folders[0] if folders else "")
                if not target:
                    self._send_bytes(404, "当前 output 目录下暂无战役阅读页。".encode("utf-8"), "text/plain; charset=utf-8")
                    return
                loc = "/" + urllib.parse.quote(target) + "/"
                self.send_response(302)
                self._cors_headers()
                self.send_header("Location", loc)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            parts = [p for p in path.split("/") if p]
            folder = _safe_folder(jdir, parts[0]) if parts else None
            if not folder:
                self._send_bytes(404, "Not Found".encode("utf-8"), "text/plain; charset=utf-8")
                return

            if len(parts) == 1 and not path.endswith("/"):
                loc = "/" + urllib.parse.quote(folder) + "/"
                self.send_response(302)
                self._cors_headers()
                self.send_header("Location", loc)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            base = os.path.join(jdir, folder)
            if len(parts) == 1 or (len(parts) == 2 and parts[1] == "index.html"):
                idx_path = os.path.join(base, "index.html")
                if not os.path.isfile(idx_path):
                    self._send_bytes(404, "index.html 未找到".encode("utf-8"), "text/plain; charset=utf-8")
                    return
                with open(idx_path, "rb") as f:
                    self._send_bytes(200, f.read(), "text/html; charset=utf-8")
                return

            if len(parts) == 3 and parts[1] == "assets":
                fn = os.path.basename(parts[2])
                ap = os.path.join(base, "assets", fn)
                if not os.path.isfile(ap):
                    self._send_bytes(404, b"Not Found", "text/plain; charset=utf-8")
                    return
                ctype = mimetypes.guess_type(fn)[0] or "application/octet-stream"
                with open(ap, "rb") as f:
                    self._send_bytes(200, f.read(), ctype)
                return

            self._send_bytes(404, b"Not Found", "text/plain; charset=utf-8")

        def do_POST(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parsed.path)
            cfg = journal.load_config()
            jdir = cfg["journal_dir"]

            try:
                body = self._read_json_body()
            except ValueError as e:
                self._send_json(400, {"ok": False, "error": f"JSON 解析失败: {e}"})
                return

            folder = _safe_folder(jdir, body.get("folder"))
            year_raw = body.get("year")
            if not folder or not str(year_raw or "").isdigit():
                self._send_json(400, {"ok": False, "error": "缺少有效的 folder 或 year 参数"})
                return
            year = int(year_raw)

            if path == "/api/movie/preview":
                try:
                    preview = movie.preview_custom_movie(folder, year, body.get("recipe"), cfg=cfg)
                    self._send_json(200, {"ok": True, "preview": preview})
                except Exception as e:
                    self._send_json(400, {"ok": False, "error": str(e)})
                return

            if path == "/api/movie/optimize":
                try:
                    base = os.path.join(jdir, folder)
                    raw, mag = movie._load_year_raw_and_mag(base, year)
                    if raw is None:
                        raise FileNotFoundError(f"未找到 {folder} {year} 年原始数据")
                    yctx = MC.extract_year_studio_context(raw, mag)
                    best_rec, best_ev = MC.optimize_recipe(
                        body.get("recipe"),
                        locked_ids=body.get("locked_ids") or [],
                        year_ctx=yctx,
                    )
                    self._send_json(200, {"ok": True, "recipe": best_rec, "scores": best_ev})
                except Exception as e:
                    self._send_json(400, {"ok": False, "error": str(e)})
                return

            if path == "/api/movie/generate":
                if not _has_valid_api_key(cfg):
                    self._send_json(400, {"ok": False, "error": "请先在 config.json 中填写有效的 deepseek_api_key"})
                    return
                with _GEN_LOCK:
                    try:
                        rec = movie.generate_custom_movie(
                            folder,
                            year,
                            body.get("recipe"),
                            cfg=cfg,
                            overwrite_id=body.get("overwrite_id"),
                        )
                        base = os.path.join(jdir, folder)
                        all_scripts = movie.list_year_scripts(base, year, include_html=True)
                        self._send_json(200, {"ok": True, "script": rec, "scripts": all_scripts})
                    except Exception as e:
                        journal.log(f"[movie_server] 生成剧本失败 ({folder}/{year}): {e}")
                        self._send_json(500, {"ok": False, "error": str(e)})
                return

            if path == "/api/movie/delete":
                sid = str(body.get("script_id") or "").strip()
                if not sid:
                    self._send_json(400, {"ok": False, "error": "缺少 script_id"})
                    return
                with _GEN_LOCK:
                    try:
                        deleted = movie.delete_custom_movie(folder, year, sid, cfg=cfg)
                        base = os.path.join(jdir, folder)
                        all_scripts = movie.list_year_scripts(base, year, include_html=True)
                        self._send_json(200, {"ok": True, "deleted": deleted, "scripts": all_scripts})
                    except Exception as e:
                        self._send_json(500, {"ok": False, "error": str(e)})
                return

            if path == "/api/crime/generate":
                if not _has_valid_api_key(cfg):
                    self._send_json(400, {"ok": False, "error": "请先在 config.json 中填写有效的 deepseek_api_key"})
                    return
                with _GEN_LOCK:
                    try:
                        rec, article_md = CG.generate_crime_article(
                            folder, year, body, cfg=cfg
                        )
                        base = os.path.join(jdir, folder)
                        raw_b = JS.load_crime_case_bundle(base, year)
                        raw_recs = CG.load_game_records(base, year).get("records") or {}
                        recs = CG.publicize_records(raw_recs, raw_b)
                        rec_pub = CG.public_record(rec) if isinstance(rec, dict) else rec
                        art_html = ""
                        render_warning = ""
                        try:
                            import htmlview
                            art_html = htmlview.md_to_html(article_md)
                        except Exception as re_err:
                            render_warning = f"特稿已写入杂志并落盘，页面预览渲染失败：{re_err}"
                            journal.log(f"[movie_server] 罪案特稿 HTML 渲染失败 ({folder}/{year}): {re_err}")
                        resp = {
                            "ok": True,
                            "record": rec_pub,
                            "records": recs,
                            "article_html": art_html,
                        }
                        if render_warning:
                            resp["warning"] = render_warning
                        self._send_json(200, resp)
                    except ValueError as e:
                        self._send_json(400, {"ok": False, "error": str(e)})
                    except Exception as e:
                        journal.log(f"[movie_server] 生成罪案特稿失败 ({folder}/{year}): {e}")
                        self._send_json(500, {"ok": False, "error": str(e)})
                return

            if path == "/api/crime/reset":
                cid = str(body.get("case_id") or "").strip()
                if not cid:
                    self._send_json(400, {"ok": False, "error": "缺少 case_id"})
                    return
                with _GEN_LOCK:
                    try:
                        removed = CG.reset_crime_article(folder, year, cid, cfg=cfg)
                        base = os.path.join(jdir, folder)
                        raw_b = JS.load_crime_case_bundle(base, year)
                        raw_recs = CG.load_game_records(base, year).get("records") or {}
                        recs = CG.publicize_records(raw_recs, raw_b)
                        self._send_json(200, {"ok": True, "removed": removed, "records": recs})
                    except Exception as e:
                        self._send_json(500, {"ok": False, "error": str(e)})
                return

            self._send_json(404, {"ok": False, "error": "未知接口"})

    return StudioHandler


def start_background_server(port=None, default_folder=None, cfg=None):
    """在后台守护线程启动本地剧本工坊服务；若端口已在运行则静默复用。"""
    global _BG_SERVER
    cfg = cfg or journal.load_config()
    if not cfg.get("movie_server_auto_start", True) and port is None:
        return None, _resolve_port(cfg)
    p = _resolve_port(cfg, port)
    if _BG_SERVER is not None or _is_port_open(p):
        return _BG_SERVER, p
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", p), _make_handler(default_folder))
        t = threading.Thread(target=httpd.serve_forever, name="movie-studio-server", daemon=True)
        t.start()
        _BG_SERVER = httpd
        journal.log(f"[movie_server] 剧本工坊本地服务已启动: http://127.0.0.1:{p}/")
        return httpd, p
    except OSError as e:
        journal.log(f"[movie_server] 本地服务启动跳过 (端口 {p}): {e}")
        return None, p


def main(argv=None):
    parser = argparse.ArgumentParser(description="V3 Journal 剧本工坊与阅读页本地服务")
    parser.add_argument("--port", type=int, default=None, help=f"监听端口（默认 {DEFAULT_PORT}）")
    parser.add_argument("--folder", default=None, help="默认打开的战役目录名（如 法兰西）")
    parser.add_argument("--open", action="store_true", help="启动后自动在默认浏览器打开阅读页")
    args = parser.parse_args(argv)

    cfg = journal.load_config()
    p = _resolve_port(cfg, args.port)
    jdir = cfg["journal_dir"]
    folders = _list_campaign_folders(jdir)
    target = args.folder if (args.folder and args.folder in folders) else (folders[0] if folders else "")
    url = f"http://127.0.0.1:{p}/" + (urllib.parse.quote(target) + "/" if target else "")

    if _is_port_open(p):
        print(f"本地剧本工坊服务已在端口 {p} 运行: {url}")
        if args.open:
            webbrowser.open(url)
        return 0

    httpd = ThreadingHTTPServer(("127.0.0.1", p), _make_handler(target))
    print(f"V3 Journal 剧本工坊本地服务已启动: {url}")
    print("（保持本窗口开启即可在阅读页中随时组合元素并点击生成电影剧本；按 Ctrl+C 停止）")
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
