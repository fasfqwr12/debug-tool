import builtins
import importlib.machinery
import importlib.util
import importlib
import os
import socket
import sys
import threading
import traceback
from time import strftime


def get_base_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


BASE_DIR = get_base_dir()
INTERNAL_DIR = os.path.join(BASE_DIR, "_internal")
EXTRACTED_DIR = os.path.join(os.path.dirname(BASE_DIR), "激光诊断工具.exe_extracted")
EXTRACTED_APP = os.path.join(EXTRACTED_DIR, "app.pyc")
LOG_FILE = os.path.join(BASE_DIR, "launcher_fix.log")
SERVER_HOST = "127.0.0.1"
SERVER_PORT = 5000
SERVER_URL = f"http://{SERVER_HOST}:{SERVER_PORT}"
SERVER_READY = False


def log(msg: str) -> None:
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"[{strftime('%H:%M:%S')}] {msg}\n")


def log_env() -> None:
    log(f"cwd={os.getcwd()}")
    log(f"argv={sys.argv}")
    log(f"python executable before patch={sys.executable}")
    log(f"python version={sys.version}")
    log(f"BASE_DIR exists={os.path.isdir(BASE_DIR)} path={BASE_DIR}")
    log(f"INTERNAL_DIR exists={os.path.isdir(INTERNAL_DIR)} path={INTERNAL_DIR}")
    log(f"EXTRACTED_DIR exists={os.path.isdir(EXTRACTED_DIR)} path={EXTRACTED_DIR}")
    log(f"EXTRACTED_APP exists={os.path.exists(EXTRACTED_APP)} path={EXTRACTED_APP}")
    log(f"portable python exists={os.path.exists(os.path.join(INTERNAL_DIR, 'python.exe'))}")


def choose_server_port(host: str = SERVER_HOST, preferred: int = 5000) -> int:
    env_port = os.environ.get("LASER_DIAG_PORT", "").strip()
    candidates = []
    if env_port.isdigit():
        candidates.append(int(env_port))
    candidates.extend(range(preferred, preferred + 51))

    seen = set()
    for port in candidates:
        if port in seen:
            continue
        seen.add(port)
        try:
            log(f"checking port {host}:{port}")
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((host, port))
            log(f"port selected {host}:{port}")
            return port
        except OSError as e:
            log(f"port unavailable {host}:{port}: {e}")

    raise RuntimeError(f"No available local port found from {preferred} to {preferred + 50}")


def redirect_url(url):
    if isinstance(url, str) and "127.0.0.1:5000" in url:
        return url.replace("127.0.0.1:5000", f"{SERVER_HOST}:{SERVER_PORT}")
    return url


def prepare_paths() -> None:
    candidates = [
        INTERNAL_DIR,
        os.path.join(INTERNAL_DIR, "base_library.zip"),
        os.path.join(INTERNAL_DIR, "pywin32_system32"),
    ]
    log(f"initial sys.path={sys.path}")
    for path in reversed(candidates):
        if os.path.exists(path):
            if path in sys.path:
                sys.path.remove(path)
            sys.path.insert(0, path)
            log(f"sys.path += {path}")
        else:
            log(f"sys.path skipped missing: {path}")
    log(f"prepared sys.path={sys.path[:12]}")
    if hasattr(os, "add_dll_directory"):
        for path in [INTERNAL_DIR, os.path.join(INTERNAL_DIR, "pywin32_system32")]:
            if os.path.exists(path):
                try:
                    os.add_dll_directory(path)
                    log(f"dll path += {path}")
                except Exception as e:
                    log(f"dll path failed: {path}: {e}")


def patch_runtime() -> None:
    global SERVER_PORT, SERVER_URL, SERVER_READY

    SERVER_PORT = choose_server_port()
    SERVER_URL = f"http://{SERVER_HOST}:{SERVER_PORT}"
    log(f"selected server url: {SERVER_URL}")

    def thread_hook(args):
        log(f"THREAD EXCEPTION: {args.thread.name}: {args.exc_type.__name__}: {args.exc_value}")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback, file=f)

    threading.excepthook = thread_hook
    builtins.input = lambda prompt="": (log(f"input prompt: {prompt}"), "")[1]

    flask = importlib.import_module("flask")
    flask_socketio = importlib.import_module("flask_socketio")
    time_module = importlib.import_module("time")
    urllib_request = importlib.import_module("urllib.request")
    webbrowser = importlib.import_module("webbrowser")
    log(f"flask from={getattr(flask, '__file__', None)}")
    log(f"flask_socketio from={getattr(flask_socketio, '__file__', None)}")

    original_time = time_module.time
    launch_time = original_time()

    def patched_time():
        if SERVER_READY:
            return original_time()
        elapsed = original_time() - launch_time
        if elapsed < 90:
            return launch_time + elapsed / 18
        return original_time()

    time_module.time = patched_time
    log("patched time.time for slow first startup: app 5s timeout ~= 90s wall time")

    sys.frozen = True
    sys.executable = os.path.join(BASE_DIR, "激光诊断工具.exe")
    sys._MEIPASS = INTERNAL_DIR
    log(f"sys.executable = {sys.executable}")

    original_flask_init = flask.Flask.__init__

    def patched_flask_init(self, import_name, *args, **kwargs):
        kwargs.setdefault("template_folder", os.path.join(INTERNAL_DIR, "templates"))
        if os.path.isdir(os.path.join(BASE_DIR, "static")):
            kwargs.setdefault("static_folder", os.path.join(BASE_DIR, "static"))
        else:
            kwargs.setdefault("static_folder", os.path.join(INTERNAL_DIR, "static"))
        log(
            "patched Flask.__init__ "
            f"template_folder={kwargs.get('template_folder')} "
            f"static_folder={kwargs.get('static_folder')}"
        )
        return original_flask_init(self, import_name, *args, **kwargs)

    flask.Flask.__init__ = patched_flask_init

    original_run = flask_socketio.SocketIO.run

    def patched_run(self, app, *args, **kwargs):
        original_host = kwargs.get("host")
        original_port = kwargs.get("port")
        if original_host in (None, SERVER_HOST, "localhost"):
            kwargs["host"] = SERVER_HOST
        if original_port in (None, 5000):
            kwargs["port"] = SERVER_PORT
        kwargs.setdefault("allow_unsafe_werkzeug", True)
        log(
            "patched SocketIO.run "
            f"original_host={original_host} original_port={original_port} final_kwargs={kwargs}"
        )
        return original_run(self, app, *args, **kwargs)

    flask_socketio.SocketIO.run = patched_run

    original_urlopen = urllib_request.urlopen

    def patched_urlopen(url, *args, **kwargs):
        global SERVER_READY

        redirected = redirect_url(url)
        if redirected != url:
            log(f"redirect urlopen: {url} -> {redirected}")
        response = original_urlopen(redirected, *args, **kwargs)
        if isinstance(redirected, str) and redirected.startswith(f"http://{SERVER_HOST}:"):
            SERVER_READY = True
            time_module.time = original_time
            log(f"server responded at {redirected}; restored time.time")
        return response

    urllib_request.urlopen = patched_urlopen

    original_browser_open = webbrowser.open

    def patched_browser_open(url, *args, **kwargs):
        redirected = redirect_url(url)
        if redirected != url:
            log(f"redirect browser: {url} -> {redirected}")
        return original_browser_open(redirected, *args, **kwargs)

    webbrowser.open = patched_browser_open

    try:
        webview = importlib.import_module("webview")
        log(f"webview from={getattr(webview, '__file__', None)}")
        original_create_window = webview.create_window

        def patched_create_window(*args, **kwargs):
            if "url" in kwargs:
                original_url = kwargs["url"]
                kwargs["url"] = redirect_url(original_url)
                if kwargs["url"] != original_url:
                    log(f"redirect webview: {original_url} -> {kwargs['url']}")
            elif len(args) >= 2:
                args = list(args)
                original_url = args[1]
                args[1] = redirect_url(original_url)
                if args[1] != original_url:
                    log(f"redirect webview: {original_url} -> {args[1]}")
                args = tuple(args)
            return original_create_window(*args, **kwargs)

        webview.create_window = patched_create_window
    except Exception as e:
        log(f"webview patch skipped: {e}")

    log("patched flask and flask_socketio runtime")


def launch() -> None:
    log("=== launcher start ===")
    log_env()
    prepare_paths()
    patch_runtime()

    loader = importlib.machinery.SourcelessFileLoader("__main__", EXTRACTED_APP)
    spec = importlib.util.spec_from_loader("__main__", loader)
    module = importlib.util.module_from_spec(spec)
    log("about to exec app.pyc")
    loader.exec_module(module)
    log("app.pyc exec finished")


if __name__ == "__main__":
    try:
        launch()
    except SystemExit as e:
        log(f"SYSTEM EXIT: {e}")
    except Exception as e:
        log(f"MAIN EXCEPTION: {type(e).__name__}: {e}")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            traceback.print_exc(file=f)
