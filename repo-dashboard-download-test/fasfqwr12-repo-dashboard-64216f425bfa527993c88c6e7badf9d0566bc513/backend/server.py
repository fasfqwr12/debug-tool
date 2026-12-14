#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
repo-dashboard 后端
纯标准库实现: HTTP 服务 + git 只读命令封装
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import shlex
import shutil
import subprocess
import struct
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "config", "repos.json")
REPO_STATE_PATH = os.path.join(ROOT, "config", "repo_state.json")
FRONTEND_DIR = os.path.join(ROOT, "frontend")
OP_LOG_PATH = os.path.join(ROOT, "config", "operation_log.jsonl")
GITHUB_TOKEN_PATH = os.path.join(ROOT, "config", "github_token.json")
AUTH_CONFIG_PATH = os.path.join(ROOT, "config", "auth.json")
VAULT_PATH = os.path.join(ROOT, "config", "vault.enc.json")
AUTH_COOKIE_NAME = "repo_dashboard_session"
AUTH_REMEMBER_SECONDS = 60 * 60 * 24 * 30
AUTH_SESSION_SECONDS = 60 * 60 * 12

HOST = "127.0.0.1"
PORT = 8866

SKIP_DIRS = {
    "node_modules", "__pycache__", ".venv", "venv", "env", "dist", "build",
    "$RECYCLE.BIN", "System Volume Information", ".idea", ".vs",
    "target", "out", "bin", "obj", ".gradle", ".pytest_cache", ".tox",
    "__MACOSX", "CMakeFiles", ".nuget", "packages", "vendor",
    "output", "list", "Objects", "Listings", "DebugConfig",
}

# 默认忽略的文件扩展名
DEFAULT_IGNORE_EXTENSIONS = {
    ".exe", ".dll", ".so", ".dylib", ".a", ".lib", ".obj", ".o",
    ".pyc", ".pyo", ".pyd", ".class", ".jar", ".war", ".ear",
    ".zip", ".tar", ".gz", ".7z", ".rar", ".iso",
    ".log", ".tmp", ".temp", ".cache", ".bak", ".swp",
}

_repo_cache = {"paths": None, "ts": 0.0}
_summary_cache = {}
SUMMARY_TTL = 30
_cache_lock = threading.Lock()
_state_lock = threading.Lock()
SUMMARY_WORKERS = min(16, max(4, (os.cpu_count() or 4) * 2))
SUMMARY_DISK_PATH = os.path.join(ROOT, "config", "summary_cache.json")
_repo_state_cache = {"mtime": None, "data": None}
_vault_lock = threading.Lock()
_vault_cache = {"data": None, "key": None}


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
        mtime = os.path.getmtime(REPO_STATE_PATH) if os.path.exists(REPO_STATE_PATH) else None
        with _state_lock:
            if _repo_state_cache["data"] is not None and _repo_state_cache["mtime"] == mtime:
                return _repo_state_cache["data"]
            if mtime is not None:
                with open(REPO_STATE_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
            else:
                data = {"repos": {}}
            _repo_state_cache["mtime"] = mtime
            _repo_state_cache["data"] = data
            return data
    except Exception:
        return {"repos": {}}


def save_repo_state(data):
    try:
        os.makedirs(os.path.dirname(REPO_STATE_PATH), exist_ok=True)
        with open(REPO_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        with _state_lock:
            _repo_state_cache["mtime"] = os.path.getmtime(REPO_STATE_PATH)
            _repo_state_cache["data"] = data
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


def default_config():
    return {"scan_roots": [], "scan_depth": 3, "repos": [], "exclude": [], "ignore_dirs": [], "ignore_extensions": []}


def _read_plain_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default_config()


def _write_plain_config(data):
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_config():
    vault = get_unlocked_vault_data()
    if isinstance(vault, dict):
        cfg = vault.get("config")
        return cfg if isinstance(cfg, dict) else default_config()
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default_config()


def save_config(data):
    if update_unlocked_vault_config(data):
        return
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _auth_b64(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _auth_unb64(text):
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def _rotl32(v, n):
    return ((v << n) & 0xffffffff) | (v >> (32 - n))


def _chacha_qr(x, a, b, c, d):
    x[a] = (x[a] + x[b]) & 0xffffffff; x[d] ^= x[a]; x[d] = _rotl32(x[d], 16)
    x[c] = (x[c] + x[d]) & 0xffffffff; x[b] ^= x[c]; x[b] = _rotl32(x[b], 12)
    x[a] = (x[a] + x[b]) & 0xffffffff; x[d] ^= x[a]; x[d] = _rotl32(x[d], 8)
    x[c] = (x[c] + x[d]) & 0xffffffff; x[b] ^= x[c]; x[b] = _rotl32(x[b], 7)


def _chacha_block(key, counter, nonce):
    state = list(struct.unpack("<4I", b"expand 32-byte k") + struct.unpack("<8I", key) + (counter,) + struct.unpack("<3I", nonce))
    work = state[:]
    for _ in range(10):
        _chacha_qr(work, 0, 4, 8, 12); _chacha_qr(work, 1, 5, 9, 13); _chacha_qr(work, 2, 6, 10, 14); _chacha_qr(work, 3, 7, 11, 15)
        _chacha_qr(work, 0, 5, 10, 15); _chacha_qr(work, 1, 6, 11, 12); _chacha_qr(work, 2, 7, 8, 13); _chacha_qr(work, 3, 4, 9, 14)
    return struct.pack("<16I", *[((work[i] + state[i]) & 0xffffffff) for i in range(16)])


def _chacha_xor(key, nonce, data):
    out = bytearray()
    counter = 1
    for offset in range(0, len(data), 64):
        block = _chacha_block(key, counter, nonce)
        chunk = data[offset:offset + 64]
        out.extend(bytes([chunk[i] ^ block[i] for i in range(len(chunk))]))
        counter = (counter + 1) & 0xffffffff
    return bytes(out)


def _vault_package_exists():
    return os.path.exists(VAULT_PATH)


def _read_vault_package():
    try:
        if os.path.exists(VAULT_PATH):
            with open(VAULT_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return None


def _vault_auth_from_package(pkg):
    auth = (pkg or {}).get("auth") if isinstance(pkg, dict) else None
    if isinstance(auth, dict) and auth.get("salt") and auth.get("password_hash") and auth.get("secret"):
        cfg = dict(auth)
        cfg["enabled"] = True
        cfg["from_vault"] = True
        return cfg
    return None


def _vault_derive(password, salt, iterations):
    salt_bytes = _auth_unb64(salt) if isinstance(salt, str) else salt
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, int(iterations), dklen=64)


def _vault_split_key(key):
    return key[:32], key[32:64]


def _vault_mac(mac_key, salt, nonce, cipher):
    return hmac.new(mac_key, b"repo-dashboard-vault-v1" + salt + nonce + cipher, hashlib.sha256).hexdigest()


def _vault_encrypt_with_key(data, pkg, key, auth_cfg):
    enc_key, mac_key = _vault_split_key(key)
    salt = _auth_unb64(pkg["salt"])
    nonce = os.urandom(12)
    plain = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    cipher = _chacha_xor(enc_key, nonce, plain)
    return {
        "version": 1,
        "kdf": "PBKDF2-SHA256",
        "cipher": "CHACHA20-HMAC-SHA256",
        "iterations": int(pkg.get("iterations", 260000)),
        "salt": pkg["salt"],
        "nonce": _auth_b64(nonce),
        "data": _auth_b64(cipher),
        "mac": _vault_mac(mac_key, salt, nonce, cipher),
        "auth": {k: auth_cfg[k] for k in ("version", "salt", "password_hash", "iterations", "secret", "created_at") if k in auth_cfg},
    }


def _vault_decrypt_with_key(pkg, key):
    enc_key, mac_key = _vault_split_key(key)
    salt = _auth_unb64(pkg["salt"])
    nonce = _auth_unb64(pkg["nonce"])
    cipher = _auth_unb64(pkg["data"])
    expected = _vault_mac(mac_key, salt, nonce, cipher)
    if not hmac.compare_digest(str(pkg.get("mac", "")), expected):
        raise ValueError("vault mac mismatch")
    plain = _chacha_xor(enc_key, nonce, cipher)
    return json.loads(plain.decode("utf-8"))


def _initial_vault_data():
    token = {}
    try:
        if os.path.exists(GITHUB_TOKEN_PATH):
            with open(GITHUB_TOKEN_PATH, "r", encoding="utf-8") as f:
                token = json.load(f)
    except Exception:
        token = {}
    return {"config": _read_plain_config(), "github_token": token if isinstance(token, dict) else {}, "ssh_private_key": ""}


def _save_vault_new(password, data, auth_cfg=None):
    auth_cfg = auth_cfg or _new_auth_config(password)
    salt = os.urandom(16)
    pkg = {"salt": _auth_b64(salt), "iterations": 260000}
    key = _vault_derive(password, salt, pkg["iterations"])
    package = _vault_encrypt_with_key(data, pkg, key, auth_cfg)
    os.makedirs(os.path.dirname(VAULT_PATH), exist_ok=True)
    with open(VAULT_PATH, "w", encoding="utf-8") as f:
        json.dump(package, f, ensure_ascii=False, indent=2)
    with _vault_lock:
        _vault_cache["data"] = data
        _vault_cache["key"] = key
    _apply_unlocked_vault(data)
    return key


def _save_vault_cache():
    with _vault_lock:
        data = _vault_cache.get("data")
        key = _vault_cache.get("key")
    if data is None or key is None:
        return False
    pkg = _read_vault_package()
    if not pkg:
        return False
    auth_cfg = _vault_auth_from_package(pkg) or load_auth_config()
    package = _vault_encrypt_with_key(data, pkg, key, auth_cfg)
    os.makedirs(os.path.dirname(VAULT_PATH), exist_ok=True)
    with open(VAULT_PATH, "w", encoding="utf-8") as f:
        json.dump(package, f, ensure_ascii=False, indent=2)
    return True


def _unlock_vault_with_password(password):
    pkg = _read_vault_package()
    if not pkg:
        return None, None
    key = _vault_derive(password, pkg["salt"], int(pkg.get("iterations", 260000)))
    data = _vault_decrypt_with_key(pkg, key)
    with _vault_lock:
        _vault_cache["data"] = data
        _vault_cache["key"] = key
    _apply_unlocked_vault(data)
    return data, key


def _unlock_vault_with_key(key):
    pkg = _read_vault_package()
    if not pkg or not key:
        return False
    try:
        data = _vault_decrypt_with_key(pkg, key)
    except Exception:
        return False
    with _vault_lock:
        _vault_cache["data"] = data
        _vault_cache["key"] = key
    _apply_unlocked_vault(data)
    return True


def lock_vault():
    with _vault_lock:
        _vault_cache["data"] = None
        _vault_cache["key"] = None


def get_unlocked_vault_data():
    with _vault_lock:
        data = _vault_cache.get("data")
    return data if isinstance(data, dict) else None


def _installed_ssh_key_path():
    return os.path.join(os.path.expanduser("~"), ".ssh", "repo_dashboard_work_key")


def _apply_unlocked_vault(data):
    try:
        key_text = str((data or {}).get("ssh_private_key", "") or "")
        if "PRIVATE KEY" not in key_text:
            return
        ssh_dir = os.path.dirname(_installed_ssh_key_path())
        os.makedirs(ssh_dir, exist_ok=True)
        key_path = _installed_ssh_key_path()
        old = ""
        if os.path.exists(key_path):
            with open(key_path, "r", encoding="utf-8", errors="ignore") as f:
                old = f.read()
        if old != key_text:
            with open(key_path, "w", encoding="ascii", errors="ignore") as f:
                f.write(key_text.strip() + "\n")
        try:
            os.chmod(key_path, 0o600)
        except Exception:
            pass
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW
            try:
                subprocess.run(["icacls", key_path, "/inheritance:r", "/grant:r", f"{os.environ.get('USERNAME', '')}:(R)"], capture_output=True, timeout=10, creationflags=flags)
            except Exception:
                pass
        cfg = data.setdefault("config", default_config())
        cfg["ssh_key"] = key_path
        alias = str(cfg.get("ssh_host_alias") or "github-work").strip()
        ssh_config = os.path.join(ssh_dir, "config")
        block_start = f"# >>> repo-dashboard {alias}"
        block_end = f"# <<< repo-dashboard {alias}"
        block = f"{block_start}\nHost {alias}\n  HostName github.com\n  User git\n  IdentityFile ~/.ssh/{os.path.basename(key_path)}\n  IdentitiesOnly yes\n{block_end}\n"
        old_cfg = ""
        if os.path.exists(ssh_config):
            with open(ssh_config, "r", encoding="utf-8", errors="ignore") as f:
                old_cfg = f.read()
        import re
        pattern = rf"(?ms)^# >>> repo-dashboard {re.escape(alias)}.*?# <<< repo-dashboard {re.escape(alias)}\r?\n?"
        new_cfg = re.sub(pattern, "", old_cfg).rstrip()
        new_cfg = (new_cfg + "\n\n" if new_cfg else "") + block
        with open(ssh_config, "w", encoding="utf-8") as f:
            f.write(new_cfg)
    except Exception:
        pass


def _maybe_import_ssh_key(data):
    cfg = data.get("config") if isinstance(data, dict) else None
    if not isinstance(cfg, dict):
        return
    key_path = str(cfg.get("ssh_key", "") or "").strip()
    if not key_path or not os.path.isfile(key_path):
        return
    try:
        with open(key_path, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
        if "PRIVATE KEY" in text:
            data["ssh_private_key"] = text.strip() + "\n"
    except Exception:
        pass


def update_unlocked_vault_config(config):
    data = get_unlocked_vault_data()
    if data is None:
        return False
    data["config"] = config
    _maybe_import_ssh_key(data)
    _apply_unlocked_vault(data)
    return _save_vault_cache()


def _new_auth_config(password):
    salt = secrets.token_urlsafe(24)
    iterations = 260000
    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations
    ).hex()
    return {
        "version": 1,
        "enabled": True,
        "salt": salt,
        "password_hash": password_hash,
        "iterations": iterations,
        "secret": secrets.token_urlsafe(48),
        "created_at": int(time.time()),
    }


def load_auth_config():
    vault_auth = _vault_auth_from_package(_read_vault_package())
    if vault_auth:
        return vault_auth
    try:
        if os.path.exists(AUTH_CONFIG_PATH):
            with open(AUTH_CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if cfg.get("enabled") and cfg.get("salt") and cfg.get("password_hash") and cfg.get("secret"):
                return cfg
    except Exception:
        pass
    return {"enabled": False, "setup_required": True}


def save_auth_config(cfg):
    os.makedirs(os.path.dirname(AUTH_CONFIG_PATH), exist_ok=True)
    with open(AUTH_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def ensure_auth_from_env():
    password = os.environ.get("REPO_DASHBOARD_PASSWORD", "").strip()
    reset = os.environ.get("REPO_DASHBOARD_AUTH_RESET", "").strip() == "1"
    if password and (reset or not _vault_package_exists()):
        _save_vault_new(password, _initial_vault_data(), _new_auth_config(password))


def verify_auth_password(password, cfg):
    if not password or not cfg.get("enabled"):
        return False
    try:
        iterations = int(cfg.get("iterations", 260000))
        expected = cfg.get("password_hash", "")
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), str(cfg.get("salt", "")).encode("utf-8"), iterations
        ).hex()
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def make_auth_token(cfg, remember=False):
    return make_auth_token_with_key(cfg, remember, None)


def make_auth_token_with_key(cfg, remember=False, vault_key=None):
    max_age = AUTH_REMEMBER_SECONDS if remember else AUTH_SESSION_SECONDS
    expires = int(time.time()) + max_age
    payload = {"exp": expires, "nonce": secrets.token_urlsafe(18)}
    if vault_key:
        payload["vk"] = _auth_b64(vault_key)
    payload_text = _auth_b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(str(cfg.get("secret", "")).encode("utf-8"), payload_text.encode("ascii"), hashlib.sha256).hexdigest()
    token = payload_text + "." + sig
    return token, max_age


def decode_auth_token(token, cfg):
    if not token or not cfg.get("enabled"):
        return None
    try:
        payload_text, sig = token.split(".", 1)
        expected = hmac.new(str(cfg.get("secret", "")).encode("utf-8"), payload_text.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_auth_unb64(payload_text).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        try:
            raw = _auth_unb64(token).decode("utf-8")
            expires, nonce, sig = raw.split(":", 2)
            if int(expires) < int(time.time()):
                return None
            expected = hmac.new(str(cfg.get("secret", "")).encode("utf-8"), f"{expires}:{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()
            return {"exp": int(expires), "nonce": nonce} if hmac.compare_digest(sig, expected) else None
        except Exception:
            return None


def verify_auth_token(token, cfg):
    return decode_auth_token(token, cfg) is not None


def ensure_vault_unlocked_from_token(token, cfg):
    if not _vault_package_exists():
        return True
    if get_unlocked_vault_data() is not None:
        return True
    payload = decode_auth_token(token, cfg)
    if not payload or not payload.get("vk"):
        return False
    try:
        return _unlock_vault_with_key(_auth_unb64(payload["vk"]))
    except Exception:
        return False


def parse_cookie(header):
    cookies = {}
    for part in str(header or "").split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        cookies[key.strip()] = value.strip()
    return cookies


def auth_cookie_header(token, max_age):
    return f"{AUTH_COOKIE_NAME}={token}; Path=/; Max-Age={int(max_age)}; HttpOnly; SameSite=Lax"


def clear_auth_cookie_header():
    return f"{AUTH_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"


def dashboard_auth_status(cookie_header=""):
    cfg = load_auth_config()
    cookies = parse_cookie(cookie_header)
    token = cookies.get(AUTH_COOKIE_NAME, "")
    authenticated = verify_auth_token(token, cfg) and ensure_vault_unlocked_from_token(token, cfg)
    vault_loaded = get_unlocked_vault_data() is not None
    return {
        "enabled": bool(cfg.get("enabled")),
        "setup_required": bool(cfg.get("setup_required")),
        "authenticated": authenticated,
        "encrypted_config": _vault_package_exists(),
        "config_unlocked": vault_loaded,
        "remember_days": AUTH_REMEMBER_SECONDS // 86400,
    }


def _list_value(v):
    if not isinstance(v, list):
        return []
    return [str(x).strip() for x in v if str(x).strip()]


def normalize_config(raw):
    old = load_config()
    cfg = dict(old)
    raw = raw if isinstance(raw, dict) else {}
    for key in ("github_user", "ssh_key", "ssh_host_alias", "git_remote_protocol", "github_oauth_client_id"):
        cfg[key] = str(raw.get(key, cfg.get(key, "")) or "").strip()
    cfg["scan_roots"] = _list_value(raw.get("scan_roots", cfg.get("scan_roots", [])))
    cfg["repos"] = _list_value(raw.get("repos", cfg.get("repos", [])))
    cfg["exclude"] = _list_value(raw.get("exclude", cfg.get("exclude", [])))
    cfg["ignore_dirs"] = _list_value(raw.get("ignore_dirs", cfg.get("ignore_dirs", [])))
    cfg["ignore_extensions"] = _list_value(raw.get("ignore_extensions", cfg.get("ignore_extensions", [])))
    try:
        cfg["scan_depth"] = max(1, min(8, int(raw.get("scan_depth", cfg.get("scan_depth", 3)))))
    except Exception:
        cfg["scan_depth"] = 3
    if cfg.get("git_remote_protocol") not in ("ssh", "https"):
        cfg["git_remote_protocol"] = "ssh"
    return cfg


def clear_caches(clear_disk=False):
    with _cache_lock:
        _repo_cache["paths"] = None
        _repo_cache["ts"] = 0.0
        _summary_cache.clear()
    if clear_disk:
        save_summary_disk({})


def run_git(repo, args, timeout=20):
    cmd = ["git", "--no-optional-locks", "-C", repo, "-c", "core.quotepath=false"] + args
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=flags)
        return (p.returncode, p.stdout.decode("utf-8", errors="replace"), p.stderr.decode("utf-8", errors="replace"))
    except Exception as e:
        return -1, "", str(e)


def normalize_git_paths(repo, files):
    normalized = []
    for f in files:
        s = str(f)
        if os.path.exists(os.path.join(repo, s)):
            normalized.append(s)
            continue
        candidate = None
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            try:
                parts = shlex.split(s)
                if len(parts) == 1:
                    candidate = parts[0]
            except ValueError:
                candidate = s[1:-1]
        if candidate and os.path.exists(os.path.join(repo, candidate)):
            normalized.append(candidate)
        else:
            normalized.append(s)
    return normalized


def parse_status_porcelain_z(out):
    entries = []
    records = out.split("\0")
    i = 0
    while i < len(records):
        rec = records[i]
        i += 1
        if not rec or len(rec) < 4:
            continue
        x, y = rec[0], rec[1]
        file = rec[3:] if rec[2] == " " else rec[2:].lstrip()
        entries.append((x, y, file))
        if x in ("R", "C") or y in ("R", "C"):
            i += 1
    return entries


def log_operation(action, repo="", ok=True, detail=""):
    item = {
        "ts": int(time.time()),
        "action": action,
        "repo": repo,
        "ok": bool(ok),
        "detail": str(detail or "")[:1000],
    }
    try:
        os.makedirs(os.path.dirname(OP_LOG_PATH), exist_ok=True)
        with open(OP_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return item


def read_operations(limit=200):
    limit = max(1, min(int(limit or 200), 1000))
    if not os.path.exists(OP_LOG_PATH):
        return []
    rows = []
    try:
        with open(OP_LOG_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()[-limit:]
        for line in reversed(lines):
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    except Exception:
        return []
    return rows


def load_github_token():
    vault = get_unlocked_vault_data()
    if isinstance(vault, dict):
        token = vault.get("github_token")
        return token if isinstance(token, dict) else {}
    try:
        if os.path.exists(GITHUB_TOKEN_PATH):
            with open(GITHUB_TOKEN_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def save_github_token(data):
    vault = get_unlocked_vault_data()
    if isinstance(vault, dict):
        vault["github_token"] = data if isinstance(data, dict) else {}
        _save_vault_cache()
        return
    try:
        os.makedirs(os.path.dirname(GITHUB_TOKEN_PATH), exist_ok=True)
        with open(GITHUB_TOKEN_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def clear_github_token():
    vault = get_unlocked_vault_data()
    if isinstance(vault, dict):
        vault["github_token"] = {}
        _save_vault_cache()
    try:
        if os.path.exists(GITHUB_TOKEN_PATH):
            os.remove(GITHUB_TOKEN_PATH)
    except Exception:
        pass


def github_api_json(url, token=None, method="GET", data=None, timeout=15):
    headers = {
        "Accept": "application/json",
        "User-Agent": "repo-dashboard",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    payload = None
    if data is not None:
        payload = urllib.parse.urlencode(data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=payload, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def github_auth_status():
    token_data = load_github_token()
    token = token_data.get("access_token")
    if token:
        try:
            data = github_api_json("https://api.github.com/user", token=token, timeout=10)
            return {
                "available": True,
                "logged_in": True,
                "login": data.get("login", ""),
                "source": "web",
            }
        except Exception as e:
            return {"available": True, "logged_in": False, "source": "web", "error": str(e)[:300]}
    gh = shutil.which("gh")
    if gh:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            p = subprocess.run([gh, "auth", "status"], capture_output=True, timeout=10, creationflags=flags)
            text = (p.stdout or p.stderr).decode("utf-8", errors="replace")
            if p.returncode == 0:
                login = ""
                for line in text.splitlines():
                    if "Logged in to github.com account" in line:
                        login = line.split("account", 1)[1].strip().split()[0]
                        break
                return {"available": True, "logged_in": True, "login": login, "source": "gh"}
            return {"available": True, "logged_in": False, "source": "gh", "error": text.strip()[:300]}
        except Exception as e:
            return {"available": True, "logged_in": False, "source": "gh", "error": str(e)[:300]}
    return {"available": False, "logged_in": False, "error": "未找到 gh CLI，也没有网页登录 token"}


def start_github_device_flow(client_id):
    if not client_id:
        client_id = load_config().get("github_oauth_client_id", "")
    if not client_id:
        return {"ok": False, "error": "请先在设置里填写 GitHub OAuth Client ID"}
    try:
        data = github_api_json(
            "https://github.com/login/device/code",
            method="POST",
            data={"client_id": client_id, "scope": "repo read:user"},
            timeout=15,
        )
        if data.get("verification_uri"):
            try:
                webbrowser.open(data["verification_uri"])
            except Exception:
                pass
        data["ok"] = True
        return data
    except Exception as e:
        return {"ok": False, "error": str(e)[:500]}


def poll_github_device_flow(client_id, device_code):
    if not client_id or not device_code:
        return {"authorized": False, "error": "缺少 client_id 或 device_code"}
    try:
        data = github_api_json(
            "https://github.com/login/oauth/access_token",
            method="POST",
            data={
                "client_id": client_id,
                "device_code": device_code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
            timeout=15,
        )
        if data.get("access_token"):
            data["created_at"] = int(time.time())
            save_github_token(data)
            return {"authorized": True}
        return {"authorized": False, "error": data.get("error", "authorization_pending")}
    except Exception as e:
        return {"authorized": False, "error": str(e)[:500]}


def github_cli_login():
    gh = shutil.which("gh")
    if not gh:
        return {"ok": False, "error": "未找到 gh CLI"}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        p = subprocess.run([gh, "auth", "login", "--web"], capture_output=True, timeout=20, creationflags=flags)
        text = (p.stdout or p.stderr).decode("utf-8", errors="replace").strip()
        return {"ok": p.returncode == 0, "message": text[:500] or "已启动 gh 登录流程", "error": "" if p.returncode == 0 else text[:500]}
    except subprocess.TimeoutExpired:
        return {"ok": True, "message": "已启动 gh 登录流程，请按 GitHub CLI 提示完成授权"}
    except Exception as e:
        return {"ok": False, "error": str(e)[:500]}


def _walk(d, depth, found, ignore_dirs=None, is_root=False):
    if depth < 0:
        return
    try:
        entries = list(os.scandir(d))
    except Exception:
        return
    if any(e.name == ".git" for e in entries):
        found.add(os.path.normpath(d))

    # 合并默认跳过目录和用户配置的忽略目录
    skip_set = SKIP_DIRS.copy()
    if ignore_dirs:
        skip_set.update(ignore_dirs)

    for e in entries:
        if e.is_dir(follow_symlinks=False) and e.name not in skip_set and not e.name.startswith("."):
            _walk(e.path, depth - 1, found, ignore_dirs)


def scan_repos(force=False):
    with _cache_lock:
        if not force and _repo_cache["paths"] is not None and time.time() - _repo_cache["ts"] < 60:
            return _repo_cache["paths"]
    cfg = load_config()
    found = set()
    ignore_dirs = set(cfg.get("ignore_dirs", []))
    for root in cfg.get("scan_roots", []):
        if os.path.isdir(root):
            _walk(root, int(cfg.get("scan_depth", 3)), found, ignore_dirs, is_root=True)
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


def refresh_repo_summary(path, disk_cache=None, save_disk=True):
    norm = os.path.normpath(path)
    info = _repo_summary_uncached(path)
    repo_state = get_repo_state(norm)
    info["pinned"] = repo_state.get("pinned", False)
    info["hidden"] = repo_state.get("hidden", False)
    info["category"] = repo_state.get("category", "")
    ts = time.time()
    with _cache_lock:
        _summary_cache[norm] = (ts, info)
    if save_disk:
        disk = disk_cache if isinstance(disk_cache, dict) else load_summary_disk()
        disk[norm] = {"ts": str(ts), "summary": info}
        save_summary_disk(disk)
    return info


def repo_summary(path):
    norm = os.path.normpath(path)
    now = time.time()
    repo_state = get_repo_state(norm)
    with _cache_lock:
        hit = _summary_cache.get(norm)
        if hit and now - hit[0] < SUMMARY_TTL:
            hit[1]["pinned"] = repo_state.get("pinned", False)
            hit[1]["hidden"] = repo_state.get("hidden", False)
            hit[1]["category"] = repo_state.get("category", "")
            return hit[1]
    disk = load_summary_disk()
    if norm in disk:
        item = disk[norm]
        ts = float(item.get("ts") or 0) if isinstance(item, dict) else 0
        summary = item.get("summary") if isinstance(item, dict) else None
        if isinstance(summary, dict) and now - ts < SUMMARY_TTL:
            summary["pinned"] = repo_state.get("pinned", False)
            summary["hidden"] = repo_state.get("hidden", False)
            summary["category"] = repo_state.get("category", "")
            with _cache_lock:
                _summary_cache[norm] = (ts, summary)
            return summary
    return refresh_repo_summary(norm)


def repo_summaries(paths, force=False):
    now = time.time()
    disk = load_summary_disk()
    repo_state_all = load_repo_state().get("repos", {})
    results = [None] * len(paths)
    missing = []

    for idx, path in enumerate(paths):
        norm = os.path.normpath(path)
        repo_state = repo_state_all.get(norm, {})
        cached = None
        with _cache_lock:
            hit = _summary_cache.get(norm)
            if hit and not force and now - hit[0] < SUMMARY_TTL:
                cached = hit[1]
        if cached is None and not force and norm in disk:
            item = disk[norm]
            ts = float(item.get("ts") or 0) if isinstance(item, dict) else 0
            summary = item.get("summary") if isinstance(item, dict) else None
            if isinstance(summary, dict) and now - ts < SUMMARY_TTL:
                cached = summary
                with _cache_lock:
                    _summary_cache[norm] = (ts, cached)
        if cached is not None:
            cached["pinned"] = repo_state.get("pinned", False)
            cached["hidden"] = repo_state.get("hidden", False)
            cached["category"] = repo_state.get("category", "")
            results[idx] = cached
        else:
            missing.append((idx, norm))

    if missing:
        with ThreadPoolExecutor(max_workers=SUMMARY_WORKERS) as ex:
            computed = list(ex.map(lambda item: (item[0], item[1], _repo_summary_uncached(item[1])), missing))
        ts = time.time()
        for idx, norm, info in computed:
            repo_state = repo_state_all.get(norm, {})
            info["pinned"] = repo_state.get("pinned", False)
            info["hidden"] = repo_state.get("hidden", False)
            info["category"] = repo_state.get("category", "")
            results[idx] = info
            disk[norm] = {"ts": str(ts), "summary": info}
            with _cache_lock:
                _summary_cache[norm] = (ts, info)
        save_summary_disk(disk)

    return results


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
        "path": path, "name": os.path.basename(path), "local_name": os.path.basename(path), "branch": "?",
        "dirty": 0, "ahead": None, "behind": None, "last_commit": None,
        "remote": None, "github": None, "error": None,
        "pinned": False, "hidden": False, "category": "",
    }
    rc, out, err = run_git(path, ["status", "--porcelain=v1", "--branch"], timeout=8)
    if rc != 0:
        info["error"] = (err or "not a git repo").strip()[:200]
        return info
    lines = [line for line in out.splitlines() if line]
    if lines and lines[0].startswith("## "):
        head = lines[0][3:]
        branch_part = head.split("...", 1)[0].strip()
        if branch_part:
            info["branch"] = branch_part
        if "[" in head and "]" in head:
            meta = head.split("[", 1)[1].split("]", 1)[0]
            for part in meta.split(","):
                part = part.strip()
                bits = part.split()
                if len(bits) == 2 and bits[0] == "ahead":
                    try:
                        info["ahead"] = int(bits[1])
                    except ValueError:
                        pass
                elif len(bits) == 2 and bits[0] == "behind":
                    try:
                        info["behind"] = int(bits[1])
                    except ValueError:
                        pass
    info["dirty"] = sum(1 for line in lines[1:] if line.strip())

    rc, out, _ = run_git(path, ["log", "-1", "--format=%at\x01%s\x01%an"], timeout=8)
    if rc == 0 and "\x01" in out:
        ts, msg, author = out.strip().split("\x01", 2)
        try:
            info["last_commit"] = {"ts": int(ts), "msg": msg, "author": author}
        except ValueError:
            pass

    rc, out, _ = run_git(path, ["config", "--get", "remote.origin.url"], timeout=5)
    if rc == 0 and out.strip():
        info["remote"] = out.strip()
        info["github"] = _parse_github(out)
        if info["github"]:
            info["name"] = info["github"].split("/")[-1]

    # 风险评估
    risk_reasons = []
    if info["dirty"] > 0:
        risk_reasons.append(f"未提交改动 {info['dirty']} 个文件")
    if info["behind"] and info["behind"] > 0:
        risk_reasons.append(f"落后远端 {info['behind']} 个提交")
    if info["ahead"] and info["ahead"] > 10:
        risk_reasons.append(f"领先远端 {info['ahead']} 个提交未推送")

    if len(risk_reasons) >= 2 or (info["behind"] and info["behind"] > 5):
        info["risk_level"] = "high"
    elif len(risk_reasons) >= 1:
        info["risk_level"] = "medium"
    else:
        info["risk_level"] = "low"
    info["risk_reasons"] = risk_reasons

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
    files = normalize_git_paths(path, files)
    rc, out, err = run_git(path, ["add", "--"] + files, timeout=60)
    if rc != 0:
        return {"error": err.strip()[:500]}
    return {"ok": True}


def git_unstage(path, files):
    if not files:
        return {"error": "没有选择文件"}
    files = normalize_git_paths(path, files)
    rc, out, err = run_git(path, ["restore", "--staged", "--"] + files, timeout=60)
    if rc != 0:
        return {"error": err.strip()[:500]}
    return {"ok": True}


def git_commit(path, message, files, all_files=False):
    if not message or not message.strip():
        return {"error": "提交说明不能为空"}
    if all_files:
        rc, _, err = run_git(path, ["add", "-A"], timeout=60)
        if rc != 0:
            detail = "add -A 失败: " + err.strip()[:300]
            log_operation("commit", path, False, detail)
            return {"error": detail}
    elif files:
        files = normalize_git_paths(path, files)
        rc, _, err = run_git(path, ["add", "--"] + files, timeout=60)
        if rc != 0:
            return {"error": "add 失败: " + err.strip()[:300]}
    rc, out, _ = run_git(path, ["diff", "--cached", "--name-only"])
    if rc == 0 and not out.strip():
        return {"error": "暂存区为空, 请先勾选要提交的文件"}
    rc, out, err = run_git(path, ["commit", "-m", message], timeout=60)
    if rc != 0:
        detail = (err or out).strip()[:500]
        log_operation("commit", path, False, detail)
        return {"error": detail}
    with _cache_lock:
        _summary_cache.pop(path, None)
    repo = refresh_repo_summary(path)
    detail = out.strip()[:300]
    log_operation("commit", path, True, detail)
    return {"ok": True, "detail": detail, "repo": repo}


def git_push(path):
    rc, out, err = run_git(path, ["push"], timeout=120)
    if rc != 0:
        detail = (err or out).strip()[:500]
        log_operation("push", path, False, detail)
        return {"error": detail}
    with _cache_lock:
        _summary_cache.pop(path, None)
    repo = refresh_repo_summary(path)
    detail = (err or out).strip()[:300]
    log_operation("push", path, True, detail)
    return {"ok": True, "detail": detail, "repo": repo}


def publish_github_repo(path, repo_name, private=True):
    if not os.path.isdir(os.path.join(path, ".git")):
        return {"error": "当前目录还不是 Git 仓库"}

    rc, origin, _ = run_git(path, ["remote", "get-url", "origin"])
    if rc == 0 and origin.strip():
        return {"error": f"已经配置 origin: {origin.strip()}"}

    rc, status, err = run_git(path, ["status", "--porcelain=v1"])
    if rc != 0:
        return {"error": "读取 Git 状态失败: " + err.strip()[:300]}
    if status.strip():
        return {"error": "工作区还有未提交改动，请先提交后再发布到 GitHub"}

    if not repo_name or not str(repo_name).strip():
        repo_name = os.path.basename(path)
    repo_name = str(repo_name).strip()

    gh = shutil.which("gh")
    if not gh:
        return {"error": "未找到 gh CLI，无法创建 GitHub 仓库"}

    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    cmd = [gh, "repo", "create", repo_name, "--source", path, "--remote", "origin", "--push"]
    cmd.append("--private" if private else "--public")
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=180, creationflags=flags, cwd=path)
    except subprocess.TimeoutExpired:
        return {"error": "创建 GitHub 仓库并推送超时"}
    except Exception as e:
        return {"error": f"创建 GitHub 仓库失败: {e}"}

    if p.returncode != 0:
        detail = (p.stderr or p.stdout).decode("utf-8", errors="replace").strip()[:800]
        log_operation("github-publish", path, False, detail)
        return {"error": "创建 GitHub 仓库失败: " + detail}

    with _cache_lock:
        _summary_cache.pop(path, None)
    repo = refresh_repo_summary(path)
    rc, remote_url, _ = run_git(path, ["remote", "get-url", "origin"])
    github_url = remote_url.strip().replace(".git", "") if rc == 0 else ""
    if "github.com" in github_url and not github_url.startswith("http"):
        github_url = github_url.replace("git@github.com:", "https://github.com/")
    log_operation("github-publish", path, True, f"发布到 GitHub: {repo_name}")
    return {"ok": True, "repo": repo, "githubUrl": github_url, "detail": (p.stderr or p.stdout).decode("utf-8", errors="replace").strip()[:500]}


def safe_sync(paths):
    known = set(scan_repos())
    results = []
    pushed = skipped = failed = 0
    if not isinstance(paths, list):
        paths = []
    for raw in paths:
        repo = os.path.normpath(str(raw))
        name = os.path.basename(repo)
        if repo not in known:
            skipped += 1
            results.append({"repo": repo, "name": name, "status": "跳过", "detail": "未登记的仓库"})
            continue
        summary = refresh_repo_summary(repo)
        name = summary.get("name") or name
        reasons = []
        if summary.get("error"):
            reasons.append(summary["error"])
        if summary.get("dirty", 0) > 0:
            reasons.append(f"工作区有 {summary.get('dirty')} 个改动")
        if (summary.get("behind") or 0) > 0:
            reasons.append(f"落后远端 {summary.get('behind')}")
        if not summary.get("ahead"):
            reasons.append("没有领先提交")
        if reasons:
            skipped += 1
            detail = "；".join(reasons)
            results.append({"repo": repo, "name": name, "status": "跳过", "detail": detail})
            log_operation("safe-sync-skip", repo, True, detail)
            continue
        ret = git_push(repo)
        if ret.get("error"):
            failed += 1
            results.append({"repo": repo, "name": name, "status": "失败", "detail": ret["error"]})
        else:
            pushed += 1
            results.append({"repo": repo, "name": name, "status": "已推送", "detail": ret.get("detail", "")})
    log_operation("safe-sync", "", failed == 0, f"推送 {pushed}，跳过 {skipped}，失败 {failed}")
    return {"ok": failed == 0, "pushed": pushed, "skipped": skipped, "failed": failed, "results": results}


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
    rc, out, err = run_git(path, ["status", "--porcelain=v1", "-z", "--untracked-files=all"])
    if rc != 0:
        return {"error": err.strip()[:200]}
    staged, unstaged, untracked = [], [], []
    for x, y, f in parse_status_porcelain_z(out):
        if x == "?" and y == "?":
            untracked.append(f)
            continue
        if x not in (" ", "?"):
            staged.append({"status": x, "file": f})
        if y not in (" ", "?"):
            unstaged.append({"status": y, "file": f})
    return {"staged": staged, "unstaged": unstaged, "untracked": untracked, "patch": ""}


def worktree_diff(path):
    rc, patch_unstaged, _ = run_git(path, ["diff"], timeout=30)
    rc, patch_staged, _ = run_git(path, ["diff", "--cached"], timeout=30)
    patch = ""
    if patch_staged.strip():
        patch += patch_staged
    if patch_unstaged.strip():
        patch += ("\n" if patch else "") + patch_unstaged
    if len(patch) > 1_500_000:
        patch = patch[:1_500_000] + "\n... (diff 过大已截断)"
    return {"patch": patch}


def init_and_push_repo(path, repo_name, commit_msg, create_github):
    """初始化 Git 仓库并可选推送到 GitHub"""
    if not os.path.isdir(path):
        return {"error": "目录不存在"}

    # 检查是否已经是 git 仓库
    git_dir = os.path.join(path, ".git")
    already_initialized = os.path.exists(git_dir)

    try:
        # 1. Git init
        if not already_initialized:
            rc, out, err = run_git(path, ["init"])
            if rc != 0:
                return {"error": f"Git init 失败: {err}"}
            log_operation("git-init", path, True, "初始化 Git 仓库")

        # 2. 创建 .gitignore（如果不存在）
        gitignore_path = os.path.join(path, ".gitignore")
        if not os.path.exists(gitignore_path):
            gitignore_content = """# Build outputs
*.o
*.obj
*.exe
*.dll
*.so
*.dylib
*.a
*.lib
*.bin
*.hex
*.zip
*.7z
*.rar
*.tar
*.gz

# IDE
.vs/
.vscode/
.idea/
*.user
*.suo
*.sln.docstates

# Keil MDK
*.uvguix.*
*.uvoptx
*.bak
*.dep
*.crf
*.htm
*.lnp
*.map
*.axf
*.lst
Listings/
Objects/
DebugConfig/
RTE/

# Logs
*.log
*.tmp

# OS
.DS_Store
Thumbs.db
"""
            try:
                with open(gitignore_path, "w", encoding="utf-8") as f:
                    f.write(gitignore_content)
            except Exception:
                pass

        # 3. Git add & commit
        rc, _, err = run_git(path, ["add", "-A"], timeout=60)
        if rc != 0:
            return {"error": f"Git add 失败: {err}"}

        rc, out, err = run_git(path, ["commit", "-m", commit_msg], timeout=60)
        if rc != 0 and "nothing to commit" not in err.lower():
            return {"error": f"Git commit 失败: {err}"}

        # 获取提交 hash
        rc, commit_hash, _ = run_git(path, ["rev-parse", "--short", "HEAD"])
        commit_hash = commit_hash.strip() if rc == 0 else "unknown"

        result = {
            "ok": True,
            "path": path,
            "commit": commit_hash,
            "initialized": not already_initialized
        }

        # 4. 创建 GitHub 仓库并推送
        if create_github:
            gh = shutil.which("gh")
            if not gh:
                return {"error": "未找到 gh CLI，无法创建 GitHub 仓库"}

            # 使用目录名或指定的仓库名
            if not repo_name:
                repo_name = os.path.basename(path)

            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

            # 创建私有仓库
            cmd = [gh, "repo", "create", repo_name, "--private", "--source", path, "--push"]
            try:
                p = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=flags, cwd=path)
                if p.returncode != 0:
                    err_msg = (p.stderr or p.stdout).decode("utf-8", errors="replace").strip()
                    return {"error": f"创建 GitHub 仓库失败: {err_msg}"}

                # 获取 GitHub URL
                rc, remote_url, _ = run_git(path, ["remote", "get-url", "origin"])
                if rc == 0 and remote_url.strip():
                    github_url = remote_url.strip().replace(".git", "")
                    if "github.com" in github_url and not github_url.startswith("http"):
                        # 转换 SSH URL 为 HTTPS URL
                        github_url = github_url.replace("git@github.com:", "https://github.com/")
                    result["githubUrl"] = github_url

                log_operation("github-create", path, True, f"创建 GitHub 仓库: {repo_name}")
            except subprocess.TimeoutExpired:
                return {"error": "创建 GitHub 仓库超时"}
            except Exception as e:
                return {"error": f"创建 GitHub 仓库失败: {str(e)}"}

        log_operation("init-repo", path, True, f"初始化仓库: {commit_msg}")
        return result

    except Exception as e:
        return {"error": f"初始化失败: {str(e)}"}


def export_repo_version(path, commit, format_type, export_path):
    """导出仓库的某个版本到指定目录"""
    if not is_known_repo(path):
        return {"error": "未登记的仓库"}

    if not os.path.isdir(export_path):
        return {"error": "导出目录不存在"}

    repo_name = os.path.basename(path)
    commit_short = commit[:7] if commit != "HEAD" else "HEAD"
    timestamp = time.strftime("%Y%m%d_%H%M%S")

    # 构建文件名
    if format_type == "tar.gz":
        filename = f"{repo_name}_{commit_short}_{timestamp}.tar.gz"
        format_arg = "tar.gz"
    else:
        filename = f"{repo_name}_{commit_short}_{timestamp}.zip"
        format_arg = "zip"

    output_file = os.path.join(export_path, filename)

    # 使用 git archive 导出
    args = ["archive", "--format=" + format_arg, "--prefix=" + repo_name + "/", "-o", output_file, commit]
    rc, out, err = run_git(path, args, timeout=120)

    if rc != 0:
        return {"error": f"导出失败: {err.strip()[:500]}"}

    if not os.path.exists(output_file):
        return {"error": "导出文件未生成"}

    # 获取文件大小
    size_bytes = os.path.getsize(output_file)
    if size_bytes < 1024:
        size_str = f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        size_str = f"{size_bytes / 1024:.1f} KB"
    else:
        size_str = f"{size_bytes / (1024 * 1024):.1f} MB"

    log_operation("export-version", path, True, f"导出 {commit_short} 到 {output_file}")

    return {
        "ok": True,
        "filename": output_file,
        "size": size_str,
        "commit": commit_short
    }


def open_in_explorer(path):
    if os.name == "nt":
        subprocess.Popen(["explorer", path])
        return True
    return False


def select_folder():
    """使用 Windows 文件对话框选择文件夹"""
    if os.name == "nt":
        try:
            # 使用 PowerShell 调用文件夹选择对话框
            script = '''
Add-Type -AssemblyName System.Windows.Forms
$folder = New-Object System.Windows.Forms.FolderBrowserDialog
$folder.Description = "选择文件夹"
$folder.ShowNewFolderButton = $false
if ($folder.ShowDialog() -eq "OK") {
    Write-Output $folder.SelectedPath
}
'''
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            result = subprocess.run(
                ["powershell", "-Command", script],
                capture_output=True,
                timeout=60,
                creationflags=flags
            )
            path = result.stdout.decode("utf-8", errors="replace").strip()
            if path and os.path.isdir(path):
                return {"ok": True, "path": path}
            return {"ok": False, "error": "未选择文件夹或路径无效"}
        except Exception as e:
            return {"ok": False, "error": str(e)[:500]}
    return {"ok": False, "error": "仅支持 Windows 系统"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if headers:
            for key, value in headers.items():
                self.send_header(key, value)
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

    def _cookie_header(self):
        return self.headers.get("Cookie", "")

    def _is_authenticated(self):
        cfg = load_auth_config()
        cookies = parse_cookie(self._cookie_header())
        token = cookies.get(AUTH_COOKIE_NAME, "")
        return verify_auth_token(token, cfg) and ensure_vault_unlocked_from_token(token, cfg)

    def _require_auth(self, path):
        if path.startswith("/api/auth/"):
            return True
        if not path.startswith("/api/"):
            return True
        if self._is_authenticated():
            return True
        status = dashboard_auth_status(self._cookie_header())
        self._send(401, {
            "error": "需要先登录 Repo Dashboard",
            "auth_required": True,
            "setup_required": status.get("setup_required", False),
            "authenticated": False,
        })
        return False

    def do_GET(self):
        path, params = self._query()
        try:
            if path == "/api/auth/status":
                self._send(200, dashboard_auth_status(self._cookie_header()))
                return
            if path.startswith("/api/") and not self._require_auth(path):
                return
            if path == "/" or path == "/index.html":
                with open(os.path.join(FRONTEND_DIR, "index.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            elif path == "/api/repos":
                repo = params.get("path", "")
                if repo:
                    repo = self._repo_param(params)
                    if repo:
                        self._send(200, {"repos": [refresh_repo_summary(repo)], "scan_roots": []})
                    return
                force = params.get("refresh") == "1"
                paths = scan_repos(force=force)
                summaries = repo_summaries(paths, force=force)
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
            elif path == "/api/worktree-diff":
                repo = self._repo_param(params)
                if repo:
                    self._send(200, worktree_diff(repo))
            elif path == "/api/config":
                self._send(200, {"config": load_config()})
            elif path == "/api/github-auth":
                self._send(200, github_auth_status())
            elif path == "/api/github-device-start":
                self._send(200, start_github_device_flow(params.get("client_id", "")))
            elif path == "/api/github-device-poll":
                self._send(200, poll_github_device_flow(params.get("client_id", ""), params.get("device_code", "")))
            elif path == "/api/github":
                user = params.get("user") or load_config().get("github_user", "")
                if not user:
                    self._err(400, "未配置 github_user")
                else:
                    self._send(200, github_repos(user))
            elif path == "/api/batch-status":
                paths = scan_repos()
                summaries = repo_summaries(paths)
                self._send(200, {"repos": summaries})
            elif path == "/api/repo-state":
                repo = self._repo_param(params)
                if repo:
                    state = get_repo_state(repo)
                    self._send(200, {"repo": repo, "state": state})
            elif path == "/api/ops":
                limit = int(params.get("limit", 200))
                self._send(200, {"logs": read_operations(limit)})
            elif path == "/api/select-folder":
                self._send(200, select_folder())
            else:
                self._err(404, "not found")
        except Exception as e:
            self._err(500, f"{type(e).__name__}: {e}")

    def do_POST(self):
        path, params = self._query()
        try:
            if path == "/api/auth/setup":
                cfg = load_auth_config()
                if cfg.get("enabled") or _vault_package_exists():
                    self._err(403, "加密配置库已存在")
                    return
                body = self._read_json()
                password = str(body.get("password", "")).strip()
                if len(password) < 6:
                    self._err(400, "密码至少 6 位")
                    return
                cfg = _new_auth_config(password)
                key = _save_vault_new(password, _initial_vault_data(), cfg)
                token, max_age = make_auth_token_with_key(cfg, bool(body.get("remember", True)), key)
                self._send(200, {"ok": True, "authenticated": True}, headers={"Set-Cookie": auth_cookie_header(token, max_age)})
            elif path == "/api/auth/login":
                body = self._read_json()
                cfg = load_auth_config()
                if not cfg.get("enabled"):
                    self._err(409, "需要先设置登录密码")
                    return
                password = str(body.get("password", "")).strip()
                if not verify_auth_password(password, cfg):
                    self._err(401, "密码错误")
                    return
                if _vault_package_exists():
                    data, key = _unlock_vault_with_password(password)
                else:
                    key = _save_vault_new(password, _initial_vault_data(), cfg)
                token, max_age = make_auth_token_with_key(cfg, bool(body.get("remember", True)), key)
                self._send(200, {"ok": True, "authenticated": True}, headers={"Set-Cookie": auth_cookie_header(token, max_age)})
            elif path == "/api/auth/logout":
                lock_vault()
                self._send(200, {"ok": True}, headers={"Set-Cookie": clear_auth_cookie_header()})
            elif path.startswith("/api/") and not self._require_auth(path):
                return
            elif path == "/api/open":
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
            elif path == "/api/config":
                body = self._read_json()
                cfg = normalize_config(body.get("config", body))
                save_config(cfg)
                clear_caches(clear_disk=True)
                log_operation("config-save", "", True, "配置已保存")
                self._send(200, {"ok": True, "config": cfg})
            elif path == "/api/safe-sync":
                body = self._read_json()
                self._send(200, safe_sync(body.get("paths", [])))
            elif path == "/api/publish-github":
                body = self._read_json()
                repo = self._repo_param({"path": body.get("path", "")})
                if not repo:
                    return
                self._send(200, publish_github_repo(repo, body.get("repoName", ""), private=bool(body.get("private", True))))
            elif path == "/api/github-auth-login":
                self._send(200, github_cli_login())
            elif path == "/api/github-device-logout":
                clear_github_token()
                self._send(200, {"ok": True})
            elif path == "/api/export-version":
                body = self._read_json()
                repo = self._repo_param({"path": body.get("path", "")})
                if not repo:
                    return
                commit = body.get("commit", "HEAD")
                format_type = body.get("format", "zip")
                export_path = body.get("exportPath", "")
                if not export_path:
                    self._err(400, "缺少 exportPath 参数")
                    return
                result = export_repo_version(repo, commit, format_type, export_path)
                self._send(200, result)
            elif path == "/api/init-repo":
                body = self._read_json()
                repo_path = body.get("path", "")
                repo_name = body.get("repoName", "")
                commit_msg = body.get("commitMsg", "init: 项目初始化")
                create_github = body.get("createGithub", False)
                if not repo_path:
                    self._err(400, "缺少 path 参数")
                    return
                result = init_and_push_repo(repo_path, repo_name, commit_msg, create_github)
                self._send(200, result)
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
                    self._send(200, git_commit(repo, body.get("message", ""), files, all_files=bool(body.get("all"))))
                else:
                    self._send(200, git_push(repo))
            else:
                self._err(404, "not found")
        except Exception as e:
            self._err(500, f"{type(e).__name__}: {e}")


def run(open_browser=True):
    ensure_auth_from_env()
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
