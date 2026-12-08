"""Extensible plugin subsystem for J.A.R.V.I.S."""
from plugins.base import BasePlugin
from plugins.loader import PluginManager, get_plugin_manager

__all__ = ["BasePlugin", "PluginManager", "get_plugin_manager"]
