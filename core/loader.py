import ast
import importlib
import sys
from pathlib import Path

from core import config, console, ui


def _has_setup(path: Path) -> bool:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError):
        return False
    return any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "setup"
        for node in tree.body
    )


def _is_disabled(name: str) -> bool:
    return any(
        name == rule or name.startswith(f"{rule}.")
        for rule in config.DISABLED_MODULES
    )


class ModuleLoader:
    """Auto-discovers and hot-reloads modules from modules/ (flat or nested)."""

    def __init__(self, bot, root: Path = config.MODULES_DIR):
        self.bot = bot
        self.root = root

    def discover(self) -> dict[str, str]:
        """Return {short_name: dotted_path} for every extension in modules/."""
        found: dict[str, str] = {}
        if not self.root.exists():
            return found

        for path in sorted(self.root.rglob("*.py")):
            parts = path.relative_to(self.root).parts
            if any(p.startswith(("_", ".")) for p in parts):
                continue
            if not _has_setup(path):
                continue

            name = ".".join((*parts[:-1], path.stem))
            found[name] = f"{self.root.name}.{name}"

        return found

    def resolve(self, name: str) -> str:
        key = name.removeprefix(f"{self.root.name}.")
        modules = self.discover()
        if key not in modules:
            raise KeyError(f"Module `{name}` not found.")
        return modules[key]

    @property
    def loaded(self) -> list[str]:
        prefix = f"{self.root.name}."
        return sorted(ext.removeprefix(prefix) for ext in self.bot.extensions)

    @property
    def unloaded(self) -> list[str]:
        active = set(self.loaded)
        return [name for name in self.discover() if name not in active]

    def load(self, name: str) -> None:
        dotted = self.resolve(name)
        self.bot.load_extension(dotted)
        ui.register_views_if_running(self.bot)

    def unload(self, name: str) -> None:
        dotted = self.resolve(name)
        ui.unregister_module_views(dotted)
        self.bot.unload_extension(dotted)

    def _reload_helpers(self, dotted: str) -> None:
        """Reload sibling underscore helper modules (e.g. modules.mod._store, _views)."""
        parts = dotted.split(".")
        if len(parts) < 3:
            return
        folder_prefix = f"{'.'.join(parts[:-1])}."
        helpers = sorted(
            name
            for name in list(sys.modules)
            if name.startswith(folder_prefix)
            and name != dotted
            and name.removeprefix(folder_prefix).startswith("_")
        )
        # Reload _store before _views so views import updated store symbols
        helpers.sort(key=lambda n: (0 if "store" in n else 1, n))
        for mod_name in helpers:
            ui.unregister_module_views(mod_name)
            # Evict any cached store instances attached to bot from the reloaded module
            for attr, val in list(self.bot.__dict__.items()):
                if attr.endswith("_store") and type(val).__module__ == mod_name:
                    delattr(self.bot, attr)
            importlib.reload(sys.modules[mod_name])

    def reload(self, name: str) -> None:
        dotted = self.resolve(name)
        ui.unregister_module_views(dotted)
        self._reload_helpers(dotted)
        if dotted in self.bot.extensions:
            self.bot.reload_extension(dotted)
        else:
            self.bot.load_extension(dotted)
        ui.register_views_if_running(self.bot)

    def load_all(self) -> tuple[int, int]:
        loaded, failed = 0, 0
        for name, dotted in self.discover().items():
            label = f"{name.replace('.', '/')}.py"
            if _is_disabled(name):
                console.skip(label)
                continue
            try:
                self.bot.load_extension(dotted)
                console.ok(label)
                loaded += 1
            except Exception as err:
                console.fail(label, err)
                failed += 1
        return loaded, failed

    def reload_all(self) -> tuple[list[str], dict[str, Exception]]:
        reloaded, failed = [], {}
        for name in self.loaded:
            try:
                self.reload(name)
                reloaded.append(name)
            except Exception as err:
                failed[name] = err
        return reloaded, failed
