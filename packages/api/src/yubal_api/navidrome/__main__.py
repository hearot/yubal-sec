"""Console entry point for yubal-navidrome."""

import asyncio
import logging

import httpx

from . import Settings, Worker


async def run() -> None:
    async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
        try:
            worker = Worker(Settings(), client)
        except (ValueError, OSError):
            raise SystemExit(
                "Check Yubal and Navidrome URLs, settings and credential files"
            ) from None
        await worker.run()


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
