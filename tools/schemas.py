"""Pydantic schemas for strictly validated J.A.R.V.I.S. tool arguments."""
from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class InspectUIArgs(BaseModel):
    """Inspect the foreground window title and visible control elements."""
    pass


class OpenAppArgs(BaseModel):
    """Open a registered Windows desktop application or shortcut."""
    name: str = Field(..., description="Application name or alias, e.g. 'notepad', 'calculator', 'spotify'")


class OpenWebsiteArgs(BaseModel):
    """Open a URL or configured website alias directly in the browser."""
    url_or_alias: str = Field(..., description="Website name alias or full URL (e.g. 'youtube', 'https://github.com')")
    browser: Literal["default", "chrome"] = Field(default="default", description="Browser to use")


class SearchWebArgs(BaseModel):
    """Perform a web search using the default or Chrome browser."""
    query: str = Field(..., min_length=1, description="Web search query string")
    browser: Literal["default", "chrome"] = Field(default="default", description="Browser to use")


class FocusWindowArgs(BaseModel):
    """Bring a specific window to the foreground by matching title substring."""
    title_contains: str = Field(..., min_length=1, description="Substring of the target window title")


class ArrangeWindowsArgs(BaseModel):
    """Snap or maximize/minimize the currently active window."""
    direction: Literal["left", "right", "maximize", "minimize"] = Field(..., description="Window snap direction")


class AdjustVolumeArgs(BaseModel):
    """Adjust system master volume by percentage steps."""
    delta_percent: int = Field(..., ge=-100, le=100, description="Volume step delta (+5, -10, etc.)")


class ClickUIElementArgs(BaseModel):
    """Click a verified screen coordinate."""
    x: int = Field(..., ge=0, description="X pixel coordinate on primary display")
    y: int = Field(..., ge=0, description="Y pixel coordinate on primary display")
    clicks: int = Field(default=1, ge=1, le=3, description="Number of clicks (1 for single, 2 for double)")


class TypeInAppArgs(BaseModel):
    """Type text into the currently active control."""
    text: str = Field(..., min_length=1, description="Text string to type")


class PressShortcutArgs(BaseModel):
    """Press a keyboard hotkey chord."""
    keys: List[str] = Field(..., min_length=1, description="List of key names, e.g. ['ctrl', 'c']")


class RunScriptArgs(BaseModel):
    """Execute a local user script under explicit user confirmation guard."""
    script_path: str = Field(..., min_length=1, description="Path to script file")
    dry_run: bool = Field(default=False, description="Whether to simulate execution without changing system state")


class CloseWindowArgs(BaseModel):
    """Close the active window (requires confirmation)."""
    confirm: bool = Field(default=True, description="Confirmation flag")


class DeleteFocusedItemArgs(BaseModel):
    """Delete the selected item (requires confirmation)."""
    confirm: bool = Field(default=True, description="Confirmation flag")


class SubmitFocusedFormArgs(BaseModel):
    """Send or submit the currently focused form (requires confirmation)."""
    confirm: bool = Field(default=True, description="Confirmation flag")


class MediaControlArgs(BaseModel):
    """Control media playback on Windows."""
    action: Literal["play_pause", "next", "previous", "stop", "volume_up", "volume_down", "mute"] = Field(
        ..., description="Media command to execute"
    )


class SystemInfoArgs(BaseModel):
    """Retrieve non-destructive system diagnostics (CPU, RAM, GPU, disk, battery, OS)."""
    include_battery: bool = Field(default=True, description="Whether to include battery status if supported")
    target: Literal["all", "cpu", "gpu", "ram", "battery"] = Field(default="all", description="Target component to query")


class OpenFileOrFolderArgs(BaseModel):
    """Open a file, folder, or document path in Windows Explorer or default associated application."""
    path: str = Field(..., min_length=1, description="Absolute or relative file or folder path to open")


class OpenCommandPromptArgs(BaseModel):
    """Open Windows Command Prompt (cmd.exe) in a new visible console window."""
    command: Optional[str] = Field(default=None, description="Optional command or script to launch inside cmd.exe")


class GetClipboardArgs(BaseModel):
    """Inspect and return current text from the Windows clipboard."""
    pass


class SetClipboardArgs(BaseModel):
    """Copy text string onto the Windows clipboard."""
    text: str = Field(..., description="Text content to copy to clipboard")


class GetActiveContextArgs(BaseModel):
    """Capture foreground window context and clipboard contents into a single payload."""
    pass


class SearchKnowledgeBaseArgs(BaseModel):
    """Search workspace documentation, project code, and notes for keywords."""
    query: str = Field(..., min_length=1, description="Keyword search query")
    path: str = Field(default="", description="Optional directory path to restrict search")


class RunMacroArgs(BaseModel):
    """Execute a predefined multi-step productivity macro routine."""
    macro_name: str = Field(..., min_length=1, description="Name of the macro (e.g. 'dev', 'focus', 'syscheck')")


class OpenSpotifySearchArgs(BaseModel):
    """Search for music or podcasts on Spotify via URI protocol or web browser."""
    query: str = Field(..., min_length=1, description="Song, artist, or playlist search query")


class PlaySpotifySongArgs(BaseModel):
    """Search and trigger immediate playback of a song on Spotify."""
    song_name: str = Field(..., min_length=1, description="Song title or query to play on Spotify")
    artist: str = Field(default="", description="Optional artist name")


class ToggleDndArgs(BaseModel):
    """Toggle Do-Not-Disturb and silence notification routines."""
    enabled: bool = Field(default=True, description="True to activate Do-Not-Disturb, False to deactivate")


class ListPluginsArgs(BaseModel):
    """Report all dynamically loaded J.A.R.V.I.S. plugins and capabilities."""
    pass


class AnalyzeScreenArgs(BaseModel):
    """Capture and visually analyze the current computer screen using a multimodal vision model."""
    prompt: str = Field(default="Describe what is visible on this screen", description="Prompt guiding visual inspection")


class ListSerialPortsArgs(BaseModel):
    """Scan and list all active COM/serial ports and connected microcontrollers."""
    pass


class LookupPinoutArgs(BaseModel):
    """Retrieve pinout, bus mappings, and electrical specs for microcontrollers."""
    board_or_chip: str = Field(..., min_length=2, description="Board name, e.g. 'esp32', 'arduino_uno', 'raspberry_pi_pico'")


class GetRepoStatusArgs(BaseModel):
    """Check Git status, active branch, and modified files for a repository."""
    repo_path: str = Field(default=".", description="Local repository path to inspect")



