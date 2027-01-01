"""python3 -m spark_room            open http://localhost:8337
python3 -m spark_room --demo     made-up agents and a made-up computer, nothing needed
python3 -m spark_room --lan      also usable from your phone and other screens at home, with a key"""
import argparse
import os
import sys
from pathlib import Path

from . import web
from .config import ConfigError
from .room import Room, plain


def build(room):
    site = web.App("Spark Room", Path(__file__).resolve().parent / "web")
    site.room = room
    for method, path, fn in (("GET", "room", room.view), ("GET", "thread", room.thread), ("GET", "events", room.events), ("GET", "setup", room.setup),
                             ("POST", "say", room.say), ("POST", "go", room.go), ("POST", "settle", room.settle), ("POST", "open", room.open_close),
                             ("POST", "setup/find", room.find), ("POST", "setup/save", room.save)):
        site.route(method, "/api/" + path, fn if path == "events" else plain(fn))
    return site


def main(argv=None):
    if sys.version_info < (3, 9):
        raise SystemExit("Spark Room needs Python 3.9 or newer")
    p = web.add_arguments(argparse.ArgumentParser(prog="python3 -m spark_room", description="Your AI agents on one shared board, on your own computer."), 8337)
    p.add_argument("--demo", action="store_true", help="made-up agents and a made-up computer; your own settings are not touched")
    p.add_argument("--folder", default=os.environ.get("SPARK_OS_FOLDER") or "~/.spark-os", help="where room.yaml and room.db live (default ~/.spark-os)")
    args = p.parse_args(argv)
    folder = Path(args.folder).expanduser().absolute()
    try:
        room = Room(folder, args.demo)
        if not args.demo:
            folder.mkdir(parents=True, exist_ok=True)
    except ConfigError as e:
        raise SystemExit("There is a mistake in room.yaml. %s" % e) from None
    except OSError as e:
        raise SystemExit("Can't use %s (%s). Pick another folder with --folder" % (e.filename or folder, e.strerror or e)) from None
    srv = web.start(build(room), args, folder)
    if args.demo:
        print("This is the demo: the agents and the computer they look after are made up. Leave out --demo to set up your own.", flush=True)
    room.begin()
    try:
        web.serve(srv)
    finally:
        room.stop()


if __name__ == "__main__":
    main()
