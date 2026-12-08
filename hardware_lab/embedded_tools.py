"""Hardware Lab & Embedded Systems Assistant for J.A.R.V.I.S.

Provides serial/COM port discovery, microcontroller pinout/datasheet indexing,
and sandboxed firmware flashing helpers for electronics and maker projects.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from gui_controller import ActionResult

logger = logging.getLogger("jarvis.hardware_lab")

PINOUT_DATABASE: Dict[str, Dict[str, Any]] = {
    "esp32": {
        "name": "ESP32 DevKit V1 (30-pin)",
        "voltage": "3.3V Logic (5V VIN Input)",
        "i2c": {"SDA": "GPIO 21", "SCL": "GPIO 22"},
        "spi": {"MOSI": "GPIO 23", "MISO": "GPIO 19", "SCK": "GPIO 18", "CS": "GPIO 5"},
        "uart0": {"TX": "GPIO 1", "RX": "GPIO 3"},
        "uart2": {"TX": "GPIO 17", "RX": "GPIO 16"},
        "adc": ["GPIO 32", "GPIO 33", "GPIO 34", "GPIO 35", "GPIO 36 (VP)", "GPIO 39 (VN)"],
        "strapping_pins": ["GPIO 0 (Boot)", "GPIO 2 (Must be floating/low at boot)", "GPIO 12", "GPIO 15"],
        "notes": "ADC2 channels (GPIO 0, 2, 4, 12, 13, 14, 15, 25, 26, 27) cannot be used while Wi-Fi is active.",
    },
    "esp8266": {
        "name": "ESP8266 NodeMCU v2 / D1 Mini",
        "voltage": "3.3V Logic (5V USB)",
        "i2c": {"SDA": "D2 (GPIO 4)", "SCL": "D1 (GPIO 5)"},
        "spi": {"MOSI": "D7 (GPIO 13)", "MISO": "D6 (GPIO 12)", "SCK": "D5 (GPIO 14)", "CS": "D8 (GPIO 15)"},
        "uart0": {"TX": "D4 (GPIO 2)", "RX": "D3 (GPIO 0)"},
        "adc": ["A0 (0 - 1.0V max, 0 - 3.3V with onboard divider)"],
        "notes": "GPIO 15 must be pulled LOW and GPIO 0/2 pulled HIGH at boot for normal execution.",
    },
    "arduino_uno": {
        "name": "Arduino Uno R3 (ATmega328P)",
        "voltage": "5V Logic (7-12V Barrel Input)",
        "i2c": {"SDA": "A4", "SCL": "A5"},
        "spi": {"MOSI": "D11", "MISO": "D12", "SCK": "D13", "CS": "D10"},
        "uart": {"TX": "D1", "RX": "D0"},
        "analog": ["A0", "A1", "A2", "A3", "A4", "A5"],
        "pwm": ["D3", "D5", "D6", "D9", "D10", "D11"],
        "notes": "Digital I/O max 40 mA per pin. 16 MHz ceramic resonator clock.",
    },
    "raspberry_pi_pico": {
        "name": "Raspberry Pi Pico (RP2040)",
        "voltage": "3.3V Logic",
        "i2c0": {"SDA": "GP4 / GP8 / GP20", "SCL": "GP5 / GP9 / GP21"},
        "spi0": {"RX": "GP16", "CS": "GP17", "SCK": "GP18", "TX": "GP19"},
        "uart0": {"TX": "GP0", "RX": "GP1"},
        "adc": ["ADC0 (GP26)", "ADC1 (GP27)", "ADC2 (GP28)", "ADC_VREF", "ADC3 (Internal Temp Sensor)"],
        "notes": "Dual ARM Cortex-M0+ @ 133 MHz, 264KB SRAM, 2MB Flash, 8 Programmable I/O (PIO) state machines.",
    },
    "stm32_bluepill": {
        "name": "STM32F103C8T6 (Blue Pill)",
        "voltage": "3.3V Logic (5V tolerant on select pins)",
        "i2c1": {"SCL": "PB6", "SDA": "PB7"},
        "spi1": {"NSS": "PA4", "SCK": "PA5", "MISO": "PA6", "MOSI": "PA7"},
        "usart1": {"TX": "PA9", "RX": "PA10"},
        "notes": "Requires ST-Link V2 or USB-to-UART with BOOT0 set to 1 for initial bootloader flashing.",
    },
}


class HardwareLab:
    """Embedded systems and hardware lab assistant."""

    def __init__(self, log_callback: Any = None) -> None:
        self.log = log_callback or (lambda _: None)

    def list_serial_ports(self) -> ActionResult:
        """Scan and list all active COM/serial ports and connected microcontrollers."""
        ports_data: List[Dict[str, str]] = []

        try:
            import serial.tools.list_ports  # type: ignore
            comports = serial.tools.list_ports.comports()
            for p in comports:
                ports_data.append({
                    "port": p.device,
                    "description": p.description or "Unknown",
                    "hwid": p.hwid or "N/A",
                    "manufacturer": getattr(p, "manufacturer", "N/A") or "N/A",
                })
        except ImportError:
            # Fallback to Windows mode query if pyserial is not installed
            try:
                out = subprocess.check_output("chcp 437 >nul & mode", shell=True, text=True, stderr=subprocess.DEVNULL)
                for line in out.splitlines():
                    m = re.match(r"Status for device (COM\d+):", line, re.IGNORECASE)
                    if m:
                        ports_data.append({"port": m.group(1).upper(), "description": "Serial Port", "hwid": "N/A", "manufacturer": "N/A"})
            except Exception:
                pass

        if not ports_data:
            msg = "No active serial or COM ports detected on the system."
            self.log(msg)
            return ActionResult(True, msg, data={"ports": [], "count": 0})

        summary_lines = [f"Found {len(ports_data)} active serial / COM port(s):"]
        for p in ports_data:
            summary_lines.append(f"• {p['port']}: {p['description']} [{p['manufacturer']}]")

        summary = "\n".join(summary_lines)
        self.log(summary)
        return ActionResult(True, summary, data={"ports": ports_data, "count": len(ports_data)})

    def lookup_pinout(self, board_or_chip: str) -> ActionResult:
        """Retrieve pinout, bus mappings, and electrical specs for microcontrollers."""
        normalized = re.sub(r"[^a-z0-9_]", "", board_or_chip.lower().replace("-", "_").replace(" ", "_"))

        # Find best match
        match_key = None
        for key in PINOUT_DATABASE:
            if key in normalized or normalized in key:
                match_key = key
                break

        if not match_key:
            available = ", ".join(k.replace("_", " ").title() for k in PINOUT_DATABASE)
            return ActionResult(
                False,
                f"No pinout data found for '{board_or_chip}'. Available boards: {available}.",
                data={"available_boards": list(PINOUT_DATABASE.keys())},
            )

        info = PINOUT_DATABASE[match_key]
        lines = [
            f"=== {info['name']} ===",
            f"Operating Voltage : {info['voltage']}",
        ]
        if "i2c" in info:
            lines.append(f"I2C Pins          : SDA={info['i2c']['SDA']}, SCL={info['i2c']['SCL']}")
        if "i2c0" in info:
            lines.append(f"I2C0 Pins         : {info['i2c0']}")
        if "spi" in info:
            lines.append(f"SPI Pins          : MOSI={info['spi']['MOSI']}, MISO={info['spi']['MISO']}, SCK={info['spi']['SCK']}")
        if "spi0" in info:
            lines.append(f"SPI0 Pins         : {info['spi0']}")
        if "adc" in info:
            lines.append(f"ADC Channels      : {', '.join(info['adc'])}")
        if "strapping_pins" in info:
            lines.append(f"Strapping / Boot  : {', '.join(info['strapping_pins'])}")
        if "notes" in info:
            lines.append(f"Hardware Notes    : {info['notes']}")

        result_text = "\n".join(lines)
        return ActionResult(True, result_text, data=info)

    def flash_firmware(
        self,
        port: str,
        firmware_path: str,
        chip: str = "esp32",
        baud: int = 115200,
        dry_run: bool = True,
    ) -> ActionResult:
        """Validate and safely flash firmware binary to a target microcontroller."""
        port = port.strip().upper()
        if not re.match(r"^COM\d+$", port) and not port.startswith("/dev/"):
            return ActionResult(False, f"Invalid port format '{port}'. Expected 'COM<number>'.", data={})

        firmware_file = Path(firmware_path)
        if not dry_run and not firmware_file.exists():
            return ActionResult(False, f"Firmware file not found at '{firmware_path}'.", data={})

        if dry_run:
            msg = (
                f"[DRY-RUN] Flashing parameters verified for {chip.upper()} on {port} @ {baud} baud.\n"
                f"Target file: {firmware_path}\n"
                f"Command: esptool.py --chip {chip} --port {port} --baud {baud} write_flash -z 0x1000 {firmware_path}"
            )
            self.log(msg)
            return ActionResult(True, msg, data={"dry_run": True, "port": port, "chip": chip})

        cmd = ["esptool.py", "--chip", chip, "--port", port, "--baud", str(baud), "write_flash", "-z", "0x1000", str(firmware_file)]
        try:
            self.log(f"Executing: {' '.join(cmd)}")
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode == 0:
                msg = f"Firmware flash successful on {port}."
                self.log(msg)
                return ActionResult(True, msg, data={"output": proc.stdout})
            else:
                msg = f"Firmware flash failed with return code {proc.returncode}:\n{proc.stderr}"
                self.log(msg)
                return ActionResult(False, msg, data={"error": proc.stderr})
        except FileNotFoundError:
            return ActionResult(False, "esptool.py is not installed. Run: pip install esptool", data={})
        except Exception as exc:
            return ActionResult(False, f"Flashing error: {exc}", data={})


_GLOBAL_HARDWARE_LAB: Optional[HardwareLab] = None


def get_hardware_lab() -> HardwareLab:
    """Return singleton HardwareLab instance."""
    global _GLOBAL_HARDWARE_LAB
    if _GLOBAL_HARDWARE_LAB is None:
        _GLOBAL_HARDWARE_LAB = HardwareLab()
    return _GLOBAL_HARDWARE_LAB
