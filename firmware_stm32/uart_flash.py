#!/usr/bin/env python3
"""Minimal, zero-extra-deps STM32F407 AN3155 UART Bootloader flasher (pyserial).

Wiring on GK-407VET6:
  1. Jumper BOOT0 (J1-30) -> 3.3V (J1-29)   [BOOT1/PB2 is pulled low by R6]
  2. USB-TTL TX -> Coreboard PA10 (RX)
     USB-TTL RX -> Coreboard PA9  (TX)
     USB-TTL GND -> Coreboard GND
  3. Power coreboard via Type-C 5V, press RST button once
  4. Run: python uart_flash.py COMx build/rk3576_telemetry.bin
  5. Remove BOOT0 jumper and press RST to run firmware!
"""

from __future__ import annotations

import argparse
import struct
import sys
import time
import serial

ACK = 0x79
NACK = 0x1F


def _expect_ack(ser: serial.Serial, step: str) -> None:
    b = ser.read(1)
    if not b:
        raise RuntimeError(f"[{step}] timeout waiting for ACK (check BOOT0=3.3V, TX/RX crossed, press RST)")
    if b[0] != ACK:
        raise RuntimeError(f"[{step}] expected ACK (0x79), got 0x{b[0]:02X}")


def _send_cmd(ser: serial.Serial, cmd: int, step: str) -> None:
    ser.write(bytes([cmd, cmd ^ 0xFF]))
    _expect_ack(ser, step)


def _send_addr(ser: serial.Serial, addr: int, step: str) -> None:
    b = struct.pack(">I", addr)
    chk = b[0] ^ b[1] ^ b[2] ^ b[3]
    ser.write(b + bytes([chk]))
    _expect_ack(ser, step)


def main() -> int:
    ap = argparse.ArgumentParser(description="Flash STM32F407 over USB-TTL (AN3155)")
    ap.add_argument("port", help="Serial port, e.g. COM8")
    ap.add_argument("bin_path", help="Path to .bin firmware")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--addr", type=lambda s: int(s, 0), default=0x08000000)
    args = ap.parse_args()

    with open(args.bin_path, "rb") as f:
        data = f.read()
    if not data:
        raise RuntimeError("Empty firmware binary")

    # Pad to 4-byte boundary
    if len(data) % 4:
        data += b"\xFF" * (4 - (len(data) % 4))

    print(f"Opening {args.port} @ {args.baud} 8E1 (firmware={len(data)} B)...")
    with serial.Serial(
        args.port,
        baudrate=args.baud,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_EVEN,
        stopbits=serial.STOPBITS_ONE,
        timeout=2.5,
    ) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        time.sleep(0.05)

        # 1. Sync (0x7F -> ACK), retry up to 20s so user can tap RST if needed
        synced = False
        ser.timeout = 0.25
        for attempt in range(1, 60):
            ser.reset_input_buffer()
            ser.write(b"\x7F")
            r = ser.read(1)
            if r and r[0] in (ACK, NACK):
                synced = True
                break
        ser.timeout = 2.5
        if not synced:
            raise RuntimeError(
                "No response from STM32 ROM bootloader! Check:\n"
                "  1) BOOT0 (J1-30) jumpered to 3.3V (J1-29)\n"
                "  2) USB-TTL TX->PA10, RX->PA9, GND->GND\n"
                "  3) Coreboard powered & press RST button once before running"
            )
        print("Bootloader synced!")

        # 2. Get Chip ID
        _send_cmd(ser, 0x02, "GET_ID")
        n = ser.read(1)[0]
        pid = ser.read(n + 1)
        _expect_ack(ser, "GET_ID_END")
        chip_id = (pid[0] << 8) | pid[1]
        print(f"Chip PID: 0x{chip_id:04X} (expected 0x0413 for STM32F407)")

        # 3. Extended Erase sectors covering firmware (STM32F407: S0..S3 = 16KB each, S4 = 64KB)
        sector_sizes = [16384, 16384, 16384, 16384, 65536, 131072]
        sectors = []
        covered = 0
        for idx, sz in enumerate(sector_sizes):
            if covered < len(data):
                sectors.append(idx)
                covered += sz

        print(f"Erasing flash sectors {sectors} ({covered // 1024} KB)...")
        _send_cmd(ser, 0x44, "EXT_ERASE")
        payload = struct.pack(">H", len(sectors) - 1)
        for s in sectors:
            payload += struct.pack(">H", s)
        chk = 0
        for b in payload:
            chk ^= b
        ser.timeout = 10.0
        ser.write(payload + bytes([chk]))
        _expect_ack(ser, "EXT_ERASE_DONE")
        ser.timeout = 2.5
        print("Erase OK.")

        # 4. Write Memory in 256-byte pages
        total = len(data)
        offset = 0
        while offset < total:
            chunk = data[offset : offset + 256]
            _send_cmd(ser, 0x31, f"WRITE@{offset}")
            _send_addr(ser, args.addr + offset, f"WRITE_ADDR@{offset}")
            n_byte = len(chunk) - 1
            chk = n_byte
            for b in chunk:
                chk ^= b
            ser.write(bytes([n_byte]) + chunk + bytes([chk]))
            _expect_ack(ser, f"WRITE_DATA@{offset}")
            offset += len(chunk)
            pct = (offset * 100) // total
            print(f"\rWriting: {offset}/{total} B ({pct}%)", end="", flush=True)
        print("\nWrite OK.")

        # 5. Verify full image via Read Memory (0x11)
        offset = 0
        while offset < total:
            rlen = min(256, total - offset)
            _send_cmd(ser, 0x11, f"READ@{offset}")
            _send_addr(ser, args.addr + offset, f"READ_ADDR@{offset}")
            n_byte = rlen - 1
            ser.write(bytes([n_byte, n_byte ^ 0xFF]))
            _expect_ack(ser, f"READ_LEN@{offset}")
            got = ser.read(rlen)
            if got != data[offset : offset + rlen]:
                raise RuntimeError(f"Verify mismatch at offset 0x{offset:X}")
            offset += rlen
            pct = (offset * 100) // total
            print(f"\rVerifying: {offset}/{total} B ({pct}%)", end="", flush=True)
        print("\nVerify 100% PASS!")

        # 6. Jump to application (Go 0x08000000)
        _send_cmd(ser, 0x21, "GO")
        _send_addr(ser, args.addr, "GO_ADDR")
        print("Started firmware! Remember to remove BOOT0 jumper for normal power-on boot.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        sys.exit(1)
