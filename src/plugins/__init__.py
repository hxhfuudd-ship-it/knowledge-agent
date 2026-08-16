"""Plugin discovery and validation boundary."""

from .definition import PluginDefinition
from .loader import (
    DEFAULT_PLUGINS_DIR,
    PluginLoadError,
    load_plugin,
    load_plugins,
    validate_plugin_definitions,
)
from .manager import (
    DEFAULT_USER_PLUGINS_DIR,
    ManagedPlugin,
    PluginConflict,
    PluginImmutable,
    PluginManager,
    PluginManagerError,
    PluginNotFound,
)

__all__ = [
    "DEFAULT_PLUGINS_DIR",
    "DEFAULT_USER_PLUGINS_DIR",
    "ManagedPlugin",
    "PluginConflict",
    "PluginDefinition",
    "PluginImmutable",
    "PluginManager",
    "PluginManagerError",
    "PluginNotFound",
    "PluginLoadError",
    "load_plugin",
    "load_plugins",
    "validate_plugin_definitions",
]
