"""systemd ExecCondition for the factory I²C SSD1305 bonnet."""
import errno
import fcntl
import sys
import time


def check():
    deadline = time.monotonic() + 15
    while True:
        try:
            bus = open("/dev/i2c-1", "wb", buffering=0)
            break
        except FileNotFoundError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)
    with bus:
        fcntl.ioctl(bus, 0x0703, 0x3C)  # I2C_SLAVE
        try:
            bus.write(b"\x00\xe3")  # SSD1305 command prefix and NOP
        except OSError as error:
            # i2c-bcm2835 also reports EIO for an unacknowledged write.
            if error.errno not in (errno.ENXIO, errno.EREMOTEIO, errno.EIO):
                raise
            print("OLED did not respond at I²C 1 address 0x3c. Check seating if the bonnet is fitted.")
            return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(check())
    except OSError as error:
        print(error, file=sys.stderr)
        sys.exit(255)  # systemd distinguishes setup errors from an absent panel.
