# launcher.py
# -*- coding: utf-8 -*-
import os, sys, socket, time, webbrowser, threading, datetime, traceback
from pathlib import Path

# ---------------------- пути и логи ----------------------
APP_DIR = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "GeoNearest"
LOG_DIR = APP_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LAUNCHER_LOG = LOG_DIR / "launcher.log"

def _log(msg: str):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}\n"
    try:
        with LAUNCHER_LOG.open("a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass
    # опционально выводим в консоль (полезно при debug)
    try:
        print(line, end="")
    except Exception:
        pass

# ------------------ env / .env работа -------------------
def try_load_local_env():
    env_path = APP_DIR / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
        _log(f"ENV loaded from {env_path}")
    else:
        _log(f"No .env at {env_path} (first run likely)")

def _clipboard_text(root):
    try:
        return root.clipboard_get().strip()
    except Exception:
        return ""

def _center_window(root, w=480, h=200):
    try:
        root.update_idletasks()
        sw = root.winfo_screenwidth(); sh = root.winfo_screenheight()
        x = int((sw - w) / 2); y = int((sh - h) / 2)
        root.geometry(f"{w}x{h}+{x}+{y}")
    except Exception:
        pass

def ask_api_key_if_needed():
    key = os.getenv("RAPIDAPI_KEY")
    if key:
        _log("RAPIDAPI_KEY found in ENV")
        return key
    _log("RAPIDAPI_KEY missing, asking user...")

    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk(); root.title("GeoNearest — API ключ"); root.resizable(False, False)
        frm = tk.Frame(root, padx=16, pady=14); frm.pack(fill="both", expand=True)
        tk.Label(
            frm,
            text=("Для работы нужен RAPIDAPI_KEY (сервис GeoDB на RapidAPI).\n"
                  "Вставьте ключ из буфера или введите вручную."),
            justify="left",
        ).pack(anchor="w")

        var = tk.StringVar()
        clip = _clipboard_text(root)
        if clip: var.set(clip)

        ent = tk.Entry(frm, textvariable=var, show="*", width=50); ent.pack(fill="x", pady=(8, 4))

        menu = tk.Menu(ent, tearoff=0)
        def paste_from_clip():
            txt = _clipboard_text(root)
            if txt:
                ent.delete(0, "end"); ent.insert(0, txt)
        menu.add_command(label="Вставить", command=paste_from_clip)
        ent.bind("<Button-3>", lambda e: (menu.tk_popup(e.x_root, e.y_root), menu.grab_release()))
        ent.bind("<Control-v>", lambda e: paste_from_clip())

        show_var = tk.BooleanVar(value=False)
        def toggle_show(): ent.config(show="" if show_var.get() else "*")
        row = tk.Frame(frm); row.pack(fill="x", pady=(6, 0))
        tk.Checkbutton(row, text="Показать", variable=show_var, command=toggle_show).pack(side="left")
        tk.Button(row, text="Вставить из буфера", command=paste_from_clip).pack(side="left", padx=(10, 0))

        actions = tk.Frame(frm); actions.pack(fill="x", pady=(10, 0))
        result = {"ok": False, "key": None}
        def on_ok():
            val = var.get().strip()
            if not val:
                messagebox.showerror("GeoNearest", "Ключ пуст. Вставьте из буфера или введите вручную."); return
            result["ok"] = True; result["key"] = val; root.destroy()
        def on_cancel():
            result["ok"] = False; root.destroy()
        tk.Button(actions, text="OK", width=10, command=on_ok).pack(side="right")
        tk.Button(actions, text="Отмена", width=10, command=on_cancel).pack(side="right", padx=(0, 8))

        _center_window(root, 520, 210); ent.focus_set(); root.mainloop()
        if not result["ok"] or not result["key"]:
            _log("User cancelled API key dialog")
            sys.exit(1)
        key = result["key"]
        _log("API key entered via dialog")
    except Exception as e:
        _log("Tkinter dialog failed, falling back to console input")
        _log(str(e))
        key = input("Введите или вставьте RAPIDAPI_KEY и нажмите Enter: ").strip()
        if not key:
            sys.exit(1)

    APP_DIR.mkdir(parents=True, exist_ok=True)
    (APP_DIR / ".env").write_text(f"RAPIDAPI_KEY={key}\n", encoding="utf-8")
    os.environ["RAPIDAPI_KEY"] = key
    _log(f"API key saved to {APP_DIR / '.env'}")
    return key

# ----------------------- сеть/порты -----------------------
def find_free_port(preferred=8501, attempts=10) -> int:
    port = preferred
    for _ in range(attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                _log(f"Port {port} looks free")
                return port
            except OSError:
                _log(f"Port {port} busy, trying next")
                port += 1
    _log(f"No free port in range {preferred}..{port}")
    return preferred

def wait_for_listen(port: int, timeout_sec: int = 90) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                _log(f"Service is listening on 127.0.0.1:{port}")
                return True
        except OSError:
            time.sleep(0.3)
    _log(f"Timeout: service did not start on 127.0.0.1:{port} within {timeout_sec}s")
    return False

# -------------- выключаем онбординг Streamlit --------------
def ensure_streamlit_first_run_quiet():
    """
    Выключает онбординг Streamlit (вопрос про Email) и телеметрию
    через заранее созданные credentials.toml / config.toml.
    """
    appdata = os.getenv("APPDATA", "")
    cfg_dir = Path(appdata) / "streamlit" if appdata else Path.home() / ".streamlit"
    try:
        cfg_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        cfg_dir = Path.home() / ".streamlit"
        cfg_dir.mkdir(parents=True, exist_ok=True)

    creds = cfg_dir / "credentials.toml"
    if not creds.exists():
        creds.write_text('[general]\nemail = ""\n', encoding="utf-8")

    config = cfg_dir / "config.toml"
    if not config.exists():
        config.write_text('[browser]\ngatherUsageStats = false\n', encoding="utf-8")

    _log(f"Streamlit config prepared at {cfg_dir}")

# -------------- открываем браузер, когда порт готов --------------
def open_browser_when_ready(port: int, timeout_sec: int = 90):
    """
    Фоновая задача: ждём, пока сервер начнёт слушать порт, затем открываем браузер.
    """
    if wait_for_listen(port, timeout_sec=timeout_sec):
        url = f"http://127.0.0.1:{port}"
        _log(f"Opening browser: {url}")
        try:
            webbrowser.open_new(url)
        except Exception as e:
            _log(f"webbrowser.open failed: {e}")
    else:
        _log(f"Server didn't start listening on 127.0.0.1:{port} in {timeout_sec}s (no browser)")

# -------------- запускаем Streamlit в ГЛАВНОМ потоке --------------
def run_streamlit_in_main(app_path: str, port: int, streamlit_log: Path):
    """
    Запускает Streamlit в ГЛАВНОМ потоке (так корректно работают signal handlers).
    stdout/stderr → streamlit_log. devMode выключен, режим headless.
    """
    from streamlit.web import cli as stcli
    import contextlib

    os.environ["STREAMLIT_GLOBAL_DEVELOPMENT_MODE"] = "false"

    argv = [
        "streamlit", "run", app_path,
        "--global.developmentMode", "false",
        "--server.address", "127.0.0.1",
        "--server.port", str(port),
        "--browser.gatherUsageStats", "false",
        "--server.headless", "true",
    ]
    _log(f"Starting Streamlit (MAIN thread) with argv: {' '.join(argv)}")
    _log(f"ENV STREAMLIT_GLOBAL_DEVELOPMENT_MODE={os.environ.get('STREAMLIT_GLOBAL_DEVELOPMENT_MODE')}")

    with streamlit_log.open("a", encoding="utf-8", buffering=1) as f, \
         contextlib.redirect_stdout(f), \
         contextlib.redirect_stderr(f):
        try:
            sys.argv = argv
            stcli.main()
        except SystemExit as e:
            _log(f"Streamlit exited with SystemExit: {e}")
        except Exception:
            _log("Unhandled exception in Streamlit MAIN thread:\n" + traceback.format_exc())

# --------------------------- main ---------------------------
if __name__ == "__main__":
    _log("=== GeoNearest launcher start ===")
    try_load_local_env()
    ask_api_key_if_needed()
    ensure_streamlit_first_run_quiet()

    base_dir = Path(getattr(sys, "_MEIPASS", os.path.dirname(__file__)))
    app_py = Path(base_dir) / "app.py"
    _log(f"Base dir: {base_dir}")
    _log(f"App path: {app_py}")

    if not app_py.exists():
        msg = "Не найден app.py рядом с GeoNearest.exe"
        _log(msg)
        try:
            import tkinter.messagebox as mb
            mb.showerror("GeoNearest", msg)
        except Exception:
            pass
        sys.exit(2)

    port = find_free_port(8501, 10)

    # отдельный лог для Streamlit
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    STREAMLIT_LOG = LOG_DIR / f"streamlit-{stamp}.log"
    _log(f"Streamlit log: {STREAMLIT_LOG}")

    # фоновая нитка, которая откроет браузер, когда порт будет слушаться
    opener = threading.Thread(target=open_browser_when_ready, args=(port, 90), name="browser-opener", daemon=True)
    opener.start()

    # запускаем Streamlit В ГЛАВНОМ потоке (фиксирует проблему signal в thread)
    run_streamlit_in_main(str(app_py), port, STREAMLIT_LOG)

    # сервер завершился — аккуратно завершаем «опенер»
    try:
        opener.join(timeout=1.0)
    except Exception:
        pass
