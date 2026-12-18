#!/usr/bin/env python3
"""Start the PyMedia server:  python run.py  [--port 8420] [--host 0.0.0.0] [--log-file]"""
import argparse
import logging
import logging.handlers
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main() -> None:
    from pymedia.config import config, data_dir

    ap = argparse.ArgumentParser(description="PyMedia media server")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--log-file", action="store_true", help="log to pymedia.log in the data folder")
    args = ap.parse_args()
    host = args.host or config["host"]
    port = args.port or config["port"]

    # Started without a console (Windows pythonw, macOS login item): log to a file instead
    to_file = args.log_file or sys.stderr is None or sys.stdout is None
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    if to_file:
        h = logging.handlers.RotatingFileHandler(data_dir() / "pymedia.log", maxBytes=2_000_000, backupCount=2,
                                                 encoding="utf-8")
        h.setFormatter(logging.Formatter(fmt))
        logging.basicConfig(level=logging.INFO, handlers=[h])
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w")
    else:
        logging.basicConfig(level=logging.INFO, format=fmt)
    os.environ["PYMEDIA_RUNNING_PORT"] = str(port)  # the DLNA announcements need the real port
    logging.getLogger("pymedia").info("Data folder: %s  |  Open http://localhost:%s", data_dir(), port)
    import uvicorn
    from pymedia.server import app  # imported directly (not by name) so packaged apps find it
    uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=True, ws="none",
                log_config=None if to_file else uvicorn.config.LOGGING_CONFIG)


if __name__ == "__main__":
    main()
