"""Десктоп-режим: тот же веб-интерфейс в нативном окне через pywebview (GTK/WebKit на Linux,
WebView2 на Windows, WKWebView на macOS). Сервер поднимается в фоновом потоке на свободном порту."""
from __future__ import annotations

import socket
import threading
import time
import urllib.request


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_APP_BROWSERS = ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "brave", "brave-browser",
                 "microsoft-edge", "vivaldi", "thorium"]


def _start_server(files: list[str], port: int):
    import uvicorn
    from .web.server import create_app
    server = uvicorn.Server(uvicorn.Config(create_app(files), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(50):  # ждём, пока сервер поднимется
        try:
            urllib.request.urlopen(url + "/api/files", timeout=0.2)
            break
        except Exception:
            time.sleep(0.1)
    return server, url


def _run_app_mode(url: str) -> bool:
    """Запасной вариант без pywebview: Chromium-подобный браузер в режиме --app (окно без адресной строки)."""
    import shutil
    import subprocess
    for name in _APP_BROWSERS:
        exe = shutil.which(name)
        if exe:
            print(f"pywebview недоступен — открываю {name} в режиме приложения")
            subprocess.run([exe, f"--app={url}", "--window-size=1380,880", "--class=LogSight"])
            return True
    return False


def run_desktop(files: list[str], port: int = 0) -> None:
    port = port or _free_port()
    server, url = _start_server(files, port)
    try:
        import webview
        webview.create_window  # noqa — проверяем, что это именно pywebview
        has_webview = True
    except Exception:
        has_webview = False
    if not has_webview:
        if not _run_app_mode(url):
            import webbrowser
            print("Ни pywebview, ни Chromium не найдены — открываю обычный браузер. "
                  "Для нативного окна: pip install 'logsight[desktop]' (и PyGObject/Qt в системе)")
            webbrowser.open(url)
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                pass
        server.should_exit = True
        return
    try:
        window = webview.create_window("LogSight", url, width=1380, height=880, min_size=(900, 600))
    except Exception as exc:  # например, нет GTK/Qt биндингов
        print(f"pywebview: {exc}")
        _run_app_mode(url)
        server.should_exit = True
        return

    def _open_dialog():
        """Нативный диалог выбора файла — доступен из UI как window.pywebview.api.open_file()."""
        result = window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=True)
        return list(result or [])

    window.expose(_open_dialog)
    try:
        webview.start()
    except Exception as exc:  # WebViewException: нет GTK/Qt с python-биндингами
        print(f"pywebview: {exc}")
        _run_app_mode(url)
    server.should_exit = True
