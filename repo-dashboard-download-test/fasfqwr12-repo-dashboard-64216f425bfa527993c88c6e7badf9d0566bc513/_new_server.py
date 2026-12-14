#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
repo-dashboard 后端
纯标准库实现: HTTP 服务 + git 只读命令封装
"""

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "config", "repos.json")
REPO_STATE_PATH = os.path.join(ROOT, "config", "repo_state.json")
FRONTEND_DIR = os.path.join(ROOT, "frontend")

HOST = "127.0.0.1"
PORT = 8866

SKIP_DIRS = {
    "node_modules", "__pycache__", ".venv", "venv", "env", "dist", "build",
    "$RECYCLE.BIN", "System Volume Information", ".idea", ".vs",
}

_repo_cache = {"paths": None, "ts": 0.0}
_summary_cache = {}
SUMMARY_TTL = 30
_cache_lock = threading.Lock()
SUMMARY_DISK_PATH = os.path.join(ROOT, "config", "summary_cache.json")


def load_summary_disk():
    try:
        if os.path.exists(SUMMARY_DISK_PATH):
            with open(SUMMARY_DISK_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def save_summary_disk(data):
    try:
        os.makedirs(os.path.dirname(SUMMARY_DISK_PATH), exist_ok=True)
        with open(SUMMARY_DISK_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception:
        pass


def load_repo_state():
    try:
        if os.path.exists(REPO_STATE_PATH):
            with open(REPO_STATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"repos": {}}


def save_repo_state(data):
    try:
        os.makedirs(os.path.dirname(REPO_STATE_PATH), exist_ok=True)
        with open(REPO_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception:
        pass


def get_repo_state(path):
    state = load_repo_state()
    return state.get("repos", {}).get(path, {})


def patch_repo_state(path, patch):
    state = load_repo_state()
    if "repos" not in state:
        state["repos"] = {}
    if path not in state["repos"]:
        state["repos"][path] = {}
    state["repos"][path].update(patch)
    save_repo_state(state)
    return state["repos"][path]


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"scan_roots": [], "scan_depth": 3, "repos": []}


def run_git(repo, args, timeout=20):
    cmd = ["git", "--no-optional-locks", "-C", repo, "-c", "core.quotepath=false"] + args
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=flags)
        return (p.returncode, p.stdout.decode("utf-8", errors="replace"), p.stderr.decode("utf-8", errors="replace"))
    except Exception as e:
        return -1, "", str(e)


def _walk(d, depth, found):
    if depth < 0:
        return
    try:
        entries = list(os.scandir(d))
    except Exception:
        return
    if any(e.name == ".git" for e in entries):
        found.add(os.path.normpath(d))
    for e in entries:
        if e.is_dir(follow_symlinks=False) and e.name not in SKIP_DIRS and not e.name.startswith("."):
            _walk(e.path, depth - 1, found)


def scan_repos(force=False):
    with _cache_lock:
        if not force and _repo_cache["paths"] is not None and time.time() - _repo_cache["ts"] < 60:
            return _repo_cache["paths"]
    cfg = load_config()
    found = set()
    for root in cfg.get("scan_roots", []):
        if os.path.isdir(root):
            _walk(root, int(cfg.get("scan_depth", 3)), found)
    for p in cfg.get("repos", []):
        if os.path.isdir(os.path.join(p, ".git")) or os.path.isfile(os.path.join(p, ".git")):
            found.add(os.path.normpath(p))
    excludes = {os.path.normpath(p) for p in cfg.get("exclude", [])}
    found -= excludes
    paths = sorted(found, key=lambda x: x.lower())
    if force:
        with _cache_lock:
            _summary_cache.clear()
    with _cache_lock:
        _repo_cache["paths"] = paths
        _repo_cache["ts"] = time.time()
    return paths


def is_known_repo(path):
    norm = os.path.normpath(path)
    return norm in set(scan_repos())


def refresh_repo_summary(path):
    norm = os.path.normpath(path)
    info = _repo_summary_uncached(path)
    repo_state = get_repo_state(norm)
    info["pinned"] = repo_state.get("pinned", False)
    info["hidden"] = repo_state.get("hidden", False)
    info["category"] = repo_state.get("category", "")
    ts = time.time()
    with _cache_lock:
        _summary_cache[norm] = (ts, info)
    disk = load_summary_disk()
    disk[norm] = {"ts": str(ts), "summary": info}
    save_summary_disk(disk)
    return info


def repo_summary(path):
    norm = os.path.normpath(path)
    now = time.time()
    with _cache_lock:
        hit = _summary_cache.get(norm)
        if hit and now - hit[0] < SUMMARY_TTL:
            return hit[1]
    disk = load_summary_disk()
    if norm in disk:
        item = disk[norm]
        ts = float(item.get("ts") or 0) if isinstance(item, dict) else 0
        summary = item.get("summary") if isinstance(item, dict) else None
        if isinstance(summary, dict) and now - ts < SUMMARY_TTL:
            with _cache_lock:
                _summary_cache[norm] = (ts, summary)
            return summary
    return refresh_repo_summary(norm)


def _parse_github(url):
    u = url.strip()
    if "github.com" not in u:
        return None
    u = u.removesuffix(".git")
    for sep in ("github.com/", "github.com:"):
        if sep in u:
            tail = u.split(sep, 1)[1].strip("/")
            if tail.count("/") >= 1:
                return "/".join(tail.split("/")[:2])
    return None


def _repo_summary_uncached(path):
    info = {
        "path": path, "name": os.path.basename(path), "branch": "?",
        "dirty": 0, "ahead": None, "behind": None, "last_commit": None,
        "remote": None, "github": None, "error": None,
        "pinned": False, "hidden": False, "category": "",
    }
    rc, out, err = run_git(path, ["rev-parse", "--abbrev-ref", "HEAD"])
    if rc == 0:
        info["branch"] = out.strip()
    else:
        rc2, out2, _ = run_git(path, ["symbolic-ref", "--short", "HEAD"])
        if rc2 == 0:
            info["branch"] = out2.strip() + " (无提交)"
        else:
            info["error"] = (err or "not a git repo").strip()[:200]
            return info
    rc, out, _ = run_git(path, ["status", "--porcelain"])
    if rc == 0:
        info["dirty"] = len([l for l in out.splitlines() if l.strip()])
    rc, out, _ = run_git(path, ["rev-list", "--left-right", "--count", "@{upstream}...HEAD"])
    if rc == 0:
        parts = out.split()
        if len(parts) == 2:
            info["behind"] = int(parts[0])
            info["ahead"] = int(parts[1])
    rc, out, _ = run_git(path, ["log", "-1", "--format=%at\x01%s\x01%an"])
    if rc == 0 and "\x01" in out:
        ts, msg, author = out.strip().split("\x01", 2)
        try:
            info["last_commit"] = {"ts": int(ts), "msg": msg, "author": author}
        except ValueError:
            pass
    rc, out, _ = run_git(path, ["remote", "get-url", "origin"])
    if rc == 0 and out.strip():
        info["remote"] = out.strip()
        info["github"] = _parse_github(out)
    return info


def _format_github_repo(r):
    return {
        "name": r.get("name"), "full_name": r.get("full_name"),
        "html_url": r.get("html_url"), "pushed_at": r.get("pushed_at"),
        "language": r.get("language"), "default_branch": r.get("default_branch"),
        "private": r.get("private", False),
    }


def github_repos(user):
    import urllib.request
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    gh = shutil.which("gh")
    gh_error = None
    if gh:
        try:
            cmd = [gh, "api", "/user/repos?per_page=100&sort=pushed&type=all"]
            p = subprocess.run(cmd, capture_output=True, timeout=20, creationflags=flags)
            if p.returncode == 0:
                data = json.loads(p.stdout.decode("utf-8", errors="replace"))
                if user:
                    data = [r for r in data if (r.get("owner") or {}).get("login", "").lower() == user.lower()]
                return {"repos": [_format_github_repo(r) for r in data], "source": "gh"}
            gh_error = (p.stderr or p.stdout).decode("utf-8", errors="replace").strip()[:300]
        except Exception as e:
            gh_error = str(e)[:300]
    url = f"https://api.github.com/users/{user}/repos?per_page=100&sort=pushed"
    req = urllib.request.Request(url, headers={"User-Agent": "repo-dashboard"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {"repos": [_format_github_repo(r) for r in data], "source": "api", "gh_error": gh_error}
    except Exception as e:
        msg = f"GitHub API 请求失败: {e}"
        if gh_error:
            msg = f"gh 请求失败: {gh_error}; " + msg
        return {"error": msg}


def git_stage(path, files):
    if not files:
        return {"error": "没有选择文件"}
    rc, out, err = run_git(path, ["add", "--"] + files, timeout=60)
    if rc != 0:
        return {"error": err.strip()[:500]}
    return {"ok": True}


def git_unstage(path, files):
    if not files:
        return {"error": "没有选择文件"}
    rc, out, err = run_git(path, ["restore", "--staged", "--"] + files, timeout=60)
    if rc != 0:
        return {"error": err.strip()[:500]}
    return {"ok": True}


def git_commit(path, message, files):
    if not message or not message.strip():
        return {"error": "提交说明不能为空"}
    if files:
        rc, _, err = run_git(path, ["add", "--"] + files, timeout=60)
        if rc != 0:
            return {"error": "add 失败: " + err.strip()[:300]}
    rc, out, _ = run_git(path, ["diff", "--cached", "--name-only"])
    if rc == 0 and not out.strip():
        return {"error": "暂存区为空, 请先勾选要提交的文件"}
    rc, out, err = run_git(path, ["commit", "-m", message], timeout=60)
    if rc != 0:
        return {"error": (err or out).strip()[:500]}
    with _cache_lock:
        _summary_cache.pop(path, None)
    return {"ok": True, "detail": out.strip()[:300]}


def git_push(path):
    rc, out, err = run_git(path, ["push"], timeout=120)
    if rc != 0:
        return {"error": (err or out).strip()[:500]}
    with _cache_lock:
        _summary_cache.pop(path, None)
    return {"ok": True, "detail": (err or out).strip()[:300]}


def repo_log(path, skip=0, limit=50):
    fmt = "%H\x01%h\x01%an\x01%at\x01%s"
    rc, out, err = run_git(path, ["log", f"--skip={skip}", f"-n{limit}", f"--format={fmt}"])
    if rc != 0:
        return {"error": err.strip()[:200], "commits": []}
    commits = []
    for line in out.splitlines():
        parts = line.split("\x01")
        if len(parts) == 5:
            commits.append({"hash": parts[0], "short": parts[1], "author": parts[2], "ts": int(parts[3]), "msg": parts[4]})
    return {"commits": commits, "has_more": len(commits) == limit}


def commit_detail(path, commit):
    rc, out, err = run_git(path, ["show", "-s", "--format=%H\x01%an\x01%ae\x01%at\x01%B", commit])
    if rc != 0:
        return {"error": err.strip()[:200]}
    parts = out.split("\x01", 4)
    meta = {}
    if len(parts) == 5:
        meta = {"hash": parts[0], "author": parts[1], "email": parts[2], "ts": int(parts[3]), "msg": parts[4].strip()}
    rc, out, _ = run_git(path, ["show", "--name-status", "--format=", commit])
    files = []
    for line in out.splitlines():
        if "\t" in line:
            seg = line.split("\t")
            files.append({"status": seg[0], "file": seg[-1]})
    rc, patch, _ = run_git(path, ["show", "--format=", "--patch", commit], timeout=30)
    if len(patch) > 1_500_000:
        patch = patch[:1_500_000] + "\n... (diff 过大已截断)"
    return {"meta": meta, "files": files, "patch": patch}


def worktree_status(path):
    rc, out, err = run_git(path, ["status", "--porcelain"])
    if rc != 0:
        return {"error": err.strip()[:200]}
    staged, unstaged, untracked = [], [], []
    for line in out.splitlines():
        if len(line) < 3:
            continue
        x, y, f = line[0], line[1], line[3:]
        if x == "?" and y == "?":
            untracked.append(f)
            continue
        if x not in (" ", "?"):
            staged.append({"status": x, "file": f})
        if y not in (" ", "?"):
            unstaged.append({"status": y, "file": f})
    rc, patch_unstaged, _ = run_git(path, ["diff"], timeout=30)
    rc, patch_staged, _ = run_git(path, ["diff", "--cached"], timeout=30)
    patch = ""
    if patch_staged.strip():
        patch += patch_staged
    if patch_unstaged.strip():
        patch += ("\n" if patch else "") + patch_unstaged
    if len(patch) > 1_500_000:
        patch = patch[:1_500_000] + "\n... (diff 过大已截断)"
    return {"staged": staged, "unstaged": unstaged, "untracked": untracked, "patch": patch}


def open_in_explorer(path):
    if os.name == "nt":
        subprocess.Popen(["explorer", path])
        return True
    return False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _err(self, code, msg):
        self._send(code, {"error": msg})

    def _query(self):
        q = urllib.parse.urlparse(self.path)
        return q.path, {k: v[0] for k, v in urllib.parse.parse_qs(q.query).items()}

    def _repo_param(self, params):
        path = params.get("path", "")
        if not path:
            self._err(400, "缺少 path 参数")
            return None
        if not is_known_repo(path):
            self._err(403, f"未登记的仓库: {path}")
            return None
        return os.path.normpath(path)

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n <= 0 or n > 10_000_000:
                return {}
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        path, params = self._query()
        try:
            if path == "/" or path == "/index.html":
                with open(os.path.join(FRONTEND_DIR, "index.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            elif path == "/api/repos":
                force = params.get("refresh") == "1"
                paths = scan_repos(force=force)
                with ThreadPoolExecutor(max_workers=8) as ex:
                    summaries = list(ex.map(repo_summary, paths))
                cfg = load_config()
                self._send(200, {"repos": summaries, "scan_roots": cfg.get("scan_roots", [])})
            elif path == "/api/log":
                repo = self._repo_param(params)
                if repo:
                    skip = int(params.get("skip", 0))
                    limit = min(int(params.get("limit", 50)), 200)
                    self._send(200, repo_log(repo, skip, limit))
            elif path == "/api/commit":
                repo = self._repo_param(params)
                if repo:
                    h = params.get("hash", "")
                    if not h or not all(c in "0123456789abcdef" for c in h.lower()):
                        self._err(400, "非法 hash")
                    else:
                        self._send(200, commit_detail(repo, h))
            elif path == "/api/worktree":
                repo = self._repo_param(params)
                if repo:
                    self._send(200, worktree_status(repo))
            elif path == "/api/github":
                user = params.get("user") or load_config().get("github_user", "")
                if not user:
                    self._err(400, "未配置 github_user")
                else:
                    self._send(200, github_repos(user))
            elif path == "/api/batch-status":
                paths = scan_repos()
                with ThreadPoolExecutor(max_workers=8) as ex:
                    summaries = list(ex.map(repo_summary, paths))
                self._send(200, {"repos": summaries})
            elif path == "/api/repo-state":
                repo = self._repo_param(params)
                if repo:
                    state = get_repo_state(repo)
                    self._send(200, {"repo": repo, "state": state})
            else:
                self._err(404, "not found")
        except Exception as e:
            self._err(500, f"{type(e).__name__}: {e}")

    def do_POST(self):
        path, params = self._query()
        try:
            if path == "/api/open":
                repo = self._repo_param(params)
                if repo:
                    ok = open_in_explorer(repo)
                    self._send(200, {"ok": ok})
            elif path == "/api/repo-state":
                body = self._read_json()
                repo = self._repo_param({"path": body.get("path", "")})
                if not repo:
                    return
                patch = {k: v for k, v in body.items() if k != "path"}
                updated = patch_repo_state(repo, patch)
                with _cache_lock:
                    _summary_cache.pop(repo, None)
                self._send(200, {"ok": True, "repo": repo, "state": updated})
            elif path in ("/api/stage", "/api/unstage", "/api/commit-create", "/api/push"):
                body = self._read_json()
                repo = self._repo_param({"path": body.get("path", "")})
                if not repo:
                    return
                files = body.get("files") or []
                if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
                    self._err(400, "files 参数非法")
                    return
                if path == "/api/stage":
                    self._send(200, git_stage(repo, files))
                elif path == "/api/unstage":
                    self._send(200, git_unstage(repo, files))
                elif path == "/api/commit-create":
                    self._send(200, git_commit(repo, body.get("message", ""), files))
                else:
                    self._send(200, git_push(repo))
            else:
                self._err(404, "not found")
        except Exception as e:
            self._err(500, f"{type(e).__name__}: {e}")


def run(open_browser=True):
    server = None
    port = PORT
    for candidate in [PORT, 8866, 8975, 9234, 17680, 28090]:
        try:
            server = ThreadingHTTPServer((HOST, candidate), Handler)
            port = candidate
            break
        except OSError as e:
            print(f"端口 {candidate} 不可用 ({e}), 尝试下一个...")
    if server is None:
        print("没有可用端口, 退出")
        return
    url = f"http://{HOST}:{port}"
    print(f"repo-dashboard 已启动: {url}")
    print(f"配置文件: {CONFIG_PATH}")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    run()