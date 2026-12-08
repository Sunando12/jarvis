"""Dynamic plugin discoverer and manager for J.A.R.V.I.S."""
from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Type

from gui_controller import GUIController
from intent_router import IntentRouter
from plugins.base import BasePlugin
from tools.registry import ToolRegistry


class PluginManager:
    """Discovers, loads, and registers dynamic plugins from the plugins/ directory."""

    def __init__(
        self,
        plugins_dir: Path | str = "plugins",
        log_callback: Callable[[str], None] = lambda _: None,
        hud_notify: Optional[Callable[[str, str], None]] = None,
        speak_callback: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.plugins_dir = Path(plugins_dir)
        self.log = log_callback
        self.hud_notify = hud_notify
        self.speak = speak_callback
        self.loaded_plugins: Dict[str, BasePlugin] = {}
        self.registered_tools: List[str] = []

    def discover_and_load(
        self,
        tool_registry: ToolRegistry,
        gui_controller: GUIController,
        intent_router: IntentRouter,
    ) -> int:
        """Scan plugins directory, instantiate plugins, and wire tools and routes."""
        if not self.plugins_dir.exists():
            return 0

        loaded_count = 0
        for py_path in sorted(self.plugins_dir.glob("*.py")):
            if py_path.name.startswith("__") or py_path.name in {"base.py", "loader.py"}:
                continue

            try:
                mod_name = f"plugins.{py_path.stem}"
                spec = importlib.util.spec_from_file_location(mod_name, str(py_path))
                if spec is None or spec.loader is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = module
                spec.loader.exec_module(module)

                # Search for BasePlugin subclasses in the module
                for _, obj in inspect.getmembers(module, inspect.isclass):
                    if issubclass(obj, BasePlugin) and obj is not BasePlugin:
                        plugin_instance: BasePlugin
                        # Pass available callbacks if accepted
                        sig = inspect.signature(obj.__init__)
                        kwargs = {}
                        if "log_callback" in sig.parameters:
                            kwargs["log_callback"] = self.log
                        if "hud_notify" in sig.parameters:
                            kwargs["hud_notify"] = self.hud_notify
                        if "speak_callback" in sig.parameters:
                            kwargs["speak_callback"] = self.speak
                        if "abort_checker" in sig.parameters:
                            kwargs["abort_checker"] = lambda: getattr(gui_controller, "_abort", False)
                        if "sandbox_checker" in sig.parameters:
                            kwargs["sandbox_checker"] = lambda: getattr(gui_controller, "sandbox_mode", True)
                        plugin_instance = obj(**kwargs)

                        self.loaded_plugins[plugin_instance.name] = plugin_instance
                        loaded_count += 1

                        # Register tools
                        for tool_name, schema_cls, handler, is_high_impact in plugin_instance.get_tools():
                            tool_registry.register_tool(tool_name, schema_cls, is_high_impact)
                            gui_controller.register_custom_action(tool_name, handler)
                            self.registered_tools.append(tool_name)

                        # Register intent patterns
                        for pattern, intent_name, conf, tool_name, default_args in plugin_instance.get_intent_patterns():
                            intent_router.register_custom_pattern(
                                pattern=pattern,
                                intent_name=intent_name,
                                confidence=conf,
                                tool=tool_name,
                                arguments=default_args,
                            )

                        self.log(f"Loaded plugin '{plugin_instance.name}' v{plugin_instance.version} ({len(plugin_instance.get_tools())} tools).")

            except Exception as exc:
                self.log(f"Warning: Failed to load plugin from '{py_path.name}': {exc}")

        return loaded_count

    def get_plugin_names(self) -> List[str]:
        return list(self.loaded_plugins.keys())

    def list_plugins(self) -> List[str]:
        """Return list of names of all loaded plugins."""
        return list(self.loaded_plugins.keys())

    def get_plugin(self, name: str) -> Optional[BasePlugin]:
        """Fetch a loaded plugin by name."""
        return self.loaded_plugins.get(name)


_GLOBAL_PLUGIN_MANAGER: Optional[PluginManager] = None


def get_plugin_manager(
    plugins_dir: Path | str = "plugins",
    log_callback: Callable[[str], None] = lambda _: None,
    hud_notify: Optional[Callable[[str, str], None]] = None,
    speak_callback: Optional[Callable[[str], None]] = None,
) -> PluginManager:
    global _GLOBAL_PLUGIN_MANAGER
    if _GLOBAL_PLUGIN_MANAGER is None:
        _GLOBAL_PLUGIN_MANAGER = PluginManager(
            plugins_dir=plugins_dir,
            log_callback=log_callback,
            hud_notify=hud_notify,
            speak_callback=speak_callback,
        )
    return _GLOBAL_PLUGIN_MANAGER
