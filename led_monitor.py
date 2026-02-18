#!/usr/bin/env python3
"""LED Activity Monitor — changes fan LED colors based on CPU usage via OpenRGB."""

import logging
import signal
import time
from typing import Optional, Tuple

import psutil
from openrgb import OpenRGBClient
from openrgb.utils import DeviceType, RGBColor

# ── Configuration ────────────────────────────────────────────────────────────
UPDATE_INTERVAL = 2.0       # seconds between color updates
RECONNECT_DELAY = 5.0       # seconds between connection retries
OPENRGB_HOST = "127.0.0.1"
OPENRGB_PORT = 6742
CLIENT_NAME = "LED Activity Monitor"

IDLE_THRESHOLD = 24.0       # CPU% below which we consider "idle"
IDLE_DIM_TIME = 15 * 60     # seconds of continuous idle before dimming (15 min)
IDLE_BRIGHTNESS = 0.5       # dim to 50% brightness when idle

# ── Globals ──────────────────────────────────────────────────────────────────
logger = logging.getLogger("led_monitor")
running = True


def _lerp(a: int, b: int, t: float) -> int:
    """Linearly interpolate between two integers, clamped to 0–255."""
    return max(0, min(255, int(a + (b - a) * t)))


def cpu_to_color(cpu_percent: float) -> Tuple[int, int, int]:
    """Map CPU usage to a smooth spectrum color.

    Smooth linear interpolation across four anchor points:
        0%   White  (255, 255, 255)
       25%   Green  (  0, 255,   0)
       50%   Yellow (255, 255,   0)
       75%   Red    (255,   0,   0)

    Between 75–100% stays solid red.
    Returns an (r, g, b) tuple before brightness is applied.
    """
    cpu = max(0.0, min(100.0, cpu_percent))

    if cpu <= 25.0:
        # White -> Green
        t = cpu / 25.0
        r = _lerp(255, 0, t)
        g = 255
        b = _lerp(255, 0, t)
    elif cpu <= 50.0:
        # Green -> Yellow
        t = (cpu - 25.0) / 25.0
        r = _lerp(0, 255, t)
        g = 255
        b = 0
    elif cpu <= 75.0:
        # Yellow -> Red
        t = (cpu - 50.0) / 25.0
        r = 255
        g = _lerp(255, 0, t)
        b = 0
    else:
        # Solid red (75–100%)
        r, g, b = 255, 0, 0

    return r, g, b


def apply_brightness(r: int, g: int, b: int, brightness: float) -> RGBColor:
    """Scale an RGB color by a brightness multiplier (0.0–1.0)."""
    return RGBColor(
        int(r * brightness),
        int(g * brightness),
        int(b * brightness),
    )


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
    idle_since: Optional[float] = None   # timestamp when CPU first dropped below threshold
    is_dimmed = False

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
        r, g, b = cpu_to_color(cpu)

        # ── Idle dimming logic ───────────────────────────────────────────
        now = time.monotonic()

        if cpu < IDLE_THRESHOLD:
            if idle_since is None:
                idle_since = now
            idle_duration = now - idle_since

            if idle_duration >= IDLE_DIM_TIME:
                brightness = IDLE_BRIGHTNESS
                if not is_dimmed:
                    logger.info("Idle for %.0f min — dimming to %d%%",
                                idle_duration / 60, int(IDLE_BRIGHTNESS * 100))
                    is_dimmed = True
            else:
                brightness = 1.0
        else:
            # CPU is above threshold — reset idle timer
            if is_dimmed:
                logger.info("CPU active — restoring full brightness")
            idle_since = None
            is_dimmed = False
            brightness = 1.0

        color = apply_brightness(r, g, b, brightness)

        # ── Apply to motherboard RGB headers ─────────────────────────────
        try:
            devices = client.get_devices_by_type(DeviceType.MOTHERBOARD)
            for device in devices:
                device.set_color(color)
            logger.info(
                "CPU: %5.1f%% -> (%3d, %3d, %3d)%s",
                cpu, color.red, color.green, color.blue,
                " [dimmed]" if is_dimmed else "",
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
