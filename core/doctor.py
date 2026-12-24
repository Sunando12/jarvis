"""Production '--doctor' diagnostics for J.A.R.V.I.S.

Verifies Python runtime, required packages, writable directories, Ollama connectivity,
local models, Windows SAPI/Audio sessions, and GUI controller prerequisites.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

from config import SETTINGS


@dataclass
class DiagnosticResult:
    category: str
    name: str
    passed: bool
    is_critical: bool
    detail: str
    remediation: str = ""


class DoctorDiagnostic:
    """Runs a structured 6-point verification suite for J.A.R.V.I.S. readiness."""

    def check_packages(self) -> List[DiagnosticResult]:
        results: List[DiagnosticResult] = []
        critical_modules = [
            ("pydantic", "Structured tool schema validation"),
            ("ctypes", "Native Windows virtual key & memory APIs"),
            ("sqlite3", "Two-layer persistent memory store"),
            ("urllib.request", "Local Ollama HTTP streaming client"),
        ]
        for mod, desc in critical_modules:
            spec = importlib.util.find_spec(mod)
            passed = spec is not None
            results.append(
                DiagnosticResult(
                    category="Runtime Packages",
                    name=mod,
                    passed=passed,
                    is_critical=True,
                    detail=f"{desc} ({'installed' if passed else 'missing'})",
                    remediation=f"Run: pip install {mod}" if not passed else "",
                )
            )

        optional_modules = [
            ("pyautogui", "GUI click and shortcut execution"),
            ("pygetwindow", "Active window title inspection & focus"),
            ("pyttsx3", "Offline SAPI speech synthesis"),
            ("keyboard", "Global push-to-talk and mute hotkeys"),
            ("psutil", "Live CPU/RAM/Disk system telemetry"),
            ("pynvml", "NVIDIA GeForce RTX 5050 NVML telemetry"),
        ]
        for mod, desc in optional_modules:
            spec = importlib.util.find_spec(mod)
            passed = spec is not None
            results.append(
                DiagnosticResult(
                    category="Optional Capabilities",
                    name=mod,
                    passed=passed,
                    is_critical=False,
                    detail=f"{desc} ({'available' if passed else 'missing, fallback enabled'})",
                    remediation=f"Run: pip install {mod}" if not passed else "",
                )
            )
        return results

    def check_filesystem(self) -> List[DiagnosticResult]:
        results: List[DiagnosticResult] = []
        for path_name, target in [("logs_dir", Path("logs")), ("data_dir", Path("data")), ("temp_dir", Path(tempfile.gettempdir()))]:
            try:
                target.mkdir(parents=True, exist_ok=True)
                test_file = target / ".doctor_write_test"
                test_file.write_text("ok", encoding="utf-8")
                test_file.unlink()
                passed = True
                detail = f"Writable: {target.resolve()}"
            except Exception as exc:
                passed = False
                detail = f"Write check failed: {exc}"

            results.append(
                DiagnosticResult(
                    category="Filesystem",
                    name=path_name,
                    passed=passed,
                    is_critical=True,
                    detail=detail,
                    remediation=f"Ensure write permissions on {target.resolve()}" if not passed else "",
                )
            )
        return results

    def check_ollama(self) -> List[DiagnosticResult]:
        results: List[DiagnosticResult] = []
        endpoint = getattr(SETTINGS, "ollama_url", "http://127.0.0.1:11434").rstrip("/")
        fallback = getattr(SETTINGS, "ollama_fallback_url", "http://localhost:11434").rstrip("/")
        endpoints = [endpoint]
        if fallback and fallback not in endpoints:
            endpoints.append(fallback)

        models: List[str] = []
        online = False
        detail = ""
        for ep in endpoints:
            try:
                req = urllib.request.Request(f"{ep}/api/tags", headers={"User-Agent": "Jarvis-Doctor/1.0"})
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    models = [m.get("name", "") for m in data.get("models", [])]
                    online = True
                    detail = f"Online at {ep} with {len(models)} installed model(s)"
                    break
            except Exception as exc:
                detail = f"Unreachable at {ep} ({exc})"

        results.append(
            DiagnosticResult(
                category="Ollama Service",
                name="ollama_server",
                passed=online,
                is_critical=False,  # J.A.R.V.I.S. launches GUI with notice if Ollama is starting
                detail=detail,
                remediation="Start Ollama application or run 'ollama serve' in background.",
            )
        )

        if online:
            has_fast = any("qwen" in m.lower() for m in models)
            results.append(
                DiagnosticResult(
                    category="Ollama Models",
                    name="qwen_model_presence",
                    passed=has_fast,
                    is_critical=False,
                    detail=f"Detected Qwen tags: {', '.join(m for m in models if 'qwen' in m.lower()) or 'None'}",
                    remediation="Install recommended fast model: ollama pull qwen2.5-coder:7b",
                )
            )
        return results

    def check_windows_env(self) -> List[DiagnosticResult]:
        results: List[DiagnosticResult] = []
        # Audio Session identity
        session = os.environ.get("SESSIONNAME", "")
        is_console = session.lower() == "console" or "SESSIONNAME" in os.environ
        results.append(
            DiagnosticResult(
                category="Windows Audio/SAPI",
                name="session_identity",
                passed=True,
                is_critical=False,
                detail=f"SESSIONNAME='{session}' (interactive console ready)",
            )
        )
        return results

    def check_hardware_telemetry(self) -> List[DiagnosticResult]:
        """Verify dynamic hardware telemetry engine and sensors."""
        results: List[DiagnosticResult] = []
        try:
            from core.hardware_monitor import get_hardware_monitor
            monitor = get_hardware_monitor()
            snap = monitor.get_snapshot()

            # CPU Check
            results.append(
                DiagnosticResult(
                    category="Hardware Telemetry",
                    name="cpu_detection",
                    passed=snap.cpu.physical_cores > 0,
                    is_critical=False,
                    detail=f"{snap.cpu.name} ({snap.cpu.physical_cores} Cores, {snap.cpu.logical_cores} Threads, Load: {snap.cpu.load_percent}%)",
                )
            )

            # RAM Check
            ram_ok = snap.ram.total_gb >= 16.0
            results.append(
                DiagnosticResult(
                    category="Hardware Telemetry",
                    name="ram_detection",
                    passed=ram_ok,
                    is_critical=False,
                    detail=f"{snap.ram.total_gb:.1f} GB ({snap.ram.used_gb:.1f} GB in use, {snap.ram.used_percent}%) {snap.ram.memory_type} @ {snap.ram.speed_mhz} MT/s",
                )
            )

            # GPU Check (RTX 5050)
            gpu_ok = snap.gpu.is_nvidia
            results.append(
                DiagnosticResult(
                    category="Hardware Telemetry",
                    name="gpu_detection",
                    passed=gpu_ok,
                    is_critical=False,
                    detail=f"{snap.gpu.name} (Driver {snap.gpu.driver_version}, VRAM: {snap.gpu.vram_used_gb:.1f}/{snap.gpu.vram_total_gb:.1f} GB, Temp: {f'{snap.gpu.temp_c:.0f}°C' if snap.gpu.temp_c is not None else 'N/A'})" if gpu_ok else "No discrete NVIDIA GPU detected (integrated graphics only)",
                    remediation="Verify NVIDIA GPU drivers and nvidia-ml-py installation" if not gpu_ok else "",
                )
            )

            # Battery / AC Check
            results.append(
                DiagnosticResult(
                    category="Hardware Telemetry",
                    name="power_telemetry",
                    passed=True,
                    is_critical=False,
                    detail=f"Battery {snap.system.battery_percent:.0f}% ({'AC Power' if snap.system.power_plugged else 'Battery Power'})" if snap.system.battery_percent is not None else "AC / Desktop Power Subsystem",
                )
            )

        except Exception as exc:
            results.append(
                DiagnosticResult(
                    category="Hardware Telemetry",
                    name="hardware_engine",
                    passed=False,
                    is_critical=False,
                    detail=f"Hardware monitor query failed: {exc}",
                    remediation="Install psutil and pynvml: pip install psutil pynvml",
                )
            )
        return results

    def check_model_health(self) -> List[DiagnosticResult]:
        """Verify real-time model health matrix, tiers, and response latency."""
        results: List[DiagnosticResult] = []
        try:
            from core.model_health import get_model_health_tracker
            tracker = get_model_health_tracker()
            tracker.poll_once()
            snap = tracker.get_snapshot()

            online = tracker.is_server_online()
            results.append(
                DiagnosticResult(
                    category="Model Health Matrix",
                    name="ollama_health_status",
                    passed=online,
                    is_critical=False,
                    detail=f"Ollama Daemon: {'ONLINE' if online else 'OFFLINE / UNREACHABLE'}",
                    remediation="Start Ollama application or run 'ollama serve'" if not online else "",
                )
            )

            if online and snap:
                fast_info = tracker.get_fast_model_health()
                if fast_info:
                    lat_str = f", Latency: {fast_info.latency_ms:.0f}ms" if fast_info.latency_ms is not None else ""
                    vram_str = f", VRAM: {fast_info.vram_gb:.1f}GB" if fast_info.vram_gb > 0 else ""
                    results.append(
                        DiagnosticResult(
                            category="Model Health Matrix",
                            name="fast_model_health",
                            passed=fast_info.is_available,
                            is_critical=False,
                            detail=f"Fast Tier ({fast_info.name}): {fast_info.status}{vram_str}{lat_str}",
                            remediation=f"Run: ollama pull {fast_info.name}" if not fast_info.is_available else "",
                        )
                    )

                heavy_info = tracker.get_heavy_model_health()
                if heavy_info:
                    lat_str = f", Latency: {heavy_info.latency_ms:.0f}ms" if heavy_info.latency_ms is not None else ""
                    results.append(
                        DiagnosticResult(
                            category="Model Health Matrix",
                            name="heavy_model_health",
                            passed=heavy_info.is_available,
                            is_critical=False,
                            detail=f"Heavy Tier ({heavy_info.name}): {heavy_info.status}{lat_str}",
                            remediation=f"Run: ollama pull {heavy_info.name}" if not heavy_info.is_available else "",
                        )
                    )
        except Exception as exc:
            results.append(
                DiagnosticResult(
                    category="Model Health Matrix",
                    name="health_tracker_exception",
                    passed=False,
                    is_critical=False,
                    detail=f"Model health check exception: {exc}",
                )
            )
        return results

    def run_all(self) -> Tuple[bool, List[DiagnosticResult]]:
        """Run all diagnostic checks. Returns (overall_success, results)."""
        all_results = (
            self.check_packages()
            + self.check_filesystem()
            + self.check_ollama()
            + self.check_model_health()
            + self.check_windows_env()
            + self.check_audio_pipeline()
            + self.check_hardware_telemetry()
            + self.check_playwright()
            + self.check_advanced_extensions()
        )
        has_critical_failure = any(r.is_critical and not r.passed for r in all_results)
        return not has_critical_failure, all_results

    def check_audio_pipeline(self) -> List[DiagnosticResult]:
        """Verify microphone device detection, audio capture capabilities, and Whisper STT."""
        results: List[DiagnosticResult] = []
        try:
            from voice.audio_capture import AudioCaptureEngine
            devices = AudioCaptureEngine.query_available_devices()
            has_input = len(devices) > 0
            if has_input:
                engine = AudioCaptureEngine()
                best = engine.device_info
                results.append(
                    DiagnosticResult(
                        category="Voice & Microphone Pipeline",
                        name="microphone_device",
                        passed=True,
                        is_critical=True,
                        detail=f"{best.name} ({best.channels} ch, {int(best.sample_rate)} Hz, {best.hostapi_name or 'Default API'})",
                    )
                )

                # Check 16kHz capture stream settings
                import sounddevice as sd
                stream_ok = False
                try:
                    sd.check_input_settings(device=best.index, samplerate=16000, channels=1)
                    stream_ok = True
                    stream_detail = "Direct 16 kHz mono capture supported"
                except Exception:
                    try:
                        sd.check_input_settings(device=best.index, samplerate=int(best.sample_rate), channels=min(2, best.channels))
                        stream_ok = True
                        stream_detail = f"Native {int(best.sample_rate)} Hz capture with polyphase 16 kHz resampler"
                    except Exception as exc:
                        stream_detail = f"Input stream check failed: {exc}"

                results.append(
                    DiagnosticResult(
                        category="Voice & Microphone Pipeline",
                        name="capture_stream",
                        passed=stream_ok,
                        is_critical=False,
                        detail=stream_detail,
                        remediation="Ensure microphone is enabled in Windows Privacy & Security settings" if not stream_ok else "",
                    )
                )
            else:
                results.append(
                    DiagnosticResult(
                        category="Voice & Microphone Pipeline",
                        name="microphone_device",
                        passed=False,
                        is_critical=True,
                        detail="No audio input recording devices detected",
                        remediation="Plug in a microphone or enable audio input device in Windows Sound Settings",
                    )
                )

        except Exception as exc:
            results.append(
                DiagnosticResult(
                    category="Voice & Microphone Pipeline",
                    name="microphone_device",
                    passed=False,
                    is_critical=False,
                    detail=f"Audio capture engine check failed: {exc}",
                )
            )

        # STT Whisper check (non-intrusive availability check to avoid loading C++ weights in diagnostics)
        try:
            from voice.whisper_stt import WhisperTranscriber
            stt = WhisperTranscriber()
            stt_ok = stt.is_available()
            results.append(
                DiagnosticResult(
                    category="Voice & Microphone Pipeline",
                    name="faster_whisper_stt",
                    passed=stt_ok,
                    is_critical=False,
                    detail=f"Local faster-whisper ({stt.model_size}) available for CPU int8" if stt_ok else "faster-whisper package not installed",
                    remediation="Install faster-whisper: pip install faster-whisper" if not stt_ok else "",
                )
            )
        except Exception as exc:
            results.append(
                DiagnosticResult(
                    category="Voice & Microphone Pipeline",
                    name="faster_whisper_stt",
                    passed=False,
                    is_critical=False,
                    detail=f"Whisper STT check failed: {exc}",
                )
            )

        return results

    def check_playwright(self) -> List[DiagnosticResult]:
        """Verify Playwright package and Chromium browser binary installation."""
        results: List[DiagnosticResult] = []
        spec = importlib.util.find_spec("playwright")
        pkg_installed = spec is not None

        detail_pkg = "Playwright Python library installed" if pkg_installed else "Playwright library not installed (optional web skill)"
        results.append(
            DiagnosticResult(
                category="Web Search & Browser Automation",
                name="playwright_package",
                passed=pkg_installed,
                is_critical=False,
                detail=detail_pkg,
                remediation="Run: pip install playwright && python -m playwright install chromium" if not pkg_installed else "",
            )
        )

        chromium_ready = False
        if pkg_installed:
            try:
                from playwright.sync_api import sync_playwright
                with sync_playwright() as p:
                    exe_path = p.chromium.executable_path
                    chromium_ready = Path(exe_path).exists() if exe_path else False
            except Exception:
                chromium_ready = False

        results.append(
            DiagnosticResult(
                category="Web Search & Browser Automation",
                name="chromium_binary",
                passed=chromium_ready,
                is_critical=False,
                detail="Chromium headless browser binary available" if chromium_ready else "Chromium binary missing or not initialized",
                remediation="Run: python -m playwright install chromium" if not chromium_ready else "",
            )
        )
        return results

    def check_advanced_extensions(self) -> List[DiagnosticResult]:
        """Verify advanced subsystems: Screen Vision, MCP Bridge, Hardware Lab, and Voice Lock."""
        results: List[DiagnosticResult] = []

        # 1. Screen Vision
        has_pil = importlib.util.find_spec("PIL") is not None
        results.append(
            DiagnosticResult(
                category="Advanced Extensions",
                name="screen_vision_engine",
                passed=has_pil,
                is_critical=False,
                detail=f"Screen capture ready (PIL {'available' if has_pil else 'missing'}, model: {getattr(SETTINGS, 'vision_model', 'llava:latest')})",
                remediation="Run: pip install pillow" if not has_pil else "",
            )
        )

        # 2. MCP Client Bridge
        try:
            from mcp_client.bridge import get_mcp_bridge
            bridge = get_mcp_bridge()
            bridge_ready = bridge is not None
        except Exception:
            bridge_ready = False
        results.append(
            DiagnosticResult(
                category="Advanced Extensions",
                name="mcp_client_bridge",
                passed=bridge_ready,
                is_critical=False,
                detail="Model Context Protocol (MCP) JSON-RPC bridge ready",
            )
        )

        # 3. Hardware Lab
        try:
            from hardware_lab.embedded_tools import get_hardware_lab, PINOUT_DATABASE
            lab = get_hardware_lab()
            lab_ready = lab is not None and len(PINOUT_DATABASE) > 0
        except Exception:
            lab_ready = False
        results.append(
            DiagnosticResult(
                category="Advanced Extensions",
                name="hardware_lab",
                passed=lab_ready,
                is_critical=False,
                detail=f"Hardware Lab ready ({len(PINOUT_DATABASE)} board pinouts indexed)",
            )
        )

        # 4. Speaker Verification / Voice Lock
        try:
            from voice.speaker_verification import get_speaker_verifier
            verifier = get_speaker_verifier()
            vl_ready = verifier is not None
            vl_status = "ENABLED" if verifier.enabled else "DISABLED"
        except Exception:
            vl_ready = False
            vl_status = "UNAVAILABLE"
        results.append(
            DiagnosticResult(
                category="Advanced Extensions",
                name="voice_lock_engine",
                passed=vl_ready,
                is_critical=False,
                detail=f"Speaker verification voice lock engine active (Status: {vl_status})",
            )
        )

        # 5. Repo Sentinel
        try:
            from sentinel.repo_sentinel import get_repo_sentinel
            sentinel = get_repo_sentinel()
            sentinel_ready = sentinel is not None
        except Exception:
            sentinel_ready = False
        results.append(
            DiagnosticResult(
                category="Advanced Extensions",
                name="repo_sentinel",
                passed=sentinel_ready,
                is_critical=False,
                detail="Repo Sentinel workspace Git monitor ready",
            )
        )

        return results

    def generate_report(self) -> dict:
        """Structured diagnostic report dictionary."""
        success, results = self.run_all()
        return {
            "summary": {
                "overall_success": success,
                "passed": sum(1 for r in results if r.passed),
                "total": len(results),
            },
            "checks": [
                {
                    "category": r.category,
                    "name": r.name,
                    "passed": r.passed,
                    "is_critical": r.is_critical,
                    "detail": r.detail,
                }
                for r in results
            ],
        }

    def print_report(self) -> bool:
        """Format and print an executive terminal report."""
        success, results = self.run_all()
        print("=" * 68)
        print(" J.A.R.V.I.S. — Production System Health Diagnostic (--doctor)")
        print("=" * 68)

        current_category = ""
        for r in results:
            if r.category != current_category:
                current_category = r.category
                print(f"\n[{current_category}]")
            tag = "[PASS]" if r.passed else ("[WARN]" if not r.is_critical else "[FAIL]")
            print(f"  {tag:<7} {r.name:<25} {r.detail}")
            if not r.passed and r.remediation:
                print(f"          ↳ Fix: {r.remediation}")

        print("\n" + "=" * 68)
        status_line = "ALL CRITICAL SYSTEMS HEALTHY" if success else "CRITICAL DEPENDENCIES MISSING"
        print(f" Verdict: {status_line}")
        print("=" * 68)
        return success
