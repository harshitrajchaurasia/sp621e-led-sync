"""Visual check: watch the strip, each step prints just before it happens.
Run with the app closed (single BLE connection)."""
import asyncio

from bleak import BleakClient, BleakScanner

from app import BRIGHT, EFFECT, FFE1, POWER, SOLID, color, pkt

STEPS = [
    ("1. OFF", [pkt(POWER, 0)]),
    ("2. ON", [pkt(POWER, 1)]),
    ("3. solid RED", [pkt(EFFECT, SOLID), color(255, 0, 0)]),
    ("4. solid GREEN", [color(0, 255, 0)]),
    ("5. solid BLUE", [color(0, 0, 255)]),
    ("6. solid WHITE, dim", [color(255, 255, 255), pkt(BRIGHT, 20)]),
    ("7. solid WHITE, full", [pkt(BRIGHT, 255)]),
    ("8. RAINBOW effect", [pkt(EFFECT, 0x01)]),
]


async def main():
    dev = await BleakScanner.find_device_by_filter(
        lambda d, a: (d.name or a.local_name or "").upper().startswith(("SP6", "BEAMINGLYT")), timeout=15)
    if not dev:
        return print("strip not found: close the app / phone app")
    async with BleakClient(dev) as c:
        for label, packets in STEPS:
            print(label, flush=True)
            for p in packets:
                await c.write_gatt_char(FFE1, p, True)
            await asyncio.sleep(3)


asyncio.run(main())
