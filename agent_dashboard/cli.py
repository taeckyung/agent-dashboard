"""Command line: agent-dashboard serve | password | service | update | uninstall | slack."""

import argparse
import asyncio
import os
import sys


def utf8_output():
    """Print in UTF-8 whatever the console or log file expects (a Windows default is cp1252, which has no Korean)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            stream.reconfigure(encoding="utf-8", errors="replace")


def serve(args):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        sys.exit("refusing to run as root: the agents would run every command as root. Use 'sudo agent-dashboard service install --system', which runs it as an account of its own.")
    from . import web

    try:
        web.addresses_to_serve(args.host)  # refuse before anything starts
    except ValueError as exc:
        sys.exit(str(exc))
    asyncio.run(web.main(args.port or web.PORT, args.host))


def service(args):
    if args.system:  # run as root: must not touch store, which would make a data folder in root's home
        from . import system_service

        if args.action == "install":
            system_service.install(args.platform, args.user, args.port, args.host, args.yes, not args.no_login, args.root)
        else:
            system_service.uninstall(args.platform, args.root)
        return
    from . import auth, service

    wide = [h for h in args.host if not auth.loopback(h)]
    if args.action == "install" and wide and (not auth.required() or auth.broken()):
        sys.exit(f"refusing to listen on {', '.join(wide)} without a password: set one with 'agent-dashboard password' first")
    if args.action == "install":
        service.install(args.platform, args.port, args.host, start=not args.no_start)
    else:
        service.uninstall(args.platform, start=not args.no_start)


def finish_install(args):
    from . import installer

    installer.finish("system" if args.system else "user", args.source, args.repo, args.user, args.port, args.host, args.yes, not args.no_login, args.root, args.platform)


def update(args):
    from . import installer

    installer.update(args.root)


def uninstall(args):
    from . import installer

    installer.uninstall(args.root)


def password(args):
    import getpass

    from . import auth

    if sys.stdin.isatty():
        first, second = getpass.getpass("New password: "), getpass.getpass("Again: ")
        if first != second:
            sys.exit("The two passwords differ.")
    else:
        first = sys.stdin.readline().rstrip("\r\n")
    try:
        auth.set_password(first)
    except ValueError as exc:
        sys.exit(str(exc))
    print(f"Password set in {auth.FILE}. Sessions signed in before are ended; restart the server to listen beyond 127.0.0.1.")


def slack(args):
    try:
        import slack_bolt  # noqa: F401
    except ImportError:
        sys.exit(f"The Slack front needs two more packages in this program's venv: {sys.executable} -m pip install slack-bolt aiohttp")
    from . import store

    if not store.ALLOWED_USERS:
        sys.exit(f"Set allowed_users (Slack member IDs) in {store.CONFIG_FILE} before starting the Slack front.")
    from .slack import bot

    asyncio.run(bot.main())


def main(argv=None):
    parser = argparse.ArgumentParser(prog="agent-dashboard")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("serve", help="start the web workplace")
    run.add_argument("--port", type=int, help="port to listen on (default: board_port in config.yaml, else 8787)")
    run.add_argument("--host", action="append", default=[], help="address to listen on, repeatable (needs a password unless 127.0.0.1)")
    run.set_defaults(func=serve)
    svc = commands.add_parser("service", help="start the web workplace at login (systemd, launchd or Task Scheduler)")
    svc.add_argument("action", choices=["install", "uninstall"])
    svc.add_argument("--port", type=int, help="port for the service to listen on")
    svc.add_argument("--host", action="append", default=[], help="address for the service to listen on, repeatable")
    svc.add_argument("--no-start", action="store_true", help="only write the files; do not call the service manager")
    svc.add_argument("--system", action="store_true", help="with sudo: run as a dedicated account without privileges, as a system service (Linux, macOS)")
    svc.add_argument("--user", default="agent-dashboard", help="--system: the account to run as (made when missing; refused when in sudo/wheel/admin)")
    svc.add_argument("--yes", action="store_true", help="--system: install Claude Code and Antigravity CLI (agy) for the account without asking")
    svc.add_argument("--no-login", action="store_true", help="--system: do not open the Claude Code and agy logins at the end")
    svc.add_argument("--root", help=argparse.SUPPRESS)  # a folder standing in for /: staged installs and tests
    svc.add_argument("--platform", default=sys.platform, help=argparse.SUPPRESS)
    svc.set_defaults(func=service)
    fin = commands.add_parser("finish-install")  # internal: what install.sh / install.ps1 call once the venv is made
    fin.add_argument("--system", action="store_true")
    fin.add_argument("--source", required=True)
    fin.add_argument("--repo", default="")
    fin.add_argument("--user", default="agent-dashboard")
    fin.add_argument("--port", type=int)
    fin.add_argument("--host", action="append", default=[])
    fin.add_argument("--yes", action="store_true")
    fin.add_argument("--no-login", action="store_true")
    fin.add_argument("--root", help=argparse.SUPPRESS)
    fin.add_argument("--platform", default=sys.platform, help=argparse.SUPPRESS)
    fin.set_defaults(func=finish_install)
    for name, func, text in (("update", update, "install again from the same source and restart the service"), ("uninstall", uninstall, "remove the service and the program; the data stays")):
        cmd = commands.add_parser(name, help=text)
        cmd.add_argument("--root", help=argparse.SUPPRESS)
        cmd.set_defaults(func=func)
    commands.add_parser("password", help="set the login password (read from stdin when not a terminal)").set_defaults(func=password)
    commands.add_parser("slack", help="start the Slack front (needs the slack extra)").set_defaults(func=slack)
    args = parser.parse_args(argv)
    utf8_output()
    args.func(args)
