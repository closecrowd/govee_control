govee_control.py

This script can control a Govee H6006 smart light bulb from the command line.

The bulb must be placed in LAN mode with the Govee app first.  The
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
    $ python govee_control.py --ip "bulb01" color "FF0000"
    $ python govee_control.py --ip "bulb01" color "red"
    $ python govee_control.py --ip "bulb01" color "blue" --brightness 75

    # set the color temperature in Kelvin
    $ python govee_control.py --ip "bulb01" temperature 3500

    # fade from red to blue over 5 seconds with 30 steps
    $ python govee_control.py --ip "bulb01" fade red blue ---duration 5 --steps 30

