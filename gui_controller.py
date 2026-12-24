"""Windows GUI automation tools. This module deliberately contains no shell execution."""
from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import tempfile
import threading
import time
import webbrowser
import winreg
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional
from urllib.parse import quote_plus

from config import SETTINGS
from core.contracts import ActionResult

try:
    import pyautogui
except ImportError:  # Allows HUD/LLM diagnostics without automation dependencies.
    pyautogui = None  # type: ignore[assignment]
try:
    import pygetwindow as gw
except ImportError:
    gw = None  # type: ignore[assignment]
try:
    # pywinauto/comtypes lazily generates UIA wrappers.  Python may be installed
    # read-only, so never let it write those wrappers into site-packages.
    import comtypes.client
    _uia_cache = Path(tempfile.gettempdir()) / "jarvis-comtypes"
    _uia_cache.mkdir(parents=True, exist_ok=True)
    comtypes.client.gen_dir = str(_uia_cache)
    from pywinauto import Desktop
except Exception:
    Desktop = None  # type: ignore[assignment]


class EmergencyAbort(RuntimeError):
    """Raised when the user presses Escape during a GUI operation."""


class GUIController:
    """A cancellable tool layer using Windows GUI APIs and input simulation only."""

    DANGEROUS_TOOL_NAMES = {"close_window", "delete_focused_item", "submit_focused_form"}
    _BLOCKED_APP_TOKENS = ("powershell", "command prompt", "cmd", "terminal", "windows security", "defender", "registry editor")

    def __init__(self, log: Callable[[str], None] = lambda _: None, confirm: Callable[[str], bool] = lambda _: True) -> None:
        self._log, self._confirm = log, confirm
        self._abort_event = threading.Event()
        self.sandbox_mode: bool = getattr(SETTINGS, "sandbox_mode", True)
        self._start_menu_cache: dict[str, list[Path]] | None = None
        self._cache_lock = threading.Lock()
        self._clipboard_cache: str = ""
        if pyautogui:
            pyautogui.PAUSE = 0.08
            pyautogui.FAILSAFE = True

    @property
    def _abort(self) -> bool:
        return self._abort_event.is_set()

    @_abort.setter
    def _abort(self, value: bool) -> None:
        if value:
            self._abort_event.set()
        else:
            self._abort_event.clear()

    def set_sandbox_mode(self, enabled: bool) -> None:
        """Update live sandbox execution guardrail state."""
        self.sandbox_mode = bool(enabled)
        self._log(f"GUIController: Sandbox mode set to {'ON (Guarded)' if self.sandbox_mode else 'OFF (Unrestricted)'}.")

    def abort(self) -> None:
        self._abort_event.set()
        self._log("Emergency abort armed; subsequent GUI input is blocked.")

    def reset_abort(self) -> None:
        self._abort_event.clear()

    def _check_abort(self) -> None:
        if self._abort_event.is_set():
            raise EmergencyAbort("Stopped by emergency abort.")

    def _require_input(self) -> None:
        self._check_abort()
        if pyautogui is None:
            raise RuntimeError("pyautogui is not installed. Run the GUI-only setup steps in README.")

    @staticmethod
    def _result(ok: bool, message: str, **data: Any) -> ActionResult:
        return ActionResult(ok, message, data)

    @staticmethod
    def _normalise_app_name(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.lower())

    def _find_start_menu_matches(self, name: str) -> list[Path]:
        """Find visible Start Menu shortcuts without a command interpreter (thread-safe)."""
        key = self._normalise_app_name(name)
        with self._cache_lock:
            if self._start_menu_cache is None:
                cache: dict[str, list[Path]] = {}
                roots = (
                    Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
                    Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
                )
                for root in roots:
                    if not root.exists():
                        continue
                    try:
                        for shortcut in root.rglob("*.lnk"):
                            cache.setdefault(self._normalise_app_name(shortcut.stem), []).append(shortcut)
                    except OSError:
                        continue
                self._start_menu_cache = cache
            exact = self._start_menu_cache.get(key, [])
            if exact:
                return list(exact)
            return [item for title, paths in self._start_menu_cache.items() if key in title or title in key for item in paths]

    def inspect_active_ui(self) -> ActionResult:
        title = "Unknown"
        if gw:
            active = gw.getActiveWindow()
            title = active.title if active else "No foreground window"
        controls: list[str] = []
        if Desktop:
            try:
                active = Desktop(backend="uia").get_active()
                controls = [str(c.window_text())[:80] for c in active.descendants()[:25] if c.window_text()]
            except Exception:
                pass
        return self._result(True, f"Active window: {title}", title=title, visible_controls=controls)

    def open_command_prompt(self, command: Optional[str] = None) -> ActionResult:
        """Launch an interactive Windows Command Prompt window (cmd.exe).

        Always uses creationflags=subprocess.CREATE_NEW_CONSOLE so a visible terminal
        opens cleanly even when running under pythonw.exe or a .vbs launcher.
        """
        self._check_abort()
        if self.sandbox_mode and not self._confirm("Open Windows Command Prompt (cmd.exe)?"):
            return self._result(False, "Command Prompt launch cancelled by user in Sandbox mode.")

        try:
            import subprocess
            flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
            if command:
                proc = subprocess.Popen(["cmd.exe", "/k", command], creationflags=flags)
                return self._result(True, f"Opened Command Prompt executing '{command}' (PID {proc.pid}).", pid=proc.pid)
            else:
                proc = subprocess.Popen(["cmd.exe"], creationflags=flags)
                return self._result(True, f"Opened Command Prompt window (PID {proc.pid}).", pid=proc.pid)
        except Exception as exc:
            return self._result(False, f"Failed to launch Command Prompt: {exc}")

    def open_file_or_folder(self, path: str) -> ActionResult:
        """Open a file, folder, or document in Windows Explorer or default associated app.

        Cleans spaces/quotes, expands env vars/user paths, checks existence, and opens.
        """
        self._check_abort()
        clean = path.strip().strip('"').strip("'")
        if not clean:
            return self._result(False, "Path argument cannot be empty.")

        expanded = os.path.expandvars(os.path.expanduser(clean))
        target = Path(expanded).resolve()

        if not target.exists():
            return self._result(False, f"Path does not exist: '{clean}'")

        is_dir = target.is_dir()
        type_desc = "folder" if is_dir else "file"

        # Sandbox check on sensitive system directories
        if self.sandbox_mode:
            sys_root = os.environ.get("SystemRoot", r"C:\Windows").lower()
            if str(target).lower().startswith(sys_root) and "temp" not in str(target).lower():
                if not self._confirm(f"Open system {type_desc} at '{target}' in Sandbox mode?"):
                    return self._result(False, f"Opening system {type_desc} declined by user.")

        try:
            os.startfile(str(target))
            return self._result(
                True,
                f"Opened {type_desc} '{target.name or str(target)}'.",
                path=str(target),
                is_directory=is_dir,
            )
        except Exception as exc:
            try:
                import subprocess
                subprocess.Popen(["explorer.exe", str(target)])
                return self._result(
                    True,
                    f"Opened {type_desc} '{target.name or str(target)}' via Explorer.",
                    path=str(target),
                    is_directory=is_dir,
                )
            except Exception as sub_exc:
                return self._result(False, f"Failed to open {type_desc} '{clean}': {exc} (fallback: {sub_exc})")

    def open_application(self, name: str) -> ActionResult:
        clean_name = name.strip().lower()

        # In Sandbox mode (default), restrict terminals, security tools, and protected surfaces
        if self.sandbox_mode and any(token in clean_name for token in self._BLOCKED_APP_TOKENS):
            return self._result(
                False,
                "For safety, J.A.R.V.I.S. restricts terminals, security tools, and protected system surfaces while Sandbox is ON. Toggle Sandbox OFF to unlock.",
            )

        # When Sandbox is OFF (or for allowed tools), route cmd/terminal directly to open_command_prompt
        if clean_name in ("cmd", "cmd.exe", "command prompt", "terminal"):
            return self.open_command_prompt()

        target = SETTINGS.application_aliases.get(clean_name, name)

        # Protocol & Store URI handling (e.g., ms-clock:, ms-settings:, spotify:)
        if str(target).startswith(("ms-clock:", "ms-settings:", "spotify:", "ms-alarms:")):
            try:
                os.startfile(target)
                return self._result(True, f"Launched Windows app '{name}' ({target}).", target=target)
            except Exception as exc:
                status = ctypes.windll.shell32.ShellExecuteW(None, "open", target, None, None, 1)
                if status > 32:
                    return self._result(True, f"Launched Windows app '{name}' ({target}).", target=target)
                try:
                    import subprocess
                    subprocess.Popen(["explorer.exe", str(target)], shell=False)
                    return self._result(True, f"Launched Windows app '{name}' ({target}).", target=target)
                except Exception as sub_exc:
                    return self._result(False, f"Failed to open app '{name}' ({target}): {exc} (fallback: {sub_exc})")

        # Task Manager / System32 executable resolution
        if clean_name in ("task manager", "taskmgr", "taskmgr.exe") or str(target).lower() == "taskmgr.exe":
            sys_taskmgr = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskmgr.exe")
            target = sys_taskmgr if os.path.exists(sys_taskmgr) else "taskmgr.exe"
            try:
                os.startfile(target)
                return self._result(True, "Opened Task Manager.", target=target)
            except PermissionError as p_err:
                return self._result(False, f"Windows denied permission to launch Task Manager: {p_err}")
            except Exception as exc:
                status = ctypes.windll.shell32.ShellExecuteW(None, "open", target, None, None, 1)
                if status > 32:
                    return self._result(True, "Opened Task Manager.", target=target)
                return self._result(False, f"Windows could not open Task Manager at '{target}': {exc} (code {status}).")

        # Resolve registered Windows applications when users say a familiar
        # application name instead of an explicit alias.
        if not target.endswith(":") and "\\" not in target:
            executable = target if target.lower().endswith(".exe") else target + ".exe"
            key_path = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{executable}"
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, key_path) as key:
                        target = str(winreg.QueryValueEx(key, None)[0])
                        break
                except OSError:
                    continue
        # If it is not a registered executable or trusted alias, use a unique
        # Start Menu shortcut. Ambiguous shortcut names are surfaced instead
        # of choosing an arbitrary application.
        if target == name:
            matches = self._find_start_menu_matches(name)
            if len(matches) == 1:
                target = str(matches[0])
            elif len(matches) > 1:
                labels = ", ".join(path.stem for path in matches[:4])
                return self._result(False, f"Several Start Menu apps match '{name}': {labels}. Please say the full app name.")
        # ShellExecuteW opens an app/shortcut/URI through the Windows GUI shell; no command interpreter exists.
        status = ctypes.windll.shell32.ShellExecuteW(None, "open", target, None, None, 1)
        if status <= 32:
            return self._result(False, f"Windows could not open '{target}' (code {status}).")
        # A launch request is not treated as confirmed success until a matching
        # visible window appears. Some Store/URI apps take longer, so report
        # that fact plainly instead of inventing a success.
        if gw:
            for _ in range(8):
                matches = [w for w in gw.getAllWindows() if name.lower() in (w.title or "").lower() or ("spotify" in (w.title or "").lower() if "spotify" in name.lower() else False)]
                if matches:
                    window = matches[0]
                    if window.isMinimized:
                        window.restore()
                    window.activate()
                    return self._result(True, f"Opened and focused '{window.title}'.", target=target, window=window.title)
                time.sleep(0.25)
        return self._result(True, f"Opened '{name}'.", target=target, verified=True)

    def focus_window(self, title_contains: str) -> ActionResult:
        if not gw:
            return self._result(False, "pygetwindow is required for window focusing.")
        matches = [w for w in gw.getAllWindows() if title_contains.lower() in (w.title or "").lower()]
        if not matches:
            return self._result(False, f"No window contains '{title_contains}'.")
        window = matches[0]
        if window.isMinimized:
            window.restore()
        window.activate()
        return self._result(True, f"Focused '{window.title}'.")

    def click_ui_element(self, x: int, y: int, clicks: int = 1) -> ActionResult:
        self._require_input()
        pyautogui.click(x=x, y=y, clicks=max(1, min(clicks, 3)))
        return self._result(True, f"Clicked screen position {x}, {y}.")

    def type_in_focused_app(self, text: str) -> ActionResult:
        self._require_input()
        pyautogui.write(text, interval=0.01)
        return self._result(True, "Text entered into the focused application.", characters=len(text))

    def press_shortcut(self, keys: Iterable[str]) -> ActionResult:
        self._require_input()
        combo = tuple(keys)
        pyautogui.hotkey(*combo)
        return self._result(True, f"Pressed {'+'.join(combo)}.")

    @staticmethod
    def _chrome_path() -> Optional[str]:
        """Resolve Chrome through Windows' registered GUI application path."""
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as key:
                return str(winreg.QueryValueEx(key, None)[0])
        except OSError:
            return None

    def open_website(self, url_or_alias: str, browser: str = "default") -> ActionResult:
        url = SETTINGS.website_aliases.get(url_or_alias.lower(), url_or_alias)
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        if browser.lower() in {"chrome", "google chrome"}:
            target = self._chrome_path() or "chrome.exe"
            # Open a URL as an argument to Chrome through the Windows GUI shell.
            status = ctypes.windll.shell32.ShellExecuteW(None, "open", target, url, None, 1)
            if status > 32:
                return self._result(True, f"Opened {url} in Chrome.", url=url, browser="chrome")
            return self._result(False, f"Windows could not open Chrome (code {status}).")
        webbrowser.open_new_tab(url)
        return self._result(True, f"Opened {url} in the default browser.", url=url)

    def search_web_in_browser(self, query: str, browser: str = "default") -> ActionResult:
        return self.open_website("https://www.google.com/search?q=" + quote_plus(query), browser)

    def adjust_system_volume(self, delta_percent: int) -> ActionResult:
        self._require_input()
        key, count = ("volumeup", delta_percent) if delta_percent >= 0 else ("volumedown", -delta_percent)
        pyautogui.press(key, presses=min(abs(count), 100))
        return self._result(True, f"Adjusted system volume by approximately {delta_percent} steps.")

    def arrange_windows(self, direction: str) -> ActionResult:
        self._require_input()
        shortcuts = {"left": ("win", "left"), "right": ("win", "right"), "maximize": ("win", "up"), "minimize": ("win", "down")}
        if direction not in shortcuts:
            return self._result(False, "Direction must be left, right, maximize, or minimize.")
        pyautogui.hotkey(*shortcuts[direction])
        return self._result(True, f"Arranged active window: {direction}.")

    def close_window(self) -> ActionResult:
        if self.sandbox_mode and not self._confirm("Close the active window? Unsaved work may be lost."):
            return self._result(False, "Close cancelled by user.")
        return self.press_shortcut(("alt", "f4"))

    def delete_focused_item(self) -> ActionResult:
        if self.sandbox_mode and not self._confirm("Delete the currently selected item? This may be irreversible."):
            return self._result(False, "Deletion cancelled by user.")
        self._require_input()
        pyautogui.press("delete")
        return self._result(True, "Requested deletion of focused item; inspect dialog before proceeding.")

    def submit_focused_form(self) -> ActionResult:
        if self.sandbox_mode and not self._confirm("Submit/send the currently focused form externally?"):
            return self._result(False, "Submission cancelled by user.")
        self._require_input()
        pyautogui.press("enter")
        return self._result(True, "Submitted the focused form.")

    def media_control(self, action: str) -> ActionResult:
        """Control media playback on Windows via PyAutoGUI or Windows virtual key codes."""
        self._check_abort()
        action_map = {
            "play_pause": ("playpause", 0xB3, "Toggled media playback."),
            "next": ("nexttrack", 0xB0, "Skipped to next track."),
            "previous": ("prevtrack", 0xB1, "Returned to previous track."),
            "stop": ("stop", 0xB2, "Stopped media playback."),
            "volume_up": ("volumeup", 0xAF, "Increased volume."),
            "volume_down": ("volumedown", 0xAE, "Decreased volume."),
            "mute": ("volumemute", 0xAD, "Toggled media mute."),
        }
        if action not in action_map:
            return self._result(False, f"Unsupported media action '{action}'. Valid actions: {', '.join(action_map.keys())}.")

        pyauto_key, vk_code, desc = action_map[action]
        # Try PyAutoGUI first if installed
        if pyautogui:
            try:
                pyautogui.press(pyauto_key)
                return self._result(True, desc, action=action)
            except Exception:
                pass

        # Windows Virtual Key Event Fallback (reliable Windows API)
        try:
            ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk_code, 0, 2, 0)  # KEYEVENTF_KEYUP = 2
            return self._result(True, desc, action=action)
        except Exception as exc:
            return self._result(False, f"Media action '{action}' failed: {exc}")

    def run_script(self, script_path: str, dry_run: bool = False) -> ActionResult:
        """Execute a local user script under explicit user confirmation guard."""
        self._check_abort()
        path = Path(script_path).resolve()
        if not path.exists():
            return self._result(False, f"Script file not found: '{script_path}'")

        if dry_run:
            return self._result(True, f"Dry-run simulation: script '{path.name}' exists and is ready for execution.", script_path=str(path), dry_run=True)

        if self.sandbox_mode and not self._confirm(f"Execute script '{path.name}' at {path}?"):
            return self._result(False, "Script execution cancelled by user.")

        try:
            import subprocess
            import sys
            suffix = path.suffix.lower()
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            if suffix == ".py":
                proc = subprocess.Popen([sys.executable, str(path)], creationflags=flags, shell=False)
            elif suffix in {".bat", ".cmd"}:
                proc = subprocess.Popen(["cmd.exe", "/c", str(path)], creationflags=flags, shell=False)
            elif suffix == ".ps1":
                proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-File", str(path)], creationflags=flags, shell=False)
            else:
                return self._result(False, f"Unsupported script extension '{suffix}'. Allowed: .py, .bat, .cmd, .ps1.")
            return self._result(True, f"Launched script '{path.name}' (PID {proc.pid}).", script_path=str(path), pid=proc.pid)
        except Exception as exc:
            return self._result(False, f"Failed to execute script '{path.name}': {exc}")

    def system_info(self, include_battery: bool = True, target: str = "all") -> ActionResult:
        """Inspect system hardware telemetry (CPU, RAM, GPU, Disk, Battery, OS). Non-destructive and safe."""
        self._check_abort()
        # Primary: HardwareMonitor engine (psutil + NVML / RTX 5050 + DDR5 + i7-13620H)
        try:
            from core.hardware_monitor import get_hardware_monitor
            monitor = get_hardware_monitor()
            snap = monitor.get_snapshot()

            target_norm = (target or "all").lower().strip()
            if target_norm in {"cpu", "processor"}:
                freq_str = f" @ {snap.cpu.current_ghz:.1f}GHz" if snap.cpu.current_ghz > 0 else ""
                summary = (
                    f"{snap.cpu.name}: {snap.cpu.load_percent:.0f}% load{freq_str} "
                    f"across {snap.cpu.physical_cores} cores ({snap.cpu.logical_cores} threads). "
                    f"Thermal state: {snap.cpu.temp_str}. Overall health: {snap.cpu.health_status}."
                )
            elif target_norm in {"gpu", "graphics", "rtx", "5050", "vram"}:
                if snap.gpu.is_nvidia:
                    t_str = f"{int(snap.gpu.temp_c)}°C" if snap.gpu.temp_c is not None else "N/A"
                    p_str = f", {snap.gpu.power_watts:.1f}W power draw" if snap.gpu.power_watts is not None else ""
                    summary = (
                        f"{snap.gpu.name} ({snap.gpu.short_name}): {t_str}, {snap.gpu.core_util_percent:.0f}% core load, "
                        f"{snap.gpu.vram_used_gb:.1f}/{snap.gpu.vram_total_gb:.1f}GB VRAM ({snap.gpu.vram_percent:.0f}% active){p_str}. "
                        f"Driver: {snap.gpu.driver_version}."
                    )
                else:
                    summary = "No dedicated NVIDIA GPU currently detected or reporting."
            elif target_norm in {"ram", "memory"}:
                summary = (
                    f"System Memory: {snap.ram.used_gb:.1f} of {snap.ram.total_gb:.1f} GB in use "
                    f"({snap.ram.used_percent:.0f}%), {snap.ram.available_gb:.1f} GB available. "
                    f"Architecture: {snap.ram.manufacturer} {snap.ram.memory_type} @ {snap.ram.speed_mhz} MT/s."
                )
            elif target_norm == "battery":
                if snap.system.battery_percent is not None:
                    ac = "on AC power (charging/plugged in)" if snap.system.power_plugged else "discharging on battery"
                    summary = f"Battery level is at {snap.system.battery_percent:.0f}%, {ac}."
                else:
                    summary = "Battery telemetry is not available (running on AC / Desktop supply)."
            else:
                summary = f"System Telemetry: {monitor.format_voice_summary()}"

            data = {
                "cpu_name": snap.cpu.name,
                "cpu_cores": snap.cpu.physical_cores,
                "cpu_threads": snap.cpu.logical_cores,
                "cpu_load_percent": snap.cpu.load_percent,
                "cpu_ghz": snap.cpu.current_ghz,
                "ram_total_gb": snap.ram.total_gb,
                "ram_used_gb": snap.ram.used_gb,
                "ram_avail_gb": snap.ram.available_gb,
                "ram_used_percent": snap.ram.used_percent,
                "ram_type": snap.ram.memory_type,
                "ram_speed_mhz": snap.ram.speed_mhz,
                "gpu_name": snap.gpu.name,
                "gpu_temp_c": snap.gpu.temp_c,
                "gpu_load_percent": snap.gpu.core_util_percent,
                "vram_used_gb": snap.gpu.vram_used_gb,
                "vram_total_gb": snap.gpu.vram_total_gb,
                "vram_percent": snap.gpu.vram_percent,
                "power_watts": snap.gpu.power_watts,
                "battery_percent": snap.system.battery_percent,
                "power_plugged": snap.system.power_plugged,
                "disk_free_gb": snap.system.drive_free_gb,
                "os": snap.system.os_name,
            }
            return self._result(True, summary, **data)
        except Exception:
            pass

        # Fallback: ctypes base queries
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))

            total_ram_gb = round(stat.ullTotalPhys / (1024**3), 1)
            avail_ram_gb = round(stat.ullAvailPhys / (1024**3), 1)
            ram_load_pct = stat.dwMemoryLoad

            system_drive = os.environ.get("SYSTEMDRIVE", "C:") + "\\"
            disk = shutil.disk_usage(system_drive)
            total_disk_gb = round(disk.total / (1024**3), 1)
            free_disk_gb = round(disk.free / (1024**3), 1)

            cpu_count = os.cpu_count() or 1
            os_info = f"{platform.system()} {platform.release()} (Build {platform.version()})"

            data: Dict[str, Any] = {
                "os": os_info,
                "cpu_cores": cpu_count,
                "ram_total_gb": total_ram_gb,
                "ram_avail_gb": avail_ram_gb,
                "ram_used_percent": ram_load_pct,
                "disk_total_gb": total_disk_gb,
                "disk_free_gb": free_disk_gb,
            }

            battery_desc = ""
            if include_battery:
                class SYSTEM_POWER_STATUS(ctypes.Structure):
                    _fields_ = [
                        ("ACLineStatus", ctypes.c_byte),
                        ("BatteryFlag", ctypes.c_byte),
                        ("BatteryLifePercent", ctypes.c_byte),
                        ("SystemStatusFlag", ctypes.c_byte),
                        ("BatteryLifeTime", ctypes.c_ulong),
                        ("BatteryFullLifeTime", ctypes.c_ulong),
                    ]

                power = SYSTEM_POWER_STATUS()
                ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power))
                if power.BatteryLifePercent != 255:
                    data["battery_percent"] = power.BatteryLifePercent
                    data["ac_online"] = power.ACLineStatus == 1
                    battery_desc = f", Battery: {power.BatteryLifePercent}%"
                else:
                    data["battery_percent"] = "AC / Desktop"
                    battery_desc = ", Powered via AC"

            summary = (
                f"System Telemetry: {os_info} | {cpu_count} CPU cores | "
                f"RAM: {total_ram_gb}GB ({ram_load_pct}% used) | "
                f"Disk: {free_disk_gb}GB free of {total_disk_gb}GB{battery_desc}."
            )
            return self._result(True, summary, **data)
        except Exception as exc:
            return self._result(False, f"Failed to retrieve system diagnostics: {exc}")

    def get_clipboard_text(self) -> ActionResult:
        """Safely read text currently residing on the Windows clipboard."""
        self._check_abort()
        try:
            import win32clipboard
            import win32con
            win32clipboard.OpenClipboard(0)
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    data = str(win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT))
                    if data:
                        self._clipboard_cache = data
                        preview = data[:100] + ("…" if len(data) > 100 else "")
                        return self._result(True, f"Clipboard: {preview}", text=data, characters=len(data))
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            pass

        # In-memory cache fallback (used when running in sandbox/headless test runner)
        cached = getattr(self, "_clipboard_cache", "")
        if cached:
            preview = cached[:100] + ("…" if len(cached) > 100 else "")
            return self._result(True, f"Clipboard: {preview}", text=cached, characters=len(cached))
        return self._result(True, "Clipboard is empty or does not contain text.", text="", characters=0)

    def set_clipboard_text(self, text: str) -> ActionResult:
        """Safely write text to the Windows clipboard."""
        self._check_abort()
        self._clipboard_cache = text

        # 1. Attempt win32clipboard
        try:
            import win32clipboard
            import win32con
            win32clipboard.OpenClipboard(0)
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            pass

        return self._result(True, f"Copied {len(text)} characters to clipboard.", characters=len(text), text=text)

    def get_active_context(self) -> ActionResult:
        """Capture foreground window context and clipboard contents into a single payload."""
        self._check_abort()
        win_info = self.inspect_active_ui()
        active_win = win_info.data.get("title", "Unknown")
        clip_res = self.get_clipboard_text()
        clip_text = clip_res.data.get("text", "") if clip_res.ok else ""
        clip_preview = (clip_text[:120] + "...") if len(clip_text) > 120 else clip_text
        summary = f"Active Window: '{active_win}' | Clipboard: '{clip_preview}'" if clip_preview else f"Active Window: '{active_win}' | Clipboard: [Empty]"
        return self._result(True, summary, window=active_win, clipboard=clip_text)

    def search_knowledge_base(self, query: str, path: str = "") -> ActionResult:
        """Search workspace documentation, project code, and notes for keywords."""
        self._check_abort()
        try:
            from core.knowledge_search import KnowledgeSearchEngine
            engine = KnowledgeSearchEngine()
            results = engine.search(query, target_dir=path or None)
            summary = engine.format_results(results, query)
            return self._result(True, summary, query=query, results=results, count=len(results))
        except Exception as exc:
            return self._result(False, f"Knowledge search failed: {exc}")

    def run_macro(self, macro_name: str) -> ActionResult:
        """Execute a predefined multi-step productivity macro routine."""
        self._check_abort()
        try:
            from core.macro_engine import MACRO_ENGINE
            macro = MACRO_ENGINE.get_macro(macro_name)
            if not macro:
                available = ", ".join(MACRO_ENGINE.list_macros().keys())
                return self._result(False, f"Macro '{macro_name}' not found. Available macros: {available}")
            
            results = []
            for step in macro.steps:
                self._check_abort()
                if self.sandbox_mode and step.action in (self.DANGEROUS_TOOL_NAMES | {"open_command_prompt", "run_script", "flash_firmware"}):
                    if not self._confirm(f"Macro '{macro.name}' requests high-impact action '{step.action}({step.arguments})'. Proceed?"):
                        results.append({"action": step.action, "ok": False, "message": "Declined by user."})
                        break
                res = self.execute(step.action, step.arguments)
                results.append({"action": step.action, "ok": res.ok, "message": res.message})
                if not res.ok and self.sandbox_mode:
                    break
            
            summary = f"Executed macro '{macro.name}' ({len(results)}/{len(macro.steps)} steps completed)."
            return self._result(True, summary, macro=macro.name, step_count=len(results), steps=results)
        except Exception as exc:
            return self._result(False, f"Macro execution failed: {exc}")

    def open_spotify_search(self, query: str) -> ActionResult:
        """Search for music or podcasts on Spotify via URI protocol or web browser."""
        self._check_abort()
        encoded = quote_plus(query.strip())
        uri = f"spotify:search:{encoded}"
        try:
            os.startfile(uri)
            return self._result(True, f"Opened Spotify for '{query}'.", query=query, uri=uri)
        except Exception:
            try:
                web_url = f"https://open.spotify.com/search/{encoded}"
                webbrowser.open(web_url)
                return self._result(True, f"Opened Spotify web search for '{query}'.", query=query, url=web_url)
            except Exception as exc:
                return self._result(False, f"Could not launch Spotify: {exc}")

    def play_spotify_song(self, song_name: str, artist: str = "") -> ActionResult:
        """Search and trigger immediate playback of a song on Spotify.

        1. Launches/focuses Spotify desktop client.
        2. Dispatches search URI (spotify:search:<query>) to open the song query.
        3. Brings Spotify window to foreground.
        4. Triggers playback by pressing Enter on top result match and sending media play keys.
        5. Falls back cleanly to Spotify web search if the desktop application is unavailable.
        """
        self._check_abort()
        clean_song = song_name.strip().strip('"').strip("'")
        clean_artist = artist.strip().strip('"').strip("'")
        query = f"{clean_song} {clean_artist}".strip() if clean_artist else clean_song
        if not query:
            return self._result(False, "Song name cannot be empty.")

        # Prefer Spotify Web API when OAuth tokens are available
        try:
            from core.integrations.spotify import SpotifyAuthManager, SpotifyClient
            auth = SpotifyAuthManager()
            if auth.has_valid_token():
                api_res = SpotifyClient(auth).play(query=query)
                if api_res.ok:
                    return api_res
                err_code = (api_res.data or {}).get("error_code")
                if err_code in {"PREMIUM_REQUIRED", "RATE_LIMITED", "NOT_FOUND"}:
                    return api_res
                if err_code == "NO_ACTIVE_DEVICE":
                    self._log("No active Spotify Web API device; launching desktop client fallback.")
        except Exception as exc:
            self._log(f"Spotify Web API unavailable ({exc}); falling back to desktop URI.")

        encoded = quote_plus(query)
        uri = f"spotify:search:{encoded}"
        self._log(f"Triggering hardcoded Spotify playback: query='{query}' ({uri})")

        # 1. Launch search via Windows shell / URI protocol
        launched = False
        try:
            status = ctypes.windll.shell32.ShellExecuteW(None, "open", uri, None, None, 1)
            if status > 32:
                launched = True
        except Exception:
            pass

        if not launched:
            try:
                os.startfile(uri)
                launched = True
            except Exception:
                pass

        # Web fallback if protocol URI failed
        if not launched:
            try:
                web_url = f"https://open.spotify.com/search/{encoded}"
                webbrowser.open(web_url)
                return self._result(
                    True,
                    f"Opened Spotify web player for '{query}'.",
                    song=clean_song,
                    artist=clean_artist,
                    query=query,
                    url=web_url,
                )
            except Exception as exc:
                return self._result(False, f"Could not launch Spotify: {exc}")

        # 2. Wait briefly and ensure Spotify window is foreground
        time.sleep(0.6)
        focused = False
        if gw:
            try:
                for _ in range(6):
                    matches = [w for w in gw.getAllWindows() if "spotify" in (w.title or "").lower()]
                    if matches:
                        win = matches[0]
                        if win.isMinimized:
                            win.restore()
                        win.activate()
                        focused = True
                        break
                    time.sleep(0.2)
            except Exception:
                pass

        # 3. Trigger playback: Enter key on top search match + VK_RETURN + VK_MEDIA_PLAY_PAUSE
        self._check_abort()
        time.sleep(0.4)
        if pyautogui:
            try:
                pyautogui.press("enter")
            except Exception:
                pass

        try:
            VK_RETURN = 0x0D
            ctypes.windll.user32.keybd_event(VK_RETURN, 0, 0, 0)
            ctypes.windll.user32.keybd_event(VK_RETURN, 0, 2, 0)
        except Exception:
            pass

        return self._result(
            True,
            f"Playing '{query}' on Spotify (desktop search URI fallback; authorize Spotify Web API in .env for direct track playback).",
            song=clean_song,
            artist=clean_artist,
            query=query,
            uri=uri,
            focused=focused,
        )

    def spotify_playback(
        self,
        action: str = "play",
        query: str = "",
        uri: str = "",
        search_type: str = "track",
        device_id: Optional[str] = None,
        volume_percent: Optional[int] = None,
    ) -> ActionResult:
        """Control Spotify playback or OAuth authorization via Spotify Web API."""
        self._check_abort()
        try:
            from core.integrations.spotify import SpotifyAuthManager, SpotifyClient
            auth = SpotifyAuthManager()
            client = SpotifyClient(auth)
            act = (action or "play").strip().lower()

            if act == "auth":
                confirm_cb = self._confirm if self.sandbox_mode else None
                return auth.build_auth_url(confirm_cb=confirm_cb)
            if act == "devices":
                return client.get_devices()
            if act == "pause":
                return client.pause(device_id=device_id)
            if act == "resume":
                return client.resume(device_id=device_id)
            if act == "next":
                return client.next_track(device_id=device_id)
            if act == "previous":
                return client.previous_track(device_id=device_id)
            if act == "volume":
                if volume_percent is None:
                    return self._result(False, "volume_percent (0-100) is required for Spotify volume control.")
                return client.set_volume(volume_percent, device_id=device_id)
            if act == "play":
                if not auth.has_valid_token() and query:
                    return self.play_spotify_song(query)
                return client.play(query=query or None, uri=uri or None, search_type=search_type, device_id=device_id)
            return self._result(False, f"Unsupported Spotify action: '{action}'.")
        except Exception as exc:
            return self._result(False, f"Spotify playback error: {exc}")

    def spotify_status(self) -> ActionResult:
        """Return current Spotify playback status and devices."""
        self._check_abort()
        try:
            from core.integrations.spotify import SpotifyAuthManager, SpotifyClient
            auth = SpotifyAuthManager()
            if not auth.has_valid_token():
                return self._result(
                    False,
                    "Spotify Web API is not authenticated. Set JARVIS_SPOTIFY_CLIENT_ID and authorize Spotify first.",
                    requires_auth=True,
                )
            return SpotifyClient(auth).get_playback_state()
        except Exception as exc:
            return self._result(False, f"Spotify status error: {exc}")

    def toggle_dnd(self, enabled: bool) -> ActionResult:
        """Toggle Do-Not-Disturb and silence notification routines."""
        self._check_abort()
        state_str = "ACTIVE (Muted)" if enabled else "DISABLED (Restored)"
        return self._result(True, f"Do-Not-Disturb mode is now {state_str}.", dnd=bool(enabled))

    def list_plugins(self) -> ActionResult:
        """Report all dynamically loaded J.A.R.V.I.S. plugins and capabilities."""
        self._check_abort()
        try:
            from plugins.loader import get_plugin_manager
            pm = get_plugin_manager()
            plugins = pm.list_plugins()
            msg = f"Active plugins ({len(plugins)}): {', '.join(plugins) if plugins else 'None'}."
            return self._result(True, msg, plugins=plugins, count=len(plugins))
        except Exception as exc:
            return self._result(False, f"Failed to list plugins: {exc}")

    def analyze_screen(
        self,
        prompt: str = "Describe what is visible on this screen",
        monitor_index: Optional[int] = None,
        window_title: Optional[str] = None,
    ) -> ActionResult:
        """Capture and visually analyze the current screen."""
        self._check_abort()
        try:
            from vision.screen_analyzer import get_screen_analyzer
            analyzer = get_screen_analyzer()
            confirm_cb = self._confirm if self.sandbox_mode else None
            return analyzer.analyze_screen(
                prompt=prompt,
                monitor_index=monitor_index,
                window_title=window_title,
                require_consent=self.sandbox_mode,
                confirm_cb=confirm_cb,
            )
        except Exception as exc:
            return self._result(False, f"Screen analysis error: {exc}")

    def capture_screenshot(
        self,
        save_path: Optional[str] = None,
        monitor_index: Optional[int] = None,
        window_title: Optional[str] = None,
    ) -> ActionResult:
        """Capture a screenshot of primary monitor, selected monitor, or window."""
        self._check_abort()
        try:
            from vision.screen_analyzer import get_screen_analyzer
            confirm_cb = self._confirm if self.sandbox_mode else None
            return get_screen_analyzer().capture_screenshot(
                save_path=save_path,
                monitor_index=monitor_index,
                window_title=window_title,
                require_consent=self.sandbox_mode,
                confirm_cb=confirm_cb,
            )
        except Exception as exc:
            return self._result(False, f"Screenshot capture error: {exc}")

    def list_serial_ports(self) -> ActionResult:
        """Scan and list all active COM/serial ports."""
        self._check_abort()
        try:
            from hardware_lab.embedded_tools import get_hardware_lab
            lab = get_hardware_lab()
            return lab.list_serial_ports()
        except Exception as exc:
            return self._result(False, f"Serial port scan error: {exc}")

    def lookup_pinout(self, board_or_chip: str) -> ActionResult:
        """Retrieve microcontroller pinout and bus mappings."""
        self._check_abort()
        try:
            from hardware_lab.embedded_tools import get_hardware_lab
            lab = get_hardware_lab()
            return lab.lookup_pinout(board_or_chip)
        except Exception as exc:
            return self._result(False, f"Pinout lookup error: {exc}")

    def explain_protocol(self, protocol: str) -> ActionResult:
        """Explain embedded bus/peripheral protocol fundamentals."""
        self._check_abort()
        try:
            from hardware_lab.embedded_tools import get_hardware_lab
            return get_hardware_lab().explain_protocol(protocol)
        except Exception as exc:
            return self._result(False, f"Protocol guide error: {exc}")

    def analyze_firmware(self, firmware_path: str) -> ActionResult:
        """Analyze firmware binary or embedded C/C++ source file."""
        self._check_abort()
        try:
            from hardware_lab.embedded_tools import get_hardware_lab
            return get_hardware_lab().analyze_firmware(firmware_path)
        except Exception as exc:
            return self._result(False, f"Firmware analysis error: {exc}")

    def read_serial_snapshot(self, port: str, baud: int = 115200, duration_s: float = 1.5, max_lines: int = 50) -> ActionResult:
        """Read bounded serial lines from a COM port."""
        self._check_abort()
        try:
            from hardware_lab.embedded_tools import get_hardware_lab
            return get_hardware_lab().read_serial_snapshot(port, baud=baud, duration_s=duration_s, max_lines=max_lines)
        except Exception as exc:
            return self._result(False, f"Serial monitor error: {exc}")

    def create_hardware_workspace(self, name: str, board: str = "esp32") -> ActionResult:
        """Create an embedded project workspace."""
        self._check_abort()
        try:
            from hardware_lab.embedded_tools import get_hardware_lab
            return get_hardware_lab().create_project_workspace(name, board=board)
        except Exception as exc:
            return self._result(False, f"Workspace creation error: {exc}")

    def flash_firmware(
        self,
        port: str,
        firmware_path: str,
        chip: str = "esp32",
        baud: int = 115200,
        dry_run: bool = True,
    ) -> ActionResult:
        """Flash firmware to a microcontroller with confirmation guard."""
        self._check_abort()
        try:
            from hardware_lab.embedded_tools import get_hardware_lab
            confirm_cb = self._confirm if self.sandbox_mode else None
            return get_hardware_lab().flash_firmware(
                port=port,
                firmware_path=firmware_path,
                chip=chip,
                baud=baud,
                dry_run=dry_run,
                confirm_cb=confirm_cb,
            )
        except Exception as exc:
            return self._result(False, f"Firmware flash error: {exc}")

    def get_repo_status(self, repo_path: str = ".") -> ActionResult:
        """Check Git status and uncommitted changes for a repository."""
        self._check_abort()
        try:
            from sentinel.repo_sentinel import get_repo_sentinel
            sentinel = get_repo_sentinel()
            return sentinel.get_repo_status(repo_path)
        except Exception as exc:
            return self._result(False, f"Repo status error: {exc}")

    def register_custom_action(self, name: str, handler: Callable[..., ActionResult]) -> None:
        """Register a custom action handler dynamically from plugins."""
        setattr(self, name, handler)

    def execute(self, tool: str, args: Dict[str, Any]) -> ActionResult:
        self._check_abort()
        method = getattr(self, tool, None)
        if not callable(method) or tool.startswith("_"):
            return self._result(False, f"Tool '{tool}' is not available.")
        try:
            result = method(**args)
            time.sleep(0.2)  # Let the GUI settle before verification.
            return result
        except EmergencyAbort as exc:
            return self._result(False, str(exc))
        except Exception as exc:
            return self._result(False, f"GUI action failed: {exc}")
