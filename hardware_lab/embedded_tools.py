"""Hardware Lab & Embedded Systems Assistant for J.A.R.V.I.S.

Provides serial/COM port discovery, microcontroller pinout/bus indexing (ESP32,
Arduino, STM32, Raspberry Pi Pico), protocol guides (UART, SPI, I2C, GPIO, ADC, PWM),
firmware/ELF/source static analysis, bounded serial monitoring, project workspace
scaffolding, and confirmation-gated firmware flashing.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.contracts import ActionResult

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
        "pwm": ["All output-capable GPIOs via LEDC (16 channels)"],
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
        "pwm": ["All 30 GPIOs (8 PWM slices, 2 channels each)"],
        "notes": "Dual ARM Cortex-M0+ @ 133 MHz, 264KB SRAM, 2MB Flash, 8 Programmable I/O (PIO) state machines.",
    },
    "stm32_bluepill": {
        "name": "STM32F103C8T6 (Blue Pill)",
        "voltage": "3.3V Logic (5V tolerant on select pins)",
        "i2c1": {"SCL": "PB6", "SDA": "PB7"},
        "spi1": {"NSS": "PA4", "SCK": "PA5", "MISO": "PA6", "MOSI": "PA7"},
        "usart1": {"TX": "PA9", "RX": "PA10"},
        "adc": ["PA0-PA7, PB0-PB1 (12-bit ADC1/ADC2)"],
        "pwm": ["TIM1/TIM2/TIM3/TIM4 channels (PA0-PA3, PA6-PA11, PB6-PB9)"],
        "notes": "Requires ST-Link V2 or USB-to-UART with BOOT0 set to 1 for initial bootloader flashing.",
    },
}

BUS_PROTOCOLS: Dict[str, str] = {
    "uart": "UART: Asynchronous 2-wire (TX->RX, RX->TX) + common GND. Standard baud: 9600 or 115200 (8N1).",
    "spi": "SPI: Synchronous 4-wire full-duplex (MOSI, MISO, SCK, CS/SS). Supports high MHz rates; one CS per slave.",
    "i2c": "I2C: Synchronous 2-wire open-drain (SDA, SCL) requiring 4.7kOhm pull-up resistors to VCC (3.3V/5V). 7-bit addressing.",
    "gpio": "GPIO: General-purpose digital I/O. Check 3.3V vs 5V tolerance and max sink/source current (typically 12-40 mA).",
    "adc": "ADC: Analog-to-Digital Converter. Respect Vref ceiling (1.0V ESP8266, 3.3V ESP32/STM32/Pico, 5V Uno) using voltage dividers.",
    "pwm": "PWM: Pulse-Width Modulation for motor/LED/servo control. Duty cycle = Ton / Tperiod; check timer channel conflicts.",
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
            try:
                proc = subprocess.run(["mode"], capture_output=True, text=True, timeout=3.0, shell=False)
                out = proc.stdout or ""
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
        if "i2c1" in info:
            lines.append(f"I2C1 Pins         : {info['i2c1']}")
        if "spi" in info:
            lines.append(f"SPI Pins          : MOSI={info['spi']['MOSI']}, MISO={info['spi']['MISO']}, SCK={info['spi']['SCK']}")
        if "spi0" in info:
            lines.append(f"SPI0 Pins         : {info['spi0']}")
        if "spi1" in info:
            lines.append(f"SPI1 Pins         : {info['spi1']}")
        if "adc" in info:
            lines.append(f"ADC Channels      : {', '.join(info['adc'])}")
        if "pwm" in info:
            lines.append(f"PWM Channels      : {', '.join(info['pwm'])}")
        if "strapping_pins" in info:
            lines.append(f"Strapping / Boot  : {', '.join(info['strapping_pins'])}")
        if "notes" in info:
            lines.append(f"Hardware Notes    : {info['notes']}")

        result_text = "\n".join(lines)
        return ActionResult(True, result_text, data=info)

    def explain_protocol(self, protocol: str) -> ActionResult:
        """Explain embedded bus/peripheral protocol fundamentals (UART, SPI, I2C, GPIO, ADC, PWM)."""
        key = protocol.strip().lower()
        if key not in BUS_PROTOCOLS:
            return ActionResult(
                False,
                f"Unknown protocol '{protocol}'. Supported: {', '.join(sorted(BUS_PROTOCOLS.keys()))}.",
                data={"supported": sorted(BUS_PROTOCOLS.keys())},
            )
        return ActionResult(True, BUS_PROTOCOLS[key], data={"protocol": key, "guide": BUS_PROTOCOLS[key]})

    def analyze_firmware(self, firmware_path: str) -> ActionResult:
        """Inspect binary (.bin/.hex/.elf) or embedded C/C++ (.c/.cpp/.ino) firmware for diagnostics."""
        path = Path(firmware_path).resolve()
        if not path.exists() or not path.is_file():
            return ActionResult(False, f"Firmware file not found: '{firmware_path}'.", data={})

        raw = path.read_bytes()
        sha256 = hashlib.sha256(raw).hexdigest()
        ext = path.suffix.lower()
        findings: List[str] = []
        meta: Dict[str, Any] = {"path": str(path), "size_bytes": len(raw), "sha256": sha256, "format": ext}

        if ext == ".elf" and raw[:4] == b"\x7fELF":
            ei_class = "64-bit" if len(raw) > 4 and raw[4] == 2 else "32-bit"
            e_machine = int.from_bytes(raw[18:20], "little") if len(raw) >= 20 else 0
            arch_map = {40: "ARM (Cortex-M/STM32/RP2040)", 83: "AVR", 94: "Xtensa (ESP32/ESP8266)", 243: "RISC-V"}
            arch = arch_map.get(e_machine, f"Machine ID {e_machine}")
            meta["arch"] = arch
            findings.append(f"Valid {ei_class} ELF binary targeting {arch}.")
        elif ext == ".hex":
            lines = [ln for ln in raw.decode("utf-8", errors="replace").splitlines() if ln.startswith(":")]
            meta["hex_records"] = len(lines)
            findings.append(f"Intel HEX image with {len(lines)} records.")
        elif ext in {".c", ".cpp", ".ino", ".h"}:
            src = raw.decode("utf-8", errors="replace")
            if "delay(" in src:
                findings.append("Warning: blocking delay() detected; consider non-blocking millis()/timer scheduling.")
            if re.search(r"IRAM_ATTR|ISR\s*\(", src) and "volatile" not in src:
                findings.append("Warning: interrupt handler detected without 'volatile' shared-state qualifiers.")
            if "Wire.begin" in src or "I2C" in src:
                findings.append("Detected I2C peripheral usage; verify pull-up resistors and SDA/SCL pins.")
            if not findings:
                findings.append("Static embedded C/C++ scan found no obvious blocking/ISR issues.")
        else:
            findings.append(f"Raw firmware image ({len(raw)} bytes, SHA-256 {sha256[:12]}...).")

        summary = f"Firmware Analysis ({path.name}): " + " | ".join(findings)
        return ActionResult(True, summary, data={**meta, "findings": findings})

    def read_serial_snapshot(self, port: str, baud: int = 115200, duration_s: float = 1.5, max_lines: int = 50) -> ActionResult:
        """Read a bounded snapshot of serial telemetry lines from a COM port."""
        clean_port = port.strip().upper()
        try:
            import serial  # type: ignore
        except ImportError:
            return ActionResult(False, "pyserial is not installed. Run: pip install pyserial", data={"port": clean_port})

        lines: List[str] = []
        try:
            with serial.Serial(clean_port, baudrate=baud, timeout=0.25) as ser:
                import time
                deadline = time.monotonic() + max(0.2, min(10.0, duration_s))
                while time.monotonic() < deadline and len(lines) < max_lines:
                    raw = ser.readline()
                    if raw:
                        lines.append(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
            return ActionResult(
                True,
                f"Captured {len(lines)} line(s) from {clean_port} @ {baud} baud.",
                data={"port": clean_port, "baud": baud, "lines": lines},
            )
        except Exception as exc:
            return ActionResult(False, f"Serial monitor error on {clean_port}: {exc}", data={"port": clean_port})

    def create_project_workspace(self, name: str, board: str = "esp32", base_dir: Path | str = Path("work/hardware")) -> ActionResult:
        """Scaffold a clean embedded engineering workspace for ESP32, Arduino, STM32, or Pico."""
        safe_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", name.strip()) or "embedded_project"
        project_dir = Path(base_dir) / safe_name
        (project_dir / "src").mkdir(parents=True, exist_ok=True)
        board_info = PINOUT_DATABASE.get(board.lower(), PINOUT_DATABASE["esp32"])

        (project_dir / "board.json").write_text(json.dumps({"project": safe_name, "board": board, "specs": board_info}, indent=2), encoding="utf-8")
        (project_dir / "src" / "main.c").write_text(
            f"/* {safe_name} — Target: {board_info['name']} */\n#include <stdint.h>\n\nint main(void) {{\n    while (1) {{}}\n    return 0;\n}}\n",
            encoding="utf-8",
        )
        (project_dir / "README.md").write_text(
            f"# {safe_name}\n\nTarget Board: {board_info['name']}\nVoltage: {board_info['voltage']}\n",
            encoding="utf-8",
        )
        return ActionResult(
            True,
            f"Created hardware workspace '{safe_name}' for {board_info['name']} at {project_dir}.",
            data={"workspace": str(project_dir), "board": board},
        )

    def flash_firmware(
        self,
        port: str,
        firmware_path: str,
        chip: str = "esp32",
        baud: int = 115200,
        dry_run: bool = True,
        confirm_cb: Optional[Callable[[str], bool]] = None,
    ) -> ActionResult:
        """Validate and safely flash firmware binary to a target microcontroller."""
        port = port.strip().upper()
        if not re.match(r"^COM\d+$", port) and not port.startswith("/dev/"):
            return ActionResult(False, f"Invalid port format '{port}'. Expected 'COM<number>'.", data={})

        firmware_file = Path(firmware_path)
        if not dry_run and not firmware_file.exists():
            return ActionResult(False, f"Firmware file not found at '{firmware_path}'.", data={})

        chip_lower = chip.strip().lower()
        if chip_lower in {"esp32", "esp8266"}:
            cmd = ["esptool.py", "--chip", chip_lower, "--port", port, "--baud", str(baud), "write_flash", "-z", "0x1000", str(firmware_file)]
        elif chip_lower.startswith("arduino"):
            cmd = ["arduino-cli", "upload", "-p", port, "--fqbn", "arduino:avr:uno", "--input-file", str(firmware_file)]
        elif chip_lower.startswith("stm32"):
            cmd = ["st-flash", "write", str(firmware_file), "0x8000000"]
        elif chip_lower in {"pico", "rp2040", "raspberry_pi_pico"}:
            cmd = ["picotool", "load", "-x", str(firmware_file)]
        else:
            cmd = ["esptool.py", "--chip", chip_lower, "--port", port, "--baud", str(baud), "write_flash", "-z", "0x1000", str(firmware_file)]

        if dry_run:
            msg = (
                f"[DRY-RUN] Flashing parameters verified for {chip.upper()} on {port} @ {baud} baud.\n"
                f"Target file: {firmware_path}\n"
                f"Command: {' '.join(cmd)}"
            )
            self.log(msg)
            return ActionResult(True, msg, data={"dry_run": True, "port": port, "chip": chip, "command": cmd})

        if confirm_cb is not None and not confirm_cb(f"Flash firmware '{firmware_file.name}' to {chip.upper()} on {port}?"):
            return ActionResult(False, "Firmware flashing cancelled by user confirmation gate.", data={"port": port, "chip": chip})

        try:
            self.log(f"Executing: {' '.join(cmd)}")
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, shell=False)
            if proc.returncode == 0:
                msg = f"Firmware flash successful on {port}."
                self.log(msg)
                return ActionResult(True, msg, data={"output": proc.stdout})
            else:
                msg = f"Firmware flash failed with return code {proc.returncode}:\n{proc.stderr}"
                self.log(msg)
                return ActionResult(False, msg, data={"error": proc.stderr})
        except FileNotFoundError:
            return ActionResult(False, f"Flashing tool '{cmd[0]}' is not installed on PATH.", data={})
        except Exception as exc:
            return ActionResult(False, f"Flashing error: {exc}", data={})


_GLOBAL_HARDWARE_LAB: Optional[HardwareLab] = None


def get_hardware_lab() -> HardwareLab:
    """Return singleton HardwareLab instance."""
    global _GLOBAL_HARDWARE_LAB
    if _GLOBAL_HARDWARE_LAB is None:
        _GLOBAL_HARDWARE_LAB = HardwareLab()
    return _GLOBAL_HARDWARE_LAB
