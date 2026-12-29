# -*- coding: utf-8 -*-

# Remove Clozes Add-on for Anki
#
# Copyright (C) 2016-2022  Aristotelis P. <https//glutanimate.com/>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version, with the additions
# listed at the end of the accompanied license file.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# NOTE: This program is subject to certain additional terms pursuant to
# Section 7 of the GNU Affero General Public License.  You should have
# received a copy of these additional terms immediately following the
# terms and conditions of the GNU Affero General Public License which
# accompanied this program.
#
# If not, please request a copy through one of the means of contact
# listed here: <https://glutanimate.com/contact/>.
#
# Any modifications to this file must keep this entire header intact.

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from aqt import mw
from aqt.editor import Editor
from aqt.gui_hooks import editor_did_init_buttons, webview_will_set_content

try:
    from aqt.gui_hooks import (
        browser_menus_did_init,
        browser_sidebar_will_show_context_menu,
        browser_will_show_context_menu,
    )
except ImportError:  # older Anki without the browser menu hooks
    browser_menus_did_init = None  # type: ignore
    browser_sidebar_will_show_context_menu = None  # type: ignore
    browser_will_show_context_menu = None  # type: ignore

from .config import init_config
from .backend import (
    apply_backend_result as _apply_backend_result_backend,
    remove_clozes_backend as _remove_clozes_backend_impl,
)
from .browser_actions import (
    on_browser_context_menu,
    on_sidebar_context_menu,
    setup_browser_menus,
)
from . import logger

logger.clear_logs()
logger.log("Remove Clozes add-on successfully initialized.")

init_config()

try:
    from aqt.reviewer import Reviewer
except ImportError:
    Reviewer = None  # type: ignore

try:
    from aqt.browser.previewer import MultiCardPreviewer
except ImportError:
    MultiCardPreviewer = None  # type: ignore

if TYPE_CHECKING:
    from aqt.webview import WebContent

MODULE_ADDON = __name__.split(".")[0]
EFDRC_ADDON_ID = "385888438"
_EFDRC_ENABLED_CACHE: Optional[bool] = None


def _addon_config() -> dict[str, Any]:
    config = mw.addonManager.getConfig(MODULE_ADDON) or {}
    return config if isinstance(config, dict) else {}


def _configured_hotkey() -> str:
    default = "Ctrl+Alt+Shift+R"
    config = _addon_config()
    hotkey = config.get("hotkey", default)
    if isinstance(hotkey, str) and hotkey.strip():
        return hotkey
    return default


def _configured_backup_hotkey() -> str:
    config = _addon_config()
    backup = config.get("backup_hotkey", BACKUP_HOTKEY)
    if isinstance(backup, str) and backup.strip():
        return backup.strip()
    return BACKUP_HOTKEY


_HOTKEY_MIGRATION_MARKER = "_hotkey_default_migrated_v302"
# The v3.0.1 default. It conflicts with Anki's built-in card-browser
# sidebar toggle (Ctrl+Shift+R), so the default reverts to
# Ctrl+Alt+Shift+R (issue #1).
_V301_DEFAULT_HOTKEY = "Ctrl+Shift+R"


def _migrate_hotkey_once() -> None:
    """One-time migration of the v3.0.1 default back to Ctrl+Alt+Shift+R.

    Runs once (persisted marker): installs still storing exactly the
    v3.0.1 default are moved to the conflict-free default. Afterwards the
    marker prevents re-migration, so a deliberately chosen hotkey —
    including Ctrl+Shift+R or Ctrl+Alt+Shift+R spelled in any order —
    is never overridden again (issue #1).
    """
    try:
        config = _addon_config()
        if config.get(_HOTKEY_MIGRATION_MARKER):
            return
        new_config = dict(config)
        new_config[_HOTKEY_MIGRATION_MARKER] = True
        stored = config.get("hotkey")
        if isinstance(stored, str) and stored.strip() == _V301_DEFAULT_HOTKEY:
            new_config["hotkey"] = "Ctrl+Alt+Shift+R"
            logger.log(
                "Migrated hotkey from v3.0.1 default Ctrl+Shift+R back to "
                "conflict-free Ctrl+Alt+Shift+R (one-time migration)."
            )
        mw.addonManager.writeConfig(MODULE_ADDON, new_config)
    except Exception:
        pass


def _configured_bool(key: str, default: bool) -> bool:
    value = _addon_config().get(key, default)
    return value if isinstance(value, bool) else default


def _backend_mode() -> str:
    config = _addon_config()
    mode = config.get("backend_mode")
    if isinstance(mode, str):
        mode = mode.lower()
        if mode in {"auto", "javascript", "python"}:
            return mode

    legacy_safe = config.get("safe_backend_mode", False)
    legacy_auto = config.get("safe_backend_auto_mode", True)
    if isinstance(legacy_safe, bool) and legacy_safe:
        if isinstance(legacy_auto, bool) and legacy_auto:
            return "auto"
        return "python"
    return "javascript"


def _multi_cloze_removal_mode() -> str:
    mode = _addon_config().get("multi_cloze_removal_mode")
    if isinstance(mode, str):
        mode = mode.lower()
        if mode in {"whole", "individual"}:
            return mode
    return "whole"


def _review_contexts() -> Tuple[type, ...]:
    contexts: List[type] = []
    if Reviewer is not None:
        contexts.append(Reviewer)
    if MultiCardPreviewer is not None:
        contexts.append(MultiCardPreviewer)
    return tuple(contexts)


def _efdrc_enabled() -> bool:
    global _EFDRC_ENABLED_CACHE
    if _EFDRC_ENABLED_CACHE is not None:
        return _EFDRC_ENABLED_CACHE

    enabled = False
    try:
        addon_dir = Path(mw.addonManager.addonsFolder()) / EFDRC_ADDON_ID
        if addon_dir.exists():
            meta_path = addon_dir / "meta.json"
            if meta_path.exists():
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                enabled = not bool(meta.get("disabled", False))
            else:
                enabled = True
    except Exception:
        enabled = False

    _EFDRC_ENABLED_CACHE = enabled
    return enabled


def _review_cloze_field_names(context: Any) -> Optional[List[str]]:
    card = None
    if Reviewer is not None and isinstance(context, Reviewer):
        card = getattr(context, "card", None)
    elif MultiCardPreviewer is not None and isinstance(context, MultiCardPreviewer):
        card_getter = getattr(context, "card", None)
        if callable(card_getter):
            card = card_getter()

    if card is None:
        return None

    try:
        note = card.note()
        note_type = note.note_type()
        if note_type is None:
            return None

        cloze_ords = set(mw.col.models.cloze_fields(note.mid))
        return [
            field["name"]
            for field in note_type["flds"]
            if field.get("ord") in cloze_ords
        ]
    except Exception:
        return None


def inject_editor_script(web_content: "WebContent", context: Any):
    config = {
        "hotkey": _configured_hotkey(),
        "backupHotkey": _configured_backup_hotkey(),
        "stripPastedClozesInNonClozeFields": _configured_bool(
            "strip_pasted_clozes_in_non_cloze_fields", True
        ),
        "processClozesInsideMathjax": _configured_bool(
            "process_clozes_inside_mathjax", True
        ),
        "backendMode": _backend_mode(),
        "multiClozeRemovalMode": _multi_cloze_removal_mode(),
        "reviewClozeFieldNames": _review_cloze_field_names(context),
    }
    should_inject = isinstance(context, Editor)
    if not should_inject and _efdrc_enabled():
        should_inject = isinstance(context, _review_contexts())

    if should_inject:
        config_json = json.dumps(config)
        web_content.js += f"window.RemoveClozesConfig = {config_json};"
        web_content.head += (
            f"""<script id="remove-clozes-config" type="application/json">{config_json}</script>"""
            f"""<script src="/_addons/{MODULE_ADDON}/web/editor.js"></script>"""
        )


def remove_clozes(editor: "Editor"):
    """Remove cloze markers and hints from selected text"""
    if not editor.web:
        return
    mode = _backend_mode()
    logger.log(f"Triggered 'Remove Clozes' action (mode: {mode}).")
    if mode == "javascript":
        editor.web.eval("removeClozes();")
        return
    if mode == "python":
        remove_clozes_backend(editor)
        return

    def on_decision(result: Any) -> None:
        if isinstance(result, dict) and result.get("useBackend"):
            remove_clozes_backend(editor)
        else:
            editor.web.eval("removeClozes();")

    editor.web.evalWithCallback(
        "window.removeClozesShouldUseBackend && window.removeClozesShouldUseBackend();",
        on_decision,
    )


def remove_clozes_backend(editor: "Editor"):
    # Backwards-compatible wrapper for older references.
    _remove_clozes_backend_impl(editor)


def _apply_backend_result(editor: "Editor", result: Any) -> None:
    # Backwards-compatible wrapper for older references.
    _apply_backend_result_backend(editor, result)


BACKUP_HOTKEY = "Ctrl+Shift+R"


def _register_backup_editor_hotkey(editor: "Editor") -> None:
    """Register the configured backup hotkey as a backup editor shortcut.

    The editor button only accepts one key sequence (the configured
    primary hotkey), so the backup (default Ctrl+Shift+R, configurable
    via ``backup_hotkey``) gets its own QShortcut with the
    same save-then-run wrapper the button uses. It is deliberately not
    registered in the card browser, where Ctrl+Shift+R is Anki's own
    sidebar-toggle shortcut (issue #1). The editor webview also catches
    this combination in JS (see editor.js) for focus cases where the
    Qt shortcut is not delivered.
    """
    try:
        from aqt.qt import QKeySequence, QShortcut

        backup = _configured_backup_hotkey()
        primary = _configured_hotkey()
        if primary.replace(" ", "").lower() == backup.replace(" ", "").lower():
            return
        widget = getattr(editor, "widget", None)
        if widget is None:
            return

        def _on_backup() -> None:
            try:
                editor.call_after_note_saved(
                    lambda: remove_clozes(editor), keepFocus=True
                )
            except Exception:
                remove_clozes(editor)

        shortcut = QShortcut(QKeySequence(backup), widget, activated=_on_backup)
        try:
            editor._remove_clozes_backup_shortcut = shortcut
        except Exception:
            pass
        logger.log(f"Registered editor backup hotkey: {backup}")
    except Exception as error:
        logger.log(f"Failed to register editor backup hotkey {BACKUP_HOTKEY}: {error}")


def add_remove_clozes_button(buttons: List[str], editor: "Editor"):
    hotkey = _configured_hotkey()
    b = editor.addButton(
        None,
        "RemoveClozes",
        remove_clozes,
        f"Remove clozes in selected text ({hotkey})",
        label="RC",
        keys=hotkey,
        # Stay clickable even when no field has focus/cursor; the JS
        # entry point then removes clozes from all fields instead of
        # doing nothing.
        disables=False,
    )
    buttons.append(b)
    _register_backup_editor_hotkey(editor)
    return buttons


_migrate_hotkey_once()

mw.addonManager.setWebExports(__name__, r"web.*")  # type: ignore
editor_did_init_buttons.append(add_remove_clozes_button)  # type: ignore
webview_will_set_content.append(inject_editor_script)
if browser_menus_did_init is not None:
    browser_menus_did_init.append(setup_browser_menus)  # type: ignore
if browser_will_show_context_menu is not None:
    browser_will_show_context_menu.append(on_browser_context_menu)  # type: ignore
if browser_sidebar_will_show_context_menu is not None:
    browser_sidebar_will_show_context_menu.append(on_sidebar_context_menu)  # type: ignore
