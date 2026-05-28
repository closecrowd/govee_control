#!/usr/bin/env python3
""" govee_control.py - Control a Govee H60006 smart bulb

This script can control a Govee H6006 smart light bulb
over WiFi, changing the brightness and colors.

The bulb MUST be placed in LAN mode with the Govee app first.  The
IP address or hostname of the bulb must be known to use this script.

There is no way to determine the current state of the bulb.  The
protocol is one-way, so commands are sent to the bulb, but there
is no response or status feedback.

Examples (assuming the bulb is at IP "bulb01"):

    # turn the bulb on
    $ python govee_control.py --ip "bulb01" on

    # turn the bulb off
    $ python govee_control.py --ip "bulb01" off

    # set the brightness to 50%
    $ python govee_control.py --ip "bulb01" brightness 50

    # set the color by name or hex string, with optional brightness
    $ python govee_control.py --ip "bulb01" color "#FF0000"
    $ python govee_control.py --ip "bulb01" color "red"
    $ python govee_control.py --ip "bulb01" color "blue" --brightness 75

    # set the color temperature in Kelvin
    $ python govee_control.py --ip "bulb01" temperature 3500

    # fade from red to blue over 5 seconds with 30 steps
    $ python govee_control.py --ip "bulb01" fade red blue ---duration 5 --steps 30


Note:
    Required Python modules:

        asyncio
        json
        socket
        argparse
        enum
        dataclasses
        typing
        enum




Credits:
    * version: 1.0.1
    * last update: 2026-May-21
    * License:  MIT
    * Author:  Mark Anacker <closecrowd@pm.me>
    * Copyright (c) 2026 by Mark Anacker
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

VERSION = "1.0.1"

# 7 rainbow colors lookup table (+2)
RAINBOW_COLORS = {
    "red": (255, 0, 0),
    "orange": (255, 127, 0),
    "yellow": (255, 255, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "indigo": (75, 0, 130),
    "violet": (148, 0, 211),
    "white": (255, 255, 255),
    "black": (0, 0, 0),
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
    """Keep an integer value between bounds.

        Args:
            arg     :   The number to check
            minimum :   The lowest allowed value
            maximum :   The highest allowed value

        Returns:
            The value of arg if it's between minimum and maximum (inclusive)
            minimum if the value of arg is < minimum
            maximum if the value of arg is > maximum

    """

    return max(minimum, min(maximum, value))

def validate_rgb(r: int, g: int, b: int) -> tuple[int, int, int]:
    """Make sure discrete 8-bit RGB values are in range.

        Args:
            r (int): Red value (0-255)
            g (int): Green value (0-255)
            b (int): Blue value (0-255)

        Raises:
            ValueError: Raised if any RGB value is outside the valid range (0-255)

        Returns:
            tuple[int, int, int]: The validated RGB values as a tuple (r, g, b)

    """

    for v in (r, g, b):
        if not 0 <= v <= 255:
            raise ValueError("RGB values must be 0–255")
    return r, g, b

def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """Convert a hex string to an RGB tuple.

        The hex string can be in the format "#RRGGBB" or "RRGGBB".

        Args:
            hex_color (str): A hex color string (e.g., "#FF0000" or "FF0000")

        Raises:
            ValueError: If the hex color string is not in the correct format

        Returns:
            tuple[int, int, int]: The RGB values as a tuple (r, g, b)

    """

    hex_color = hex_color.lstrip("#").strip()

    if len(hex_color) != 6:
        raise ValueError("Hex color must be RRGGBB")
    return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))

# convert sRGB (Standard RGB) to linear RGB
def srgb_to_linear_(value: int) -> float:
    """Convert an 8-bit sRGB channel value to linear space.

        Converts a standard RGB value (0-255) to a linear RGB
        value (0.0-1.0) using the sRGB transfer function.

        Used in the fade function to perform gamma-corrected interpolation 
        between colors.

        Args:
            value (int): An 8-bit sRGB channel value (0-255)

        Returns:
            float: The corresponding linear RGB value (0.0-1.0)

    """

    v = value / 255.0

    if v <= 0.04045:
        return v / 12.92

    return ((v + 0.055) / 1.055) ** 2.4

# convert linear RGB to sRGB (Standard RGB)
def linear_to_srgb_(value: float) -> int:
    """Convert a linear RGB value back to 8-bit sRGB space.

        Converts a linear RGB value (0.0-1.0) back to a standard RGB
        value (0-255) using the inverse of the sRGB transfer function.

        Used in the fade function to perform gamma-corrected interpolation 
        between colors.

        Args:
            value (float): A linear RGB channel value (0.0-1.0)

        Returns:
            int: The corresponding 8-bit sRGB channel value (0-255)

    """

    value = max(0.0, min(1.0, value))

    if value <= 0.0031308:
        srgb = value * 12.92
    else:
        srgb = 1.055 * (value ** (1 / 2.4)) - 0.055

    return round(srgb * 255)

# -------------------------------------------------------------------
# Network Protocol
# -------------------------------------------------------------------

class GoveeProtocol:
    """Async UDP transport for Govee LAN protocol.

        This class provides a method to send commands to a 
        Govee H6006 bulb over the local network using UDP.  
        It formats the commands according to the Govee LAN 
        protocol and sends them to the bulb's IP address 
        and port.

        This class does not maintain a persistent connection 
        to the bulb.  There is also nothing to receive from 
        the bulb, since the protocol is one-way.  Each command 
        is sent as a separate UDP message.

        NOTE: The bulb must be placed in LAN mode with the 
        Govee app first, and the hostname or IP address of the 
        bulb must be known to use this protocol.

    """

    def __init__(self, ip: str, timeout: float = 1.0):
        """Initializes the GoveeProtocol instance.  

        This repreents a connection to a single bulb, and can 
        be used to send multiple commands to the same bulb.

        Args:
            ip (str): The IP address or hostname of the bulb to control.
            timeout (float, optional): The timeout for the UDP socket. 
            Defaults to 1.0 seconds.

        """

        self.ip = ip
        self.timeout = timeout

    def _build_message(self, cmd: str, data: dict[str, Any]) -> bytes:
        """Builds a JSON message for the Govee bulb.

        Args:
            cmd (str): The command to send.
            data (dict[str, Any]): The data for the command.

        Returns:
            bytes: The JSON-encoded message.

        """

        payload = {
            "msg": {
                "cmd": cmd,
                "data": data
            }
        }
        return json.dumps(payload).encode("utf-8")

    async def send(self, cmd: str, data: dict[str, Any]) -> None:
        """Send a command message to the bulb

            Args:
                cmd (str): The command to send.
                data (dict[str, Any]): The data for the command.

            Returns:
                None

        """

        loop = asyncio.get_running_loop()

        # build the JSON message to send
        message = self._build_message(cmd, data)

        # create the UDP transport and send the message to the 
        # bulb's IP and port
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
    """Async controller for a single Govee H60006 bulb.

        This class provides methods to send commands to the bulb,
        such as turning it on or off, setting brightness, color,
        and fading between colors.  It uses the GoveeProtocol
        class to send UDP messages to the bulb.

    """

    ip_address: str
    timeout: float = 1.0

    def __post_init__(self):
        self._proto = GoveeProtocol(
            ip=self.ip_address,
            timeout=self.timeout
        )

    async def turn_on(self) -> None:
        """Sends the command to turn the bulb on.

            Args:
                None

            Returns:
                None

        """

        await self._proto.send(
            Command.POWER,
            {"value": 1}
        )

    async def turn_off(self) -> None:
        """Sends the command to turn the bulb off.

            Args:
                None

            Returns:
                None

        """

        await self._proto.send(
            Command.POWER,
            {"value": 0}
        )

    async def set_brightness(self, percent: int) -> None:
        """Sends the brightness command.

            Sets the brightness of the bulb as a percentage from 0-100.

            Args:
                percent (int): The brightness level as a percentage (0-100)

            Returns:
                None

        """

        percent = clamp(percent, 0, 100)
        await self._proto.send(
            Command.BRIGHTNESS,
            {"value": percent}
        )

    async def set_rgb(self, r: int, g: int, b: int, brightness: int | None = None) -> None:
        """Sends the command to set the bulb color, specified by RGB values.

            Args:
                r (int): Red value (0-255)
                g (int): Green value (0-255)
                b (int): Blue value (0-255)
                brightness (int | None, optional): The brightness level. Defaults to None.

            Returns:
                None

        """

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


    async def set_color_temperature(self, kelvin: int) -> None:
        """Sends the command to set the color temperature of the bulb.

            Sets the color temperature in Kelvin degrees, from 2000 to 9000.
            Args:
                kelvin (int):   The color temperature in Kelvin degrees, from 2000 to 9000.

            Returns:
                None

        """

        kelvin = clamp(kelvin, 2000, 9000)

        payload = {
            "colorTemInKelvin": kelvin
        }

        await self._proto.send(
            Command.COLOR,
            payload
        )

    # fade from one color to another with gamma-correction interpolation
    async def fade_rgb(
            self,
            startcolor: tuple[int, int, int],
            endcolor: tuple[int, int, int],
            duration: float,
            steps: int
        ) -> None:
        """Fade from one color to another with gamma-correction interpolation.

            Set the color to a starting value, then smoothly transition to an 
            ending color over a specified duration and number of steps.  The colors 
            are specified as RGB tuples, and the timing is controlled by the 
            duration and steps parameters.

            Args:
                startcolor (tuple[int, int, int]):  The starting RGB color values
                endcolor (tuple[int, int, int]): The ending RGB color values
                duration (float): The total time for the fade transition in seconds
                steps (int): The number of intermediate steps for the transition

            Returns:
                None

        """

        # the delay at each iteration (seconds)
        delay = duration / steps
        r1, g1, b1 = startcolor

        # set the bulb to the starting color
        await self.set_rgb(r1, g1, b1)

        # a linear interpolation on each channel with gamma-correction
        start_linear = tuple(srgb_to_linear_(c) for c in startcolor)
        end_linear = tuple(srgb_to_linear_(c) for c in endcolor)

        for step in range(steps + 1):
            t = step / steps

            # get the next color in linear space
            linear_rgb = tuple(
                s + (e - s) * t
                for s, e in zip(start_linear, end_linear)
            )

            # convert back to RGB space with gamma correction
            (r, g, b) = tuple(linear_to_srgb_(c) for c in linear_rgb)
            #(r, g, b) = rgb

            # set the new bulb color
            await self.set_rgb(r, g, b)

            # Skip sleep after final color
            if step < steps:
                await asyncio.sleep(delay)




#####################################################################


def parse_color(color_arg: str) -> tuple[int, int, int]:
    """Return an RGB tuple from a color name or hex string.

        Parse a color argument that can be either a named color 
        or a hex string.

        Args:
            color_arg (str): A color name (e.g., "red") or a hex color string (e.g., "#FF0000" or "FF0000") 

        Raises:
            ValueError: If the color argument is not a valid named color or hex string

        Returns:
            tuple[int, int, int]: The RGB values as a tuple (r, g, b)

    """
    color_arg = color_arg.lower().strip()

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


# execute the command specified by the command-line arguments

async def run_command(args):
    """Run the command specified on the command-line asynchronously.


    Args:
        args (argparse.Namespace):  The command-line arguments parsed by 
                                    argparse, containing the command to 
                                    execute and its parameters.
    Returns:
        None

    """

    # set up the bulb controller with the specified IP address
    bulb = GoveeBulb(
        ip_address=args.ip
    )

    # bulb on
    if args.command == "on":
        await bulb.turn_on()

    # bulb off
    elif args.command == "off":
        await bulb.turn_off()

    # set brightness directly
    elif args.command == "brightness":
        await bulb.set_brightness(args.value)

    # set the color temperature
    elif args.command == "temperature":
        await bulb.set_color_temperature(args.value)

    # set the color and optionally brightness
    elif args.command == "color":
        r, g, b = parse_color(args.value)
        await bulb.set_rgb(r, g, b, brightness=args.brightness)

    # fade from one color to another with gamma-corrected interpolation
    elif args.command == "fade":
        r1, g1, b1 = parse_color(args.startcolor)
        r2, g2, b2 = parse_color(args.endcolor)

        await bulb.fade_rgb((r1, g1, b1), (r2, g2, b2),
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
    fade_parser = subparsers.add_parser("fade", help="Fade from color to color")
    fade_parser.add_argument("startcolor", help="Hex (#RRGGBB) or name")
    fade_parser.add_argument("endcolor", help="Hex (#RRGGBB) or name")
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

