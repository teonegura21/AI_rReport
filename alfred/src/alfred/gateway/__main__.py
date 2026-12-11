"""Run the gateway: ``python -m alfred.gateway [--config alfred.toml] [--secrets secrets.toml]``.

It listens where [gateway] says (127.0.0.1:8100 by default: the box alone
reaches it), and serves until it is stopped. uvicorn's "server: uvicorn"
header is turned off (docs/telemetry.md).
"""

from __future__ import annotations

import argparse
import typing
from pathlib import Path

import uvicorn

from alfred.core import settings
from alfred.gateway.app import Gateway, create_app

if typing.TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["main"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m alfred.gateway", description="Serve Alfred's model gateway.")
    parser.add_argument("--config", type=Path, help="alfred.toml")
    parser.add_argument("--secrets", type=Path, help="the decrypted secrets file")
    arguments = parser.parse_args(argv)
    loaded = settings.load(file=arguments.config, secrets=arguments.secrets).settings
    app = create_app(Gateway.from_settings(loaded))
    config = uvicorn.Config(
        app, host=loaded.gateway.host, port=loaded.gateway.port, server_header=False, proxy_headers=False
    )
    uvicorn.Server(config).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
