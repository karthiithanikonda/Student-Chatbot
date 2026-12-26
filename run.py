"""Start StudBot: python run.py [port]"""

import os
import socket
import sys
import threading
import time
import webbrowser

import uvicorn


def in_use(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def open_browser(port: int) -> None:
    for _ in range(60):
        if in_use(port):
            webbrowser.open(f"http://127.0.0.1:{port}")
            return
        time.sleep(0.5)


if __name__ == "__main__":
    port = int(sys.argv[1] if len(sys.argv) > 1 else os.getenv("PORT", "8010"))
    if in_use(port):
        print(f"Something is already running on port {port}. If it is StudBot, open http://127.0.0.1:{port}")
        print(f"To use another port: start.bat {port + 1}")
        sys.exit(1)
    print(f"\n  StudBot: http://127.0.0.1:{port}\n  Keep this window open. Press Ctrl+C to stop.\n")
    if os.getenv("NO_BROWSER") != "1":
        threading.Thread(target=open_browser, args=(port,), daemon=True).start()
    # HOST=0.0.0.0 lets other computers on the network connect.
    uvicorn.run("app.main:app", host=os.getenv("HOST", "127.0.0.1"), port=port, log_level="info")
