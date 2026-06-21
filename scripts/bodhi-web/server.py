"""BODHI Web Dashboard server.

`scripts/bodhi web` 调起。纯 Python stdlib + 路由表。

API:
  GET /api/dashboard
  GET /api/series
  GET /api/episode/<EP>
  GET /api/shots/<EP>
  GET /api/character/<NAME>
  GET /api/characters
  GET /api/scenes
  GET /api/props
  GET /api/budget?ep=
  GET /api/runs?ep=&stage=&shot=&limit=&offset=
  GET /api/lint/<EP>

Write API (需 --rw 启用):
  POST   /api/select        body: {ep, shot, take, reason}
  PATCH  /api/published     body: {path, lock_reason}
  POST   /api/regen         body: {ep, shot, kind}

Media:
  GET /media/<path>          → 服 ROOT 下文件（白名单防 ../）
  GET /thumb/<size>/<path>   → PIL 缩略图，size in {sm, md, lg}

Static:
  /                          → index.html
  /<file.js|css|html>        → 静态文件
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
import subprocess
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

sys.path.insert(0, str(HERE))
import aggregator  # noqa: E402
import thumbs  # noqa: E402


class Handler(BaseHTTPRequestHandler):
    rw_mode: bool = False  # 类属性，启动时设置

    def log_message(self, fmt, *args):
        if os.environ.get("BODHI_WEB_QUIET") == "1":
            return
        sys.stderr.write(f"[bodhi-web] {fmt % args}\n")

    # ── 工具 ────────────────────────────────────────────────────
    def _send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text, status=200, ctype="text/plain; charset=utf-8"):
        body = text.encode("utf-8") if isinstance(text, str) else text
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, cache=False):
        if not path.exists() or not path.is_file():
            self.send_error(404, "not found")
            return
        ctype, _ = mimetypes.guess_type(str(path))
        ctype = ctype or "application/octet-stream"
        size = path.stat().st_size
        # Range 支持（视频/音频拖动 seek）—— 音频原来漏了：导致 wav 进度条拖不动，
        # 且每次 play/seek 重下整个未压缩 wav，多条大 wav 同时加载会卡死浏览器标签页。
        range_hdr = self.headers.get("Range")
        if range_hdr and (ctype.startswith("video/") or ctype.startswith("audio/")):
            m = re.match(r"bytes=(\d*)-(\d*)", range_hdr)
            if m:
                start = int(m.group(1)) if m.group(1) else 0
                end = int(m.group(2)) if m.group(2) else size - 1
                end = min(end, size - 1)
                length = end - start + 1
                self.send_response(206)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(length))
                self.end_headers()
                try:
                    with path.open("rb") as f:
                        f.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = f.read(min(64 * 1024, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    # 浏览器 seek 时常中断在飞的 range 请求，属正常
                    pass
                return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        if ctype.startswith("video/") or ctype.startswith("audio/"):
            self.send_header("Accept-Ranges", "bytes")
        if cache:
            self.send_header("Cache-Control", "public, max-age=86400")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            with path.open("rb") as f:
                while True:
                    chunk = f.read(64 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _safe_path(self, rel: str) -> Path | None:
        """白名单：只允许 ROOT 下，禁 ../。"""
        rel = urllib.parse.unquote(rel).lstrip("/")
        p = (ROOT / rel).resolve()
        try:
            p.relative_to(ROOT.resolve())
        except ValueError:
            return None
        return p

    def _read_json_body(self) -> dict:
        n = int(self.headers.get("Content-Length", "0"))
        if n <= 0:
            return {}
        raw = self.rfile.read(n).decode("utf-8")
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}

    def _load_prompt_json(self, rel: str | None):
        """校验 + 读 .prompts/ 下的 shot/asset prompt JSON → (Path, dict)。
        非法时已 _send_json 错误，返回 (None, None)。"""
        if not rel:
            self._send_json({"error": "path required"}, 400)
            return None, None
        p = self._safe_path(rel)
        if p is None or not p.exists() or p.suffix != ".json" or ".prompts" not in p.parts:
            self._send_json({"error": "invalid prompt json path（必须是 .prompts/ 下的 .json）"}, 400)
            return None, None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            self._send_json({"error": f"existing json parse failed: {e}"}, 400)
            return None, None
        if not isinstance(data, dict):
            self._send_json({"error": "prompt json 顶层不是对象"}, 400)
            return None, None
        return p, data

    @staticmethod
    def _write_prompt_json(p: Path, data: dict) -> None:
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8")

    # ── GET 路由 ────────────────────────────────────────────────
    def do_GET(self):
        try:
            url = urllib.parse.urlparse(self.path)
            path = url.path
            qs = urllib.parse.parse_qs(url.query)

            # API
            if path == "/api/dashboard":
                return self._send_json(aggregator.get_dashboard())
            if path == "/api/series":
                return self._send_json(aggregator.get_series())
            if path == "/api/characters":
                return self._send_json({"items": aggregator.list_characters()})
            if path == "/api/scenes":
                return self._send_json({"items": aggregator.list_assets("scenes"),
                                        "realms": aggregator.list_scene_realms()})
            if path == "/api/props":
                return self._send_json({"items": aggregator.list_assets("props")})
            if path == "/api/packaging":
                return self._send_json({"packaging": aggregator.list_packaging()})
            m = re.match(r"^/api/episode/([^/]+)$", path)
            if m:
                return self._send_json(aggregator.get_episode(m.group(1)))
            m = re.match(r"^/api/shots/([^/]+)$", path)
            if m:
                return self._send_json(aggregator.list_episode_shots(m.group(1)))
            m = re.match(r"^/api/audio/([^/]+)$", path)
            if m:
                return self._send_json(aggregator.list_audio(m.group(1)))
            m = re.match(r"^/api/character/([^/]+)$", path)
            if m:
                return self._send_json(aggregator.get_character(urllib.parse.unquote(m.group(1))))
            if path == "/api/budget":
                ep = qs.get("ep", [None])[0]
                return self._send_json(aggregator.get_budget(ep))
            if path == "/api/runs":
                return self._send_json(aggregator.list_runs(
                    ep=qs.get("ep", [None])[0],
                    stage=qs.get("stage", [None])[0],
                    shot=qs.get("shot", [None])[0],
                    limit=int(qs.get("limit", ["100"])[0]),
                    offset=int(qs.get("offset", ["0"])[0]),
                ))
            m = re.match(r"^/api/lint/([^/]+)$", path)
            if m:
                return self._send_json(aggregator.get_lint(m.group(1)))
            m = re.match(r"^/api/continuity/([^/]+)$", path)
            if m:
                return self._send_json(aggregator.get_continuity(m.group(1)))
            if path == "/api/events":
                return self._send_json(aggregator.list_events(
                    ep=qs.get("ep", [None])[0],
                    limit=int(qs.get("limit", ["200"])[0]),
                ))
            m = re.match(r"^/api/character-usage/([^/]+)$", path)
            if m:
                return self._send_json(aggregator.character_usage(urllib.parse.unquote(m.group(1))))
            if path == "/api/search":
                return self._send_json(aggregator.search(
                    q=qs.get("q", [""])[0],
                    limit=int(qs.get("limit", ["50"])[0]),
                ))
            if path == "/api/ref-assets":
                return self._send_json({"items": aggregator.list_ref_assets()})
            if path == "/api/rw":
                return self._send_json({"rw": Handler.rw_mode})

            # Media
            m = re.match(r"^/media/(.+)$", path)
            if m:
                p = self._safe_path(m.group(1))
                if p is None:
                    self.send_error(403, "forbidden")
                    return
                return self._send_file(p, cache=False)

            # Thumb
            m = re.match(r"^/thumb/(sm|md|lg)/(.+)$", path)
            if m:
                size_label, rel = m.group(1), urllib.parse.unquote(m.group(2))
                # 路径白名单检查
                p = self._safe_path(rel)
                if p is None:
                    self.send_error(403, "forbidden")
                    return
                thumb_path = thumbs.thumb(rel, size_label)
                if not thumb_path:
                    # 回退：直送原图
                    return self._send_file(p, cache=True)
                return self._send_file(thumb_path, cache=True)

            # Static
            if path == "/" or path == "/index.html":
                return self._send_file(HERE / "index.html")
            if path in ("/app.js", "/style.css", "/tailwind.js"):
                f = HERE / path.lstrip("/")
                if f.exists():
                    return self._send_file(f, cache=False)

            self.send_error(404, "not found")
        except BrokenPipeError:
            pass
        except Exception as e:  # 防止单条请求挂掉整个服务
            try:
                self._send_json({"error": str(e), "type": type(e).__name__}, status=500)
            except Exception:
                pass

    # ── 写入路由（需 --rw）────────────────────────────────────
    def _require_rw(self) -> bool:
        if not Handler.rw_mode:
            self._send_json({"error": "read-only mode; start with --rw to enable writes"},
                            status=403)
            return False
        return True

    def do_POST(self):
        try:
            url = urllib.parse.urlparse(self.path)
            path = url.path
            if path == "/api/select":
                if not self._require_rw():
                    return
                body = self._read_json_body()
                ep, shot, take, reason = body.get("ep"), body.get("shot"), body.get("take"), body.get("reason", "")
                if not (ep and shot and take):
                    return self._send_json({"error": "ep/shot/take required"}, 400)
                r = subprocess.run(
                    ["python3", str(ROOT / "scripts/bodhi"), "select",
                     f"{ep}.{shot}", str(take), "--reason", reason],
                    capture_output=True, text=True, cwd=str(ROOT),
                )
                if r.returncode == 0:
                    aggregator.invalidate_shots(ep)
                return self._send_json({
                    "exit": r.returncode, "stdout": r.stdout, "stderr": r.stderr,
                })
            if path == "/api/regen":
                if not self._require_rw():
                    return
                body = self._read_json_body()
                ep, shot, kind = body.get("ep"), body.get("shot"), body.get("kind", "video")
                if not (ep and shot):
                    return self._send_json({"error": "ep/shot required"}, 400)
                # 走 chain_render.py SHOTS=
                r = subprocess.run(
                    ["make", f"EP={ep}", "render", f"SHOTS={shot}"],
                    capture_output=True, text=True, cwd=str(ROOT), timeout=20,
                )
                aggregator.invalidate_shots(ep)
                return self._send_json({
                    "exit": r.returncode, "stdout": r.stdout, "stderr": r.stderr,
                    "note": "异步提交；进度看 runs.jsonl 或 /api/runs",
                })
            if path == "/api/prompt":
                if not self._require_rw():
                    return
                body = self._read_json_body()
                new_prompt = body.get("prompt")
                if new_prompt is None:
                    return self._send_json({"error": "prompt required"}, 400)
                if not isinstance(new_prompt, str):
                    return self._send_json({"error": "prompt must be a string"}, 400)
                p, data = self._load_prompt_json(body.get("path"))
                if p is None:
                    return
                data["prompt"] = new_prompt
                self._write_prompt_json(p, data)
                aggregator.invalidate_shots()  # prompt 改动影响该镜，全清最稳
                return self._send_json({"ok": True, "path": body.get("path"), "len": len(new_prompt)})
            if path == "/api/ref-image":
                # 换某镜某 slot 的参考图：body {path, slot(1-based), token}
                if not self._require_rw():
                    return
                body = self._read_json_body()
                token = body.get("token")
                slot = body.get("slot")
                if not token or not isinstance(token, str):
                    return self._send_json({"error": "token required"}, 400)
                try:
                    slot = int(slot)
                except (TypeError, ValueError):
                    return self._send_json({"error": "slot must be 1-based int"}, 400)
                p, data = self._load_prompt_json(body.get("path"))
                if p is None:
                    return
                refs = data.get("ref_images")
                if not isinstance(refs, list) or not (1 <= slot <= len(refs)):
                    return self._send_json({"error": f"slot {slot} 超出 ref_images 范围（1..{len(refs) if isinstance(refs, list) else 0}）"}, 400)
                old = refs[slot - 1]
                refs[slot - 1] = token
                self._write_prompt_json(p, data)
                aggregator.invalidate_shots()
                return self._send_json({"ok": True, "slot": slot, "old": old, "token": token,
                                        "resolved": aggregator.resolve_ref_token(token)})
            if path == "/api/shot-channel":
                # 设某镜生成通道：body {path, channel in intl/libtv/cn}
                if not self._require_rw():
                    return
                body = self._read_json_body()
                channel = body.get("channel")
                if channel not in ("intl", "libtv", "cn"):
                    return self._send_json({"error": "channel must be intl/libtv/cn"}, 400)
                p, data = self._load_prompt_json(body.get("path"))
                if p is None:
                    return
                data["channel"] = channel
                self._write_prompt_json(p, data)
                aggregator.invalidate_shots()
                return self._send_json({"ok": True, "channel": channel})
            if path == "/api/intl-stage":
                # 即梦国际版 stage：body {ep, shot, port, generate}
                if not self._require_rw():
                    return
                body = self._read_json_body()
                ep, shot = body.get("ep"), body.get("shot")
                if not (ep and shot):
                    return self._send_json({"error": "ep/shot required"}, 400)
                try:
                    port = int(body.get("port") or 9224)
                except (TypeError, ValueError):
                    return self._send_json({"error": "port must be int"}, 400)
                intl = ROOT / "scripts" / "bodhi-intl"
                if not intl.exists():
                    return self._send_json({"error": "intl 通道未包含在本开源发行版（需自备 scripts/bodhi-intl）", "exit": -1}, 200)
                cmd = ["python3", str(intl), "stage",
                       f"{ep}.{shot}", "--port", str(port)]
                if body.get("generate"):
                    cmd.append("--generate")
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True,
                                       cwd=str(ROOT), timeout=240)
                except subprocess.TimeoutExpired:
                    return self._send_json({"error": "stage 超时（240s）；检查 Chrome CDP 端口是否在跑", "exit": -1}, 200)
                return self._send_json({"exit": r.returncode, "stdout": r.stdout, "stderr": r.stderr})
            if path == "/api/generate":
                # 国内版 / libtv 直接生成：后台 make render（耗时数分钟）
                if not self._require_rw():
                    return
                body = self._read_json_body()
                ep, shot = body.get("ep"), body.get("shot")
                if not (ep and shot):
                    return self._send_json({"error": "ep/shot required"}, 400)
                logp = ROOT / "_logs" / "bodhi-web-generate.log"
                logp.parent.mkdir(parents=True, exist_ok=True)
                logf = open(logp, "ab")
                try:
                    subprocess.Popen(
                        ["make", f"EP={ep}", "render", f"SHOTS={shot}"],
                        cwd=str(ROOT), stdout=logf, stderr=logf,
                        start_new_session=True,
                    )
                finally:
                    logf.close()
                return self._send_json({"ok": True, "note": f"已后台提交 make render SHOTS={shot}；进度看运行日志 / {logp.name}"})
            self.send_error(404, "not found")
        except BrokenPipeError:
            pass
        except Exception as e:
            self._send_json({"error": str(e), "type": type(e).__name__}, status=500)

    def do_PATCH(self):
        try:
            url = urllib.parse.urlparse(self.path)
            path = url.path
            if path == "/api/published":
                if not self._require_rw():
                    return
                body = self._read_json_body()
                rel, reason = body.get("path"), body.get("lock_reason", "")
                if not rel:
                    return self._send_json({"error": "path required"}, 400)
                p = self._safe_path(rel)
                if p is None or not p.exists() or not str(p).endswith(".published.json"):
                    return self._send_json({"error": "invalid published.json path"}, 400)
                try:
                    info = json.loads(p.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError) as e:
                    return self._send_json({"error": f"无法读取 published.json: {e}"}, 400)
                if not isinstance(info, dict):
                    return self._send_json({"error": "published.json 不是 JSON 对象"}, 400)
                info["lock_reason"] = reason
                p.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                aggregator.invalidate_shots()  # published.json 改动可能影响任意集，全清
                return self._send_json({"ok": True, "path": rel, "lock_reason": reason})
            self.send_error(404, "not found")
        except BrokenPipeError:
            pass
        except Exception as e:
            self._send_json({"error": str(e), "type": type(e).__name__}, status=500)


def serve(port: int = 7788, rw: bool = False, open_browser: bool = True):
    Handler.rw_mode = rw
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[bodhi-web] http://127.0.0.1:{port}/  rw={'on' if rw else 'off'}", file=sys.stderr)
    if open_browser:
        try:
            import webbrowser
            webbrowser.open(f"http://127.0.0.1:{port}/")
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[bodhi-web] stopped", file=sys.stderr)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7788)
    ap.add_argument("--rw", action="store_true", help="启用写入 API（select / lock_reason / regen）")
    ap.add_argument("--no-open", action="store_true", help="不自动开浏览器")
    args = ap.parse_args()
    serve(port=args.port, rw=args.rw, open_browser=not args.no_open)
