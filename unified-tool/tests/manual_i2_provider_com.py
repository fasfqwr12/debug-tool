"""通过 unified-tool i2 provider 测试 COM 口。

用法:
    python -m tests.manual_i2_provider_com --port COM4 --no-handshake
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import serial

from core.measure_providers.weiying_i2 import WeiyingI2WaveConfig, weiying_i2_wave_measure_once


class DirectSerialManager:
    def __init__(self, ser: serial.Serial):
        self.ser = ser
        self.callbacks = []
        self.running = True
        self.thread = threading.Thread(target=self._reader_loop, daemon=True)
        self.thread.start()

    def is_connected(self):
        return self.ser.is_open

    def write(self, data: bytes):
        self.ser.write(bytes(data))
        return True

    def on_data(self, callback):
        self.callbacks.append(callback)

    def off_data(self, callback):
        self.callbacks = [cb for cb in self.callbacks if cb is not callback]

    def close(self):
        self.running = False
        self.thread.join(timeout=0.3)

    def _reader_loop(self):
        while self.running and self.ser.is_open:
            n = self.ser.in_waiting
            if n:
                chunk = self.ser.read(n)
                for cb in list(self.callbacks):
                    cb(chunk)
            time.sleep(0.005)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="COM4")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--stage", type=int, default=0)
    parser.add_argument("--timeout-ms", type=int, default=2500)
    parser.add_argument("--no-handshake", action="store_true")
    args = parser.parse_args()

    with serial.Serial(args.port, args.baud, timeout=0.02, write_timeout=0.5) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        sm = DirectSerialManager(ser)
        try:
            cfg = WeiyingI2WaveConfig(
                timeout_ms=args.timeout_ms,
                stage=args.stage,
                send_handshake=not args.no_handshake,
                require_handshake_ack=not args.no_handshake,
            )
            result = weiying_i2_wave_measure_once(sm, cfg)
        finally:
            sm.close()
        if not result.get("success"):
            print("FAIL", result)
            return 2
        print(
            "OK",
            f"dist={result.get('distance_mm')}",
            f"uncal={result.get('uncal_dist_mm')}",
            f"width={result.get('pulse_width')}",
            f"stage={result.get('stage')}",
            f"front_x10={result.get('front_x10')}",
            f"wave_count={result.get('wave_count')}",
            f"amp={result.get('amplitude')}",
            f"peak={result.get('peak_index')}",
            f"q={result.get('quality_x1000')}",
            f"time={result.get('time_ms')}ms",
            f"wave_b64={len(result.get('wave_b64') or '')}",
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
