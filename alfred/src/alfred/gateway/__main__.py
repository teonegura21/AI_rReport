"""Run the gateway, or work the switch that stops hosted calls.

    python -m alfred.gateway [serve]                  serve, where [gateway] says
    python -m alfred.gateway stop [--reason WHY]      stop every hosted call, at once
    python -m alfred.gateway resume [--reason WHY]    let them go out again
    python -m alfred.gateway status                   say whether they are stopped

Each takes --config alfred.toml and --secrets secrets.toml. Serving listens on
127.0.0.1:8100 by default (the box alone reaches it), with uvicorn's "server:
uvicorn" header turned off (docs/telemetry.md). The switch is a row in the
database (m0002's hosted_switch), so it stops every gateway process the
moment it is written; the PWA's Privacy view flips the same row.
"""

from __future__ import annotations

import argparse
import getpass
import sys
import typing
from pathlib import Path

import uvicorn

from alfred.core import settings
from alfred.gateway.app import Gateway, create_app
from alfred.store import database, hosted

if typing.TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["main"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m alfred.gateway", description="Serve Alfred's model gateway.")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "stop", "resume", "status"])
    parser.add_argument("--reason", default="", help="why the switch is flipped: kept on the record")
    parser.add_argument("--config", type=Path, help="alfred.toml")
    parser.add_argument("--secrets", type=Path, help="the decrypted secrets file")
    arguments = parser.parse_args(argv)
    loaded = settings.load(file=arguments.config, secrets=arguments.secrets).settings
    if arguments.command == "serve":
        app = create_app(Gateway.from_settings(loaded))
        config = uvicorn.Config(
            app, host=loaded.gateway.host, port=loaded.gateway.port, server_header=False, proxy_headers=False
        )
        uvicorn.Server(config).run()
        return 0
    engine = database.engine(loaded.database)
    try:
        with engine.begin() as connection:
            actor = f"user:{getpass.getuser()}"
            if arguments.command == "stop":
                hosted.stop(connection, actor=actor, reason=arguments.reason)
            elif arguments.command == "resume":
                hosted.resume(connection, actor=actor, reason=arguments.reason)
            state = "stopped" if hosted.stopped(connection) else "allowed, as the settings have them"
    finally:
        engine.dispose()
    sys.stdout.write(f"hosted calls are {state}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
