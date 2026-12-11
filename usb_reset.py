"""Software "unplug and replug" of the camera's USB device (the same as pulling the cable out and in).

Finds USB3 Vision devices by their interface class (0xEF / subclass 0x05, no camera name or id is hard-coded) in sysfs and sends them the
USBDEVFS_RESET ioctl. Only the camera is touched; the PLC, valves and the rest of the program are not. Needs write access to
/dev/bus/usb/<bus>/<dev> (this machine: crw-rw-rw-). Never raises: returns (number of devices reset, text for the log).
"""
import fcntl
import glob
import os

USBDEVFS_RESET = 0x5514          # _IO('U', 20)
SYSFS = "/sys/bus/usb/devices"


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def find_u3v_devices(sysfs=SYSFS):
    """[(sysfs name, /dev/bus/usb path)] of every USB device with a USB3 Vision interface."""
    found = []
    for iface in sorted(glob.glob(os.path.join(sysfs, "*:*"))):
        if _read(os.path.join(iface, "bInterfaceClass")).lower() != "ef" or _read(os.path.join(iface, "bInterfaceSubClass")) != "05":
            continue
        dev = os.path.basename(iface).split(":")[0]
        bus, num = _read(os.path.join(sysfs, dev, "busnum")), _read(os.path.join(sysfs, dev, "devnum"))
        if bus.isdigit() and num.isdigit():
            item = (dev, f"/dev/bus/usb/{int(bus):03d}/{int(num):03d}")
            if item not in found:
                found.append(item)
    return found


def reset_camera(sysfs=SYSFS, ioctl=fcntl.ioctl):
    try:
        devices = find_u3v_devices(sysfs)
    except Exception as exc:
        return 0, f"USB search failed: {exc}"
    if not devices:
        return 0, "no USB3 Vision device on the USB bus (cable / power?)"
    done, notes = 0, []
    for name, node in devices:
        try:
            fd = os.open(node, os.O_WRONLY)
            try:
                ioctl(fd, USBDEVFS_RESET, 0)
            finally:
                os.close(fd)
            done += 1
            notes.append(f"{name} reset")
        except OSError as exc:
            notes.append(f"{name}: {exc}")
    return done, "; ".join(notes)
