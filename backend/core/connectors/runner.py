"""
Background runner for intelligence connectors.

Replaces the loop previously inlined in main.py, which called a non-existent
`publish` method and therefore raised before its first `await`; the bare
`except` then re-entered the loop without yielding, pinning the event loop at
100% CPU so the development server never served a request (SYSTEM_AUDIT §2.5).

Every iteration now awaits `asyncio.sleep`, including after failures.
"""
import asyncio
import logging
from typing import Iterable, Optional

logger = logging.getLogger(__name__)


async def connector_loop(
    connectors: Iterable,
    interval_seconds: float = 10.0,
    stagger_seconds: float = 2.0,
    max_cycles: Optional[int] = None,
) -> None:
    connectors = list(connectors)
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        for connector in connectors:
            try:
                await connector.execute()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Connector %s failed", getattr(connector, "connector_name", connector))
            await asyncio.sleep(stagger_seconds)
        await asyncio.sleep(interval_seconds)
        cycles += 1
