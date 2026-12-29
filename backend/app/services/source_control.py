"""
Helpers for coordinating the RTL-SDR's mutually exclusive radio sources.

There is a single dongle, so FM (rtl_fm), DAB+ (welle-cli) and HD Radio (nrsc5)
can never run at the same time. Call ``release_other_sources`` before starting one
of them so a stale process from another mode doesn't hold the device.
"""
import logging
from typing import Any

logger = logging.getLogger(__name__)


async def release_other_sources(app_state: Any, keep: str) -> None:
    """Stop any running radio source other than ``keep`` ("fm", "dab" or "hd")."""
    if keep != "hd":
        hd = getattr(app_state, "hd_service", None)
        if hd is not None and hd.is_running:
            logger.info("Stopping HD Radio to free the tuner for %s", keep)
            await hd.stop()
    if keep != "dab":
        dab = getattr(app_state, "dab_service", None)
        if dab is not None and dab.is_running:
            logger.info("Stopping DAB+ to free the tuner for %s", keep)
            await dab.stop()
    if keep != "fm":
        fm = getattr(app_state, "tuner_service", None)
        if fm is not None and fm.is_running:
            logger.info("Stopping FM to free the tuner for %s", keep)
            await fm.stop()
