#!/usr/bin/env python3
"""Virtual Xbox Series X|S pad via uinput, to prove the RetroArch hotkeys
actually fire. Presents the same vid:pid (1118:2834 = 0x045e:0x0b12) and the
same button/axis map as udev/Microsoft_X-Box_Series_XS_pad.cfg, so RetroArch's
autoconfig matches it exactly like the real dongle-paired pad.
"""
import fcntl, struct, ctypes, os, time, sys

UINPUT = "/dev/uinput"

# linux/input-event-codes.h
EV_SYN, EV_KEY, EV_ABS = 0x00, 0x01, 0x03
SYN_REPORT = 0
BTN = {  # evdev code -> RetroArch button index in the udev profile
    0x130: 0,   # BTN_SOUTH  A
    0x131: 1,   # BTN_EAST   B
    0x133: 2,   # BTN_NORTH  X
    0x134: 3,   # BTN_WEST   Y
    0x136: 4,   # BTN_TL     LB
    0x137: 5,   # BTN_TR     RB
    0x13a: 6,   # BTN_SELECT Back/View
    0x13b: 7,   # BTN_START  Start/Menu
    0x13c: 8,   # BTN_MODE   Guide
    0x13d: 9,   # BTN_THUMBL L3
    0x13e: 10,  # BTN_THUMBR R3
}
ABS_LIST = [0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x10, 0x11]  # X Y Z RX RY RZ HAT0X HAT0Y

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_ABSBIT = 0x40045567
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502


class UinputUserDev(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char * 80),
        ("id_bustype", ctypes.c_uint16),
        ("id_vendor", ctypes.c_uint16),
        ("id_product", ctypes.c_uint16),
        ("id_version", ctypes.c_uint16),
        ("ff_effects_max", ctypes.c_uint32),
        ("absmax", ctypes.c_int32 * 64),
        ("absmin", ctypes.c_int32 * 64),
        ("absfuzz", ctypes.c_int32 * 64),
        ("absflat", ctypes.c_int32 * 64),
    ]


fd = os.open(UINPUT, os.O_WRONLY | os.O_NONBLOCK)
for ev in (EV_KEY, EV_ABS):
    fcntl.ioctl(fd, UI_SET_EVBIT, ev)
for code in BTN:
    fcntl.ioctl(fd, UI_SET_KEYBIT, code)
for code in ABS_LIST:
    fcntl.ioctl(fd, UI_SET_ABSBIT, code)

dev = UinputUserDev()
dev.name = b"Microsoft X-Box Series X|S pad"
dev.id_bustype = 0x03  # BUS_USB
dev.id_vendor = 1118
dev.id_product = 2834
dev.id_version = 0x0111
for code in ABS_LIST:
    if code in (0x10, 0x11):  # hats
        dev.absmin[code], dev.absmax[code] = -1, 1
    elif code in (0x02, 0x05):  # triggers
        dev.absmin[code], dev.absmax[code] = 0, 1023
    else:
        dev.absmin[code], dev.absmax[code] = -32768, 32767

os.write(fd, bytes(dev))
fcntl.ioctl(fd, UI_DEV_CREATE)


def emit(etype, code, value):
    # struct input_event { timeval time; __u16 type, code; __s32 value; }
    os.write(fd, struct.pack("llHHi", 0, 0, etype, code, value))


def syn():
    emit(EV_SYN, SYN_REPORT, 0)


def press(code, ms=120):
    emit(EV_KEY, code, 1)
    syn()
    time.sleep(ms / 1000)


def release(code):
    emit(EV_KEY, code, 0)
    syn()


print("VPAD_READY", flush=True)
time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 8)

# Back (hold) + Start = input_exit_emulator. Back is held well past
# input_hotkey_block_delay=5 frames so it registers as a hotkey, not as Select.
print("VPAD_SENDING_BACK+START", flush=True)
emit(EV_KEY, 0x13a, 1)  # Back down
syn()
time.sleep(0.5)
press(0x13b, 200)  # Start
release(0x13b)
time.sleep(0.3)
# quit_press_twice = true -> send it a second time
press(0x13b, 200)
release(0x13b)
time.sleep(0.3)
release(0x13a)
print("VPAD_SENT", flush=True)
time.sleep(4)

fcntl.ioctl(fd, UI_DEV_DESTROY)
os.close(fd)
print("VPAD_DONE", flush=True)
