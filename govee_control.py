#!/usr/bin/env python3
""" govee_control.py - Control a Govee H60006 smart bulb



"""

import argparse
import sys
import asyncio
import json
import socket
from typing import Any
from enum import Enum
from dataclasses import dataclass

##############################################################################

#
# Globals
#

VERSION = "1.0.0"

# 7 rainbow colors lookup table
RAINBOW_COLORS = {
    "red": (255, 0, 0),
    "orange": (255, 127, 0),
    "yellow": (255, 255, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "indigo": (75, 0, 130),
    "violet": (148, 0, 211),
    "white": (255, 255, 255),
}

GOVEE_PORT = 4003


#####################################################################

# -------------------------------------------------------------------
# Support
# -------------------------------------------------------------------

class Command(str, Enum):
    POWER = "turn"
    COLOR = "colorwc"
    BRIGHTNESS = "brightness"

def clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, value))

def validate_rgb(r: int, g: int, b: int) -> tuple[int, int, int]:
    for v in (r, g, b):
        if not 0 <= v <= 255:
            raise ValueError("RGB values must be 0–255")
    return r, g, b

def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    hex_color = hex_color.lstrip("#")
    if len(hex_color) != 6:
        raise ValueError("Hex color must be RRGGBB")
    return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))

# -------------------------------------------------------------------
# Network Protocol
# -------------------------------------------------------------------

class GoveeProtocol:
    """
    Async UDP transport for Govee LAN protocol.
    """

    def __init__(self, ip: str, timeout: float = 1.0):
        self.ip = ip
        self.timeout = timeout

    def _build_message(self, cmd: str, data: dict[str, Any]) -> bytes:
        payload = {
            "msg": {
                "cmd": cmd,
                "data": data
            }
        }
        return json.dumps(payload).encode("utf-8")

    async def send(self, cmd: str, data: dict[str, Any]) -> None:
        loop = asyncio.get_running_loop()

        message = self._build_message(cmd, data)

        transport, _ = await loop.create_datagram_endpoint(
            lambda: asyncio.DatagramProtocol(),
            remote_addr=(self.ip, GOVEE_PORT)
        )

        try:
            transport.sendto(message)
            await asyncio.sleep(0)  # yield control
        finally:
            transport.close()

# -------------------------------------------------------------------
# Bulb controls
# -------------------------------------------------------------------

@dataclass
class GoveeBulb:
    """
    Async controller for a single Govee H60006 bulb.
    """
    ip_address: str
    timeout: float = 1.0

    def __post_init__(self):
        self._proto = GoveeProtocol(
            ip=self.ip_address,
            timeout=self.timeout
        )

    async def turn_on(self) -> None:
        await self._proto.send(
            Command.POWER,
            {"value": 1}
        )

    async def turn_off(self) -> None:
        await self._proto.send(
            Command.POWER,
            {"value": 0}
        )

    async def set_brightness(self, percent: int) -> None:
        percent = clamp(percent, 0, 100)
        await self._proto.send(
            Command.BRIGHTNESS,
            {"value": percent}
        )

    async def set_rgb(self, r: int, g: int, b: int, brightness: int | None = None) -> None:
        r, g, b = validate_rgb(r, g, b)

        payload = {
            "color": {"r": r, "g": g, "b": b}
        }

        if brightness is not None:
            payload["brightness"] = clamp(brightness, 0, 100)

        await self._proto.send(
            Command.COLOR,
            payload
        )

    async def set_hex(self, hex_color: str, brightness: int | None = None) -> None:
        r, g, b = hex_to_rgb(hex_color)
        await self.set_rgb(r, g, b, brightness)

    async def set_color_temperature(self, kelvin: int, brightness: int | None = None) -> None:
        kelvin = clamp(kelvin, 2000, 9000)

        payload = {
            "colorTemInKelvin": kelvin
        }

        if brightness is not None:
            payload["brightness"] = clamp(brightness, 0, 100)

        await self._proto.send(
            Command.COLOR,
            payload
        )

    async def fade_to_rgb(
        self,
        r: int,
        g: int,
        b: int,
        duration: float,
        steps: int = 20
    ) -> None:
        r, g, b = validate_rgb(r, g, b)

        delay = duration / steps

        for _ in range(steps):
            await self.set_rgb(r, g, b)
            await asyncio.sleep(delay)



#####################################################################


def parse_color(color_arg: str) -> tuple[int, int, int]:
    color_arg = color_arg.lower()

    # Named color
    if color_arg in RAINBOW_COLORS:
        return RAINBOW_COLORS[color_arg]

    # Hex color
    try:
        return hex_to_rgb(color_arg)
    except Exception:
        raise ValueError(
            "Color must be hex (#RRGGBB or RRGGBB) "
            "or one of: " + ", ".join(RAINBOW_COLORS.keys())
        )


async def run_command(args):
    bulb = GoveeBulb(
        ip_address=args.ip
    )

    if args.command == "on":
        await bulb.turn_on()

    elif args.command == "off":
        await bulb.turn_off()

    elif args.command == "brightness":
        await bulb.set_brightness(args.value)

    elif args.command == "temperature":
        await bulb.set_color_temperature(args.value)

    elif args.command == "color":
        r, g, b = parse_color(args.value)
        await bulb.set_rgb(r, g, b, brightness=args.brightness)

    elif args.command == "fade":
        r, g, b = parse_color(args.value)
        await bulb.fade_to_rgb(
            r,
            g,
            b,
            duration=args.duration,
            steps=args.steps
        )

# ----------------------------------------------------------------------------
#
# main
#
# ----------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Govee H60006 LAN CLI Controller"
    )

    parser.add_argument("--ip", required=True, help="Bulb IP address")

    subparsers = parser.add_subparsers(dest="command", required=True)

    # on
    subparsers.add_parser("on", help="Turn bulb on")

    # off
    subparsers.add_parser("off", help="Turn bulb off")

    # brightness
    brightness_parser = subparsers.add_parser("brightness", help="Set brightness 0-100")
    brightness_parser.add_argument("value", type=int)

    # temperature
    temperature_parser = subparsers.add_parser("temperature", help="Set temperature 2000-9000")
    temperature_parser.add_argument("value", type=int)

    # color
    color_parser = subparsers.add_parser("color", help="Set color (hex or rainbow name)")
    color_parser.add_argument("value", help="Hex (#RRGGBB) or name")
    color_parser.add_argument(
        "--brightness",
        type=int,
        default=None,
        help="Optional brightness 0-100"
    )

    # fade
    fade_parser = subparsers.add_parser("fade", help="Fade to color")
    fade_parser.add_argument("value", help="Hex (#RRGGBB) or name")
    fade_parser.add_argument(
        "--duration",
        type=float,
        default=3.0,
        help="Fade duration in seconds"
    )
    fade_parser.add_argument(
        "--steps",
        type=int,
        default=20,
        help="Number of fade steps"
    )

    args = parser.parse_args()

    try:
        asyncio.run(run_command(args))
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

