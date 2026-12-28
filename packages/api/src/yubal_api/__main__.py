"""Entry point of yubal-api: the server, and the management of its API keys.

yubal-api                      start the server
yubal-api keys create NAME     create an API key and print it, once
yubal-api keys list            list the API keys
yubal-api keys revoke ID       revoke an API key (ID or prefix, from "list")
yubal-api logout-all           close every session of the web interface
"""

import argparse
import logging
import os
import stat
import sys
from pathlib import Path
from uuid import UUID

import uvicorn
from pydantic import ValidationError

from yubal_api.settings import Settings, get_settings


def _load_settings() -> Settings:
    try:
        return get_settings()
    except ValidationError as e:
        print(f"Configuration error: {e.errors()[0]['msg']}", file=sys.stderr)
        sys.exit(1)


def _serve(settings: Settings) -> None:
    uvicorn.run(
        "yubal_api.api.app:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
    )


def _become_owner_of(path: Path) -> None:
    """When run as root, continue as the user the files of yubal belong to.

    "docker compose exec yubal yubal-api keys ..." runs as root, while the
    server does not: files that SQLite creates next to the database would
    then be out of reach of the server.
    """
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    # The server owns these: if compromised, it could put a link to a file of
    # root there, to have it written by this process.
    for place in (path, path.parent):
        if place.is_symlink():
            print(f"{place} is a link: not opening it as root.", file=sys.stderr)
            sys.exit(1)
    # From the top, as who owns a folder can replace what is in it at any time,
    # and without asking a link who owns its target, unless root made the link.
    config = path.parents[1]
    top = next(p for p in (config, *config.parents) if p.exists(follow_symlinks=False))
    for place in (top, path.parent, path):
        try:
            owner = place.lstat()
            if stat.S_ISLNK(owner.st_mode) and owner.st_uid == 0:
                owner = place.stat()
        except FileNotFoundError:
            return
        if owner.st_uid != 0:
            break
    else:
        return
    try:
        os.setgroups([])
        os.setgid(owner.st_gid)
        os.setuid(owner.st_uid)
    except OSError as e:
        print(
            f"Could not switch to the owner of {place} ({e}): "
            "run this command as the user yubal runs as.",
            file=sys.stderr,
        )
        sys.exit(1)
    # The rest may belong to somebody else, or be behind a link to where this
    # user may not go: os.path finds nothing there, while Path would raise.
    folder = next(p for p in path.parents if os.path.lexists(p))
    if not os.access(folder, os.W_OK | os.X_OK) or (
        os.path.lexists(path) and not os.access(path, os.R_OK | os.W_OK)
    ):
        print(
            f"{path} is out of reach of the owner of {place} "
            f"(user {owner.st_uid}): give it the whole folder, or "
            "run this command as the user yubal runs as.",
            file=sys.stderr,
        )
        sys.exit(1)


def _manage(args: argparse.Namespace, settings: Settings) -> int:
    """Run a management command against the database of the server."""
    _become_owner_of(settings.db_path)

    # Imported here: the server does not need them to start
    from yubal_api.db import create_db_engine
    from yubal_api.db.migrate import run_migrations
    from yubal_api.services.auth_service import AuthService

    # Only what went wrong: the output of these commands is read by people,
    # and the key that "create" prints may be read by a script
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    run_migrations()
    auth = AuthService(create_db_engine(settings.db_path), enabled=settings.auth)

    if args.command == "logout-all":
        print(f"Closed {auth.logout_everywhere()} session(s).")
        return 0

    if args.keys_command == "create":
        row, key = auth.create_key(args.name)
        print(f"API key '{row.name}' created. It will not be shown again:")
        print(key)
        return 0

    if args.keys_command == "list":
        keys = auth.list_keys()
        for row in keys:
            used = (
                row.last_used_at.isoformat(" ", "minutes")
                if row.last_used_at
                else "never"
            )
            print(f"{row.id}  {row.prefix}…  last used: {used}  {row.name}")
        if not keys:
            print("No API keys.")
        return 0

    # revoke: by ID, or by the prefix shown in the list
    matches = [
        row
        for row in auth.list_keys()
        if str(row.id) == args.id or row.prefix == args.id.rstrip("…")
    ]
    if len(matches) != 1:
        print(f"No single API key matches '{args.id}'.", file=sys.stderr)
        return 1
    auth.revoke_key(UUID(str(matches[0].id)))
    print(f"API key '{matches[0].name}' revoked.")
    return 0


def main() -> None:
    """Start the FastAPI server, or run a management command."""
    parser = argparse.ArgumentParser(
        prog="yubal-api", description="yubal server and API key management"
    )
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("serve", help="start the server (the default)")
    commands.add_parser("logout-all", help="close every session of the web interface")
    keys = commands.add_parser("keys", help="manage API keys")
    keys_commands = keys.add_subparsers(dest="keys_command", required=True)
    create = keys_commands.add_parser("create", help="create an API key")
    create.add_argument("name", help="what the key is for, e.g. 'telegram bot'")
    keys_commands.add_parser("list", help="list the API keys")
    revoke = keys_commands.add_parser("revoke", help="revoke an API key")
    revoke.add_argument("id", help="ID or prefix of the key, from 'keys list'")
    args = parser.parse_args()

    settings = _load_settings()
    if args.command in (None, "serve"):
        _serve(settings)
    else:
        sys.exit(_manage(args, settings))


if __name__ == "__main__":
    main()
