"""Productivity Plugin for J.A.R.V.I.S.: Quick Notes & Background Timers."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Type
from pydantic import BaseModel, Field

from gui_controller import ActionResult
from plugins.base import BasePlugin


# ── Schemas ─────────────────────────────────────────────────────────────
class QuickNoteArgs(BaseModel):
    text: str = Field(..., min_length=1, description="Note or thought content to persist")


class ListNotesArgs(BaseModel):
    limit: int = Field(default=5, ge=1, le=50, description="Maximum number of recent notes to return")


class SetTimerArgs(BaseModel):
    minutes: float = Field(..., gt=0, le=1440, description="Duration in minutes before timer fires")
    label: str = Field(default="Timer", description="Label or description for the timer reminder")


# ── Plugin Implementation ───────────────────────────────────────────────
class ProductivityPlugin(BasePlugin):
    name = "productivity_plugin"
    description = "Quick timestamped note taking and background desktop timers"
    version = "1.0.0"

    def __init__(
        self,
        log_callback: Callable[[str], None] = lambda _: None,
        hud_notify: Optional[Callable[[str, str], None]] = None,
        speak_callback: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(log_callback)
        self.hud_notify = hud_notify
        self.speak = speak_callback
        self.notes_file = Path("data") / "quick_notes.jsonl"
        self._active_timers: List[threading.Thread] = []

    def quick_note(self, text: str) -> ActionResult:
        """Save a quick note to persistent storage."""
        try:
            self.notes_file.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "timestamp": time.time(),
                "time_str": time.strftime("%Y-%m-%d %H:%M:%S"),
                "note": text.strip(),
            }
            with open(self.notes_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
            msg = f"Saved note: \"{text.strip()}\""
            self.log(msg)
            return ActionResult(True, msg, data={"note": entry})
        except Exception as exc:
            return ActionResult(False, f"Failed to save note: {exc}", data={})

    def list_notes(self, limit: int = 5) -> ActionResult:
        """Retrieve recent quick notes."""
        if not self.notes_file.exists():
            return ActionResult(True, "No notes saved yet.", data={"notes": [], "count": 0})
        try:
            with open(self.notes_file, "r", encoding="utf-8") as f:
                lines = [line.strip() for line in f if line.strip()]
            records = [json.loads(line) for line in lines[-limit:]]
            records.reverse()
            summary = f"Found {len(records)} recent note(s):\n" + "\n".join(
                f"• [{r.get('time_str', '')}] {r.get('note', '')}" for r in records
            )
            return ActionResult(True, summary, data={"notes": records, "count": len(records)})
        except Exception as exc:
            return ActionResult(False, f"Failed to read notes: {exc}", data={})

    def set_timer(self, minutes: float, label: str = "Timer") -> ActionResult:
        """Start a non-blocking background timer that alerts upon completion."""
        seconds = max(1.0, float(minutes) * 60.0)

        def _timer_worker() -> None:
            time.sleep(seconds)
            alert_msg = f"Timer complete: '{label}' ({minutes:.1f} min elapsed)."
            self.log(alert_msg)
            if self.hud_notify:
                self.hud_notify("TIMER", alert_msg)
            if self.speak:
                self.speak(f"Sir, your timer for {label} has finished.")

        t = threading.Thread(target=_timer_worker, daemon=True, name=f"Timer_{label}")
        t.start()
        self._active_timers.append(t)
        return ActionResult(
            True,
            f"Timer set for {minutes:.1f} minute(s) ({label}). I will notify you when complete.",
            data={"duration_minutes": minutes, "label": label},
        )

    def get_tools(self) -> List[Tuple[str, Type[BaseModel], Callable[..., ActionResult], bool]]:
        return [
            ("quick_note", QuickNoteArgs, self.quick_note, False),
            ("list_notes", ListNotesArgs, self.list_notes, False),
            ("set_timer", SetTimerArgs, self.set_timer, False),
        ]

    def get_intent_patterns(self) -> List[Tuple[str, str, float, str, Dict[str, Any]]]:
        return [
            (r"\b(?:take a note|save note|note that|quick note)\s+(.+)$", "quick_note", 0.98, "quick_note", {}),
            (r"\b(?:list notes|show notes|read notes|my notes)\b", "list_notes", 0.98, "list_notes", {}),
        ]
