#!/usr/bin/env python3
"""LED Activity Monitor — changes fan LED colors based on CPU usage via OpenRGB."""

import logging
import signal
import sys
import time
from typing import Optional

import psutil
from openrgb import OpenRGBClient
from openrgb.utils import DeviceType, RGBColor

# ── Configuration ────────────────────────────────────────────────────────────
UPDATE_INTERVAL = 2.0       # seconds between color updates
RECONNECT_DELAY = 5.0       # seconds between connection retries
OPENRGB_HOST = "127.0.0.1"
OPENRGB_PORT = 6742
CLIENT_NAME = "LED Activity Monitor"

# ── Color zones ──────────────────────────────────────────────────────────────
COLOR_WHITE  = RGBColor(255, 255, 255)
COLOR_GREEN  = RGBColor(0, 255, 0)
COLOR_YELLOW = RGBColor(255, 255, 0)
COLOR_RED    = RGBColor(255, 0, 0)

# ── Globals ──────────────────────────────────────────────────────────────────
logger = logging.getLogger("led_monitor")
running = True


def cpu_to_color(cpu_percent: float) -> RGBColor:
    """Map CPU usage percentage to a discrete color zone.

    0–24%   White
    25–49%  Green
    50–74%  Yellow
    75–100% Red
    """
    if cpu_percent < 25.0:
        return COLOR_WHITE
    elif cpu_percent < 50.0:
        return COLOR_GREEN
    elif cpu_percent < 75.0:
        return COLOR_YELLOW
    else:
        return COLOR_RED


def connect_to_openrgb() -> Optional[OpenRGBClient]:
    """Try to connect to the OpenRGB SDK server. Returns None on failure."""
    try:
        client = OpenRGBClient(
            address=OPENRGB_HOST,
            port=OPENRGB_PORT,
            name=CLIENT_NAME,
        )
        devices = client.get_devices_by_type(DeviceType.MOTHERBOARD)
        if not devices:
            logger.warning("Connected to OpenRGB but no motherboard devices found.")
        else:
            logger.info("Connected to OpenRGB. Found %d motherboard device(s):", len(devices))
            for dev in devices:
                logger.info("  - %s (%d LEDs)", dev.name, len(dev.colors))
        return client
    except ConnectionError as exc:
        logger.warning("Cannot connect to OpenRGB server: %s", exc)
        return None
    except OSError as exc:
        logger.warning("Network error connecting to OpenRGB: %s", exc)
        return None


def wait_interruptible(duration: float, step: float = 0.25) -> None:
    """Sleep for *duration* seconds, exiting early if *running* becomes False."""
    elapsed = 0.0
    while elapsed < duration and running:
        time.sleep(min(step, duration - elapsed))
        elapsed += step


def signal_handler(signum: int, _frame) -> None:
    global running
    logger.info("Received signal %d, shutting down...", signum)
    running = False


def main() -> None:
    global running

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    logger.info("LED Activity Monitor starting...")

    # Prime psutil — first call always returns 0.0
    psutil.cpu_percent(interval=None)

    client: Optional[OpenRGBClient] = None

    while running:
        # ── Ensure connection ────────────────────────────────────────────
        if client is None:
            client = connect_to_openrgb()
            if client is None:
                logger.info("Retrying in %.0f seconds...", RECONNECT_DELAY)
                wait_interruptible(RECONNECT_DELAY)
                continue

        # ── Read CPU and pick color ──────────────────────────────────────
        cpu = psutil.cpu_percent(interval=None)
        color = cpu_to_color(cpu)

        # ── Apply to motherboard RGB headers ─────────────────────────────
        try:
            devices = client.get_devices_by_type(DeviceType.MOTHERBOARD)
            for device in devices:
                device.set_color(color)
            logger.info(
                "CPU: %5.1f%% -> (%3d, %3d, %3d)",
                cpu, color.red, color.green, color.blue,
            )
        except (ConnectionError, OSError) as exc:
            logger.warning("Lost connection to OpenRGB: %s", exc)
            client = None
            continue

        # ── Wait for next cycle ──────────────────────────────────────────
        wait_interruptible(UPDATE_INTERVAL)

    logger.info("LED Activity Monitor stopped.")


if __name__ == "__main__":
    main()
