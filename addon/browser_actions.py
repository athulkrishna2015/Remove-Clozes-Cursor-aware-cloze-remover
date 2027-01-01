# -*- coding: utf-8 -*-
"""Card-browser actions: remove clozes by cloze number.

Two flows share the actual text rewriting in :mod:`cloze_text`:

- Pick numbers in a dialog (scan -> tick cloze numbers -> remove those
  numbers from every note in scope): right-clicking selected cards/notes
  in the browser table (``browser_will_show_context_menu``), the browser's
  Cards/Notes menus (``browser_menus_did_init``), or right-clicking
  selected tags/decks in the browser sidebar
  (``browser_sidebar_will_show_context_menu``; sub-tags/sub-decks included,
  as with a sidebar click).
- Automatic per-selected-card removal (no dialog): each selected card
  removes only its own corresponding cloze number from its own note, so
  selecting the ``c1`` card of one note and the ``c2`` card of another
  removes ``c1`` from the first note and ``c2`` from the second only.
 - Browser hotkey (primary and backup): removes only each selected
  card's corresponding cloze from its own note (any selection size);
  Notes mode opens the by-number dialog.
"""

from __future__ import annotations

from collections import Counter
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

from aqt import mw
from aqt.utils import showInfo, tooltip

from . import logger
from .cloze_text import count_clozes_in_fields, remove_cloze_numbers_from_fields

MODULE_ADDON = __name__.split(".")[0]
MENU_ACTION_TEXT = "Remove Clozes by Number..."
AUTO_MENU_ACTION_TEXT = "Remove Corresponding Clozes from Selected Cards"
_PROGRESS_THRESHOLD = 200


def configured_hotkey() -> str:
    try:
        config = mw.addonManager.getConfig(MODULE_ADDON) or {}
    except Exception:
        return "Ctrl+Alt+Shift+R"
    hotkey = config.get("hotkey", "Ctrl+Alt+Shift+R") if isinstance(config, dict) else "Ctrl+Alt+Shift+R"
    return hotkey.strip() if isinstance(hotkey, str) and hotkey.strip() else "Ctrl+Alt+Shift+R"


def configured_backup_hotkey() -> str:
    try:
        config = mw.addonManager.getConfig(MODULE_ADDON) or {}
    except Exception:
        return "Ctrl+Shift+R"
    backup = config.get("backup_hotkey", "Ctrl+Shift+R") if isinstance(config, dict) else "Ctrl+Shift+R"
    return backup.strip() if isinstance(backup, str) and backup.strip() else "Ctrl+Shift+R"


def _same_hotkey(first: str, second: str) -> bool:
    return first.replace(" ", "").lower() == second.replace(" ", "").lower()


# -- small helpers -----------------------------------------------------------


def _menu_enabled() -> bool:
    try:
        config = mw.addonManager.getConfig(MODULE_ADDON) or {}
    except Exception:
        return True
    value = config.get("browser_context_menu", True) if isinstance(config, dict) else True
    return value if isinstance(value, bool) else True


def _dedupe(ids: Iterable) -> List:
    seen = set()
    result = []
    for item in ids:
        if item is not None and item not in seen:
            seen.add(item)
            result.append(item)
    return result


class _Progress:
    """Best-effort progress window, only for large scopes."""

    def __init__(self, total: int, label: str) -> None:
        self._progress = None
        progress = getattr(mw, "progress", None)
        if total >= _PROGRESS_THRESHOLD and progress is not None:
            try:
                progress.start(max=total, label=label)
                self._progress = progress
            except Exception:
                self._progress = None

    def update(self, current: int) -> None:
        if self._progress is not None:
            try:
                self._progress.update(value=current)
            except Exception:
                self._progress = None

    def finish(self) -> None:
        if self._progress is not None:
            try:
                self._progress.finish()
            except Exception:
                pass
            self._progress = None

    def __enter__(self) -> "_Progress":
        return self

    def __exit__(self, *_exc) -> bool:
        self.finish()
        return False


def _get_note(col, nid):
    getter = getattr(col, "get_note", None) or getattr(col, "getNote", None)
    return getter(nid) if callable(getter) else None


def _get_card(col, cid):
    getter = getattr(col, "get_card", None) or getattr(col, "getCard", None)
    return getter(cid) if callable(getter) else None


def _save_notes(col, notes: Sequence) -> None:
    update_notes = getattr(col, "update_notes", None)
    if callable(update_notes):
        update_notes(list(notes))
        return
    update_note = getattr(col, "update_note", None)
    for note in notes:
        if callable(update_note):
            update_note(note)
        elif hasattr(note, "flush"):
            note.flush()


# -- note resolution -----------------------------------------------------------


def _note_ids_from_card_ids(col, card_ids: Iterable) -> List:
    nids = []
    for cid in card_ids:
        card = _get_card(col, cid)
        nid = getattr(card, "nid", None)
        if nid is None:
            nid = getattr(card, "note_id", None)
        if nid is not None:
            nids.append(nid)
    return nids


def _selected_browser_note_ids(browser, col=None) -> List:
    """Note ids for the browser's current selection (deduplicated)."""
    col = col if col is not None else getattr(mw, "col", None)

    for name in ("selected_notes", "selectedNotes"):
        method = getattr(browser, name, None)
        if callable(method):
            try:
                ids = _dedupe(list(method() or []))
            except Exception:
                ids = []
            if ids:
                return ids

    table = getattr(browser, "table", None)
    if table is not None:
        method = getattr(table, "get_selected_note_ids", None)
        if callable(method):
            try:
                ids = _dedupe(list(method() or []))
            except Exception:
                ids = []
            if ids:
                return ids

    for name in ("selected_cards", "selectedCards"):
        method = getattr(browser, name, None)
        if callable(method):
            try:
                card_ids = list(method() or [])
            except Exception:
                card_ids = []
            if card_ids and col is not None:
                return _dedupe(_note_ids_from_card_ids(col, card_ids))

    if table is not None and col is not None:
        method = getattr(table, "get_selected_card_ids", None)
        if callable(method):
            try:
                card_ids = list(method() or [])
            except Exception:
                card_ids = []
            if card_ids:
                return _dedupe(_note_ids_from_card_ids(col, card_ids))

    return []


def _selected_browser_card_ids(browser) -> List:
    """Card ids for the browser's current selection (not deduplicated away
    per card: two cards of one note are distinct selections here)."""
    for name in ("selected_cards", "selectedCards"):
        method = getattr(browser, name, None)
        if callable(method):
            try:
                return list(method() or [])
            except Exception:
                continue
    table = getattr(browser, "table", None)
    method = getattr(table, "get_selected_card_ids", None) if table else None
    if callable(method):
        try:
            return list(method() or [])
        except Exception:
            return []
    return []


def _browser_is_notes_mode(browser) -> bool:
    table = getattr(browser, "table", None)
    method = getattr(table, "is_notes_mode", None)
    if callable(method):
        try:
            return bool(method())
        except Exception:
            pass
    return False


def _item_type_name(item) -> str:
    item_type = getattr(item, "item_type", None)
    name = getattr(item_type, "name", None)
    return name if isinstance(name, str) else str(item_type)


def _selected_sidebar_items(sidebar, item) -> List:
    type_name = _item_type_name(item)
    candidates: List = []

    selected_fn = getattr(sidebar, "_selected_items", None)
    if callable(selected_fn):
        try:
            candidates = list(selected_fn() or [])
        except Exception:
            candidates = []

    if not candidates:
        try:
            indexes = list(sidebar.selectedIndexes())
            model = sidebar.model()
            candidates = [model.item_for_index(index) for index in indexes]
        except Exception:
            candidates = []

    same_type = [c for c in candidates if _item_type_name(c) == type_name]
    return same_type or [item]


def _search_string_for_item(item) -> str:
    full_name = getattr(item, "full_name", None) or getattr(item, "name", "") or ""
    prefix = "deck" if _item_type_name(item) == "DECK" else "tag"
    return '%s:"%s"' % (prefix, str(full_name).replace('"', ""))


def _note_ids_for_sidebar_items(col, items: Sequence) -> List:
    if col is None or not items:
        return []

    build = getattr(col, "build_search_string", None)
    queries: List[str] = []
    for item in items:
        node = getattr(item, "search_node", None)
        query = None
        if node is not None and callable(build):
            try:
                query = build(node)
            except Exception:
                query = None
        queries.append(query or _search_string_for_item(item))

    search = queries[0] if len(queries) == 1 else " OR ".join(f"({q})" for q in queries)
    finder = getattr(col, "find_notes", None) or getattr(col, "findNotes", None)
    if not callable(finder):
        return []
    return _dedupe(list(finder(search) or []))


# -- scanning / applying -------------------------------------------------------


def _scan_note_ids(
    col, nids: Sequence, progress: Optional[_Progress] = None
) -> Tuple[Counter, Counter, int]:
    """Return (occurrences per number, notes per number, notes with clozes)."""
    occurrences: Counter = Counter()
    notes_per_number: Counter = Counter()
    notes_with_clozes = 0
    for index, nid in enumerate(nids, start=1):
        if progress is not None:
            progress.update(index)
        note = _get_note(col, nid)
        if note is None:
            continue
        counts = count_clozes_in_fields(list(getattr(note, "fields", []) or []))
        if counts:
            notes_with_clozes += 1
            occurrences.update(counts)
            for cloze_num in counts:
                notes_per_number[cloze_num] += 1
    return occurrences, notes_per_number, notes_with_clozes


def _collect_changed_notes_for_mapping(
    col,
    targets_by_nid: dict,
    progress: Optional[_Progress] = None,
) -> Tuple[List, Counter, dict]:
    """Rewrite each note with its own target numbers (not yet saved).

    Returns ``(changed_notes, removed_total, removed_by_nid)``.
    """
    changed_notes: List = []
    removed_total: Counter = Counter()
    removed_by_nid: dict = {}
    for index, (nid, targets) in enumerate(targets_by_nid.items(), start=1):
        if progress is not None:
            progress.update(index)
        note = _get_note(col, nid)
        if note is None:
            continue
        fields = list(getattr(note, "fields", []) or [])
        new_fields, removed = remove_cloze_numbers_from_fields(fields, targets)
        if removed and new_fields != fields:
            for field_index, value in enumerate(new_fields):
                note.fields[field_index] = value
            changed_notes.append(note)
            removed_total.update(removed)
            removed_by_nid[nid] = removed
    return changed_notes, removed_total, removed_by_nid


def _collect_changed_notes(
    col,
    nids: Sequence,
    target_numbers: Iterable[int],
    progress: Optional[_Progress] = None,
) -> Tuple[List, Counter]:
    """Load notes and rewrite fields; notes are modified but not yet saved."""
    targets = {int(num) for num in target_numbers}
    mapping = {nid: targets for nid in _dedupe(nids)}
    changed_notes, removed_total, _removed_by_nid = (
        _collect_changed_notes_for_mapping(col, mapping, progress)
    )
    return changed_notes, removed_total


def _is_cloze_note_type(col, note) -> bool:
    models = getattr(col, "models", None)
    cloze_fields = getattr(models, "cloze_fields", None)
    if not callable(cloze_fields):
        return False
    try:
        return bool(cloze_fields(note.mid))
    except Exception:
        return False


def _cloze_targets_for_card_ids(col, card_ids: Iterable) -> Tuple[dict, int]:
    """Map each selected card to its corresponding cloze number, per note.

    A cloze card's ``ord`` is ``cloze_number - 1`` (verified for single-
    and multi-template cloze models). The candidate is only accepted when
    the note is a cloze note type *and* that number actually occurs in the
    note, so a non-cloze or stale/empty card can never remove the wrong
    deletion. Returns ``(targets_by_nid, skipped_card_count)``.
    """
    targets_by_nid: dict = {}
    present_by_nid: dict = {}
    skipped = 0
    for cid in card_ids:
        card = _get_card(col, cid)
        nid = getattr(card, "nid", None)
        if nid is None:
            nid = getattr(card, "note_id", None)
        if card is None or nid is None:
            skipped += 1
            continue

        note = _get_note(col, nid)
        if note is None or not _is_cloze_note_type(col, note):
            skipped += 1
            continue

        if nid not in present_by_nid:
            present_by_nid[nid] = set(
                count_clozes_in_fields(list(getattr(note, "fields", []) or []))
            )

        ord_value = getattr(card, "ord", None)
        if not isinstance(ord_value, int) or isinstance(ord_value, bool) or ord_value < 0:
            skipped += 1
            continue
        cloze_num = ord_value + 1
        if cloze_num not in present_by_nid[nid]:
            skipped += 1
            continue

        targets_by_nid.setdefault(nid, set()).add(cloze_num)
    return targets_by_nid, skipped


def _default_dialog_factory(parent, **kwargs):
    from .browser_cloze_dialog import show_remove_clozes_dialog

    return show_remove_clozes_dialog(parent, **kwargs)


def _checkpoint_save_and_reset(col, changed_notes: Sequence, label: str) -> None:
    """Checkpoint, save the batch as one undo step, and refresh the UI.

    Raises on save failure; the caller reports it. Refresh errors are
    swallowed (the save already succeeded).
    """
    checkpoint = getattr(mw, "checkpoint", None)
    if callable(checkpoint):
        checkpoint(label)
    _save_notes(col, changed_notes)
    reset = getattr(mw, "reset", None)
    if callable(reset):
        try:
            reset()
        except Exception:
            pass


def start_remove_clozes_for_notes(
    parent,
    nids: Iterable,
    scope_label: str,
    *,
    col=None,
    dialog_factory: Optional[Callable] = None,
) -> bool:
    """Scan ``nids``, ask which cloze numbers to remove, then remove them."""
    nids = _dedupe(list(nids or []))
    if not nids:
        tooltip("Select at least one card first.")
        return False

    col = col if col is not None else getattr(mw, "col", None)
    if col is None:
        showInfo("No collection is loaded.", parent=parent)
        return False

    try:
        with _Progress(len(nids), "Scanning notes for clozes...") as progress:
            occurrences, notes_per_number, notes_with_clozes = _scan_note_ids(
                col, nids, progress
            )
    except Exception as error:
        logger.log(f"Failed to scan selected notes for clozes: {error}")
        showInfo(f"Could not scan the selected notes:\n{error}", parent=parent)
        return False

    if not occurrences:
        logger.log(
            f"Browser cloze removal ({scope_label}): no clozes in {len(nids)} notes."
        )
        tooltip("No cloze deletions found in the selected notes.")
        return False

    logger.log(
        f"Browser cloze removal ({scope_label}): {len(nids)} notes in scope, "
        f"{notes_with_clozes} with clozes, counts={dict(sorted(occurrences.items()))}"
    )

    show_dialog = dialog_factory or _default_dialog_factory
    try:
        selected = show_dialog(
            parent,
            scope_label=scope_label,
            total_notes=len(nids),
            notes_with_clozes=notes_with_clozes,
            occurrence_counts=dict(occurrences),
            note_counts=dict(notes_per_number),
        )
    except Exception as error:
        logger.log(f"Failed to show cloze selection dialog: {error}")
        showInfo(f"Could not show the cloze selection dialog:\n{error}", parent=parent)
        return False

    if not selected:
        logger.log("Browser cloze removal cancelled by user.")
        return False
    targets = {int(num) for num in selected}

    try:
        with _Progress(len(nids), "Removing clozes...") as progress:
            changed_notes, removed_counts = _collect_changed_notes(
                col, nids, targets, progress
            )
    except Exception as error:
        logger.log(f"Failed to remove clozes by number: {error}")
        showInfo(f"Could not remove the selected clozes:\n{error}", parent=parent)
        return False

    if not changed_notes:
        tooltip("No clozes were removed (the notes may have changed).")
        return False

    try:
        _checkpoint_save_and_reset(col, changed_notes, "Remove Clozes by Number")
    except Exception as error:
        logger.log(f"Failed to save notes after cloze removal: {error}")
        showInfo(f"Could not save the updated notes:\n{error}", parent=parent)
        return False

    removed_occurrences = sum(removed_counts.values())
    numbers_label = ", ".join(f"c{num}" for num in sorted(removed_counts))
    logger.log(
        f"Removed {removed_occurrences} cloze(s) ({numbers_label}) "
        f"from {len(changed_notes)} note(s)."
    )
    tooltip(
        f"Removed {removed_occurrences} cloze(s) ({numbers_label}) "
        f"from {len(changed_notes)} note(s)."
    )
    return True


def start_remove_corresponding_clozes_for_cards(
    parent,
    card_ids: Iterable,
    *,
    col=None,
) -> bool:
    """Automatically remove only each selected card's own cloze number.

    No dialog: selecting the ``c1`` card of one note and the ``c2`` card
    of another removes ``c1`` from the first note and ``c2`` from the
    second only — other cloze numbers in those notes are untouched.
    Cards that are not cloze cards (or whose cloze no longer exists in
    their note) are skipped.
    """
    card_ids = list(card_ids or [])
    if not card_ids:
        tooltip("Select at least one card first.")
        return False

    col = col if col is not None else getattr(mw, "col", None)
    if col is None:
        showInfo("No collection is loaded.", parent=parent)
        return False

    try:
        targets_by_nid, skipped = _cloze_targets_for_card_ids(col, card_ids)
    except Exception as error:
        logger.log(f"Failed to resolve cloze numbers of selected cards: {error}")
        showInfo(f"Could not resolve the selected cards:\n{error}", parent=parent)
        return False

    if not targets_by_nid:
        logger.log(
            f"Corresponding-cloze removal: no cloze cards among "
            f"{len(card_ids)} selected card(s) ({skipped} skipped)."
        )
        tooltip(
            "None of the selected cards is a cloze card whose cloze still "
            "exists in its note."
        )
        return False

    pairs_label = ", ".join(
        f"note {nid}: {', '.join('c' + str(num) for num in sorted(nums))}"
        for nid, nums in list(sorted(targets_by_nid.items()))[:20]
    )
    if len(targets_by_nid) > 20:
        pairs_label += ", …"
    logger.log(
        f"Corresponding-cloze removal: {len(card_ids)} card(s) selected, "
        f"{skipped} skipped, per-note targets: {pairs_label}"
    )

    try:
        with _Progress(
            len(targets_by_nid), "Removing corresponding clozes..."
        ) as progress:
            changed_notes, removed_counts, _removed_by_nid = (
                _collect_changed_notes_for_mapping(col, targets_by_nid, progress)
            )
    except Exception as error:
        logger.log(f"Failed to remove corresponding clozes: {error}")
        showInfo(f"Could not remove the corresponding clozes:\n{error}", parent=parent)
        return False

    if not changed_notes:
        tooltip("No corresponding clozes were removed (the notes may have changed).")
        return False

    try:
        _checkpoint_save_and_reset(
            col, changed_notes, "Remove Corresponding Clozes"
        )
    except Exception as error:
        logger.log(f"Failed to save notes after corresponding-cloze removal: {error}")
        showInfo(f"Could not save the updated notes:\n{error}", parent=parent)
        return False

    removed_occurrences = sum(removed_counts.values())
    matched_cards = len(card_ids) - skipped
    message = (
        f"Removed {removed_occurrences} corresponding cloze(s) for "
        f"{matched_cards} selected card(s) from {len(changed_notes)} note(s)."
    )
    if skipped:
        message += f" Skipped {skipped} selected card(s)."
    logger.log(message)
    tooltip(message)
    return True


def _on_browser_hotkey(browser) -> bool:
    """Browser hotkey dispatch (primary and backup hotkeys).

    Cards mode: removes only each selected card's corresponding
    cloze from its own note, regardless of selection size. Notes mode:
    no individual cards are selected, so open the by-number dialog
    for the selected notes.
    """
    if not _menu_enabled():
        return False
    logger.log("Card-browser hotkey invoked (primary/backup dispatch).")
    if _browser_is_notes_mode(browser):
        return _start_for_browser(browser)
    card_ids = _selected_browser_card_ids(browser)
    return start_remove_corresponding_clozes_for_cards(browser, card_ids)


def _start_for_selected_cards(browser) -> bool:
    if _browser_is_notes_mode(browser):
        tooltip(
            "Switch the browser to Cards mode to remove the cloze of each "
            "selected card, or use 'Remove Clozes by Number...' here."
        )
        return False
    return start_remove_corresponding_clozes_for_cards(
        browser, _selected_browser_card_ids(browser)
    )


# -- browser menu-bar and context-menu hooks -----------------------------------
#
# Both actions are offered in three places, all gated by the
# ``browser_context_menu`` config option:
# - the browser's Cards and Notes menus (``browser_menus_did_init``), which
#   also makes it reachable from the right-click menu that Anki builds by
#   copying those menus' actions,
# - the browser table's right-click menu (``browser_will_show_context_menu``),
#   de-duplicated against the copied menu-bar action,
# - the sidebar right-click menu for selected tags/decks.

_MENU_ACTION_DATA = "remove-clozes-by-number"
_AUTO_MENU_ACTION_DATA = "remove-selected-cards-corresponding-clozes"


def _start_for_browser(browser) -> bool:
    return start_remove_clozes_for_notes(
        browser,
        _selected_browser_note_ids(browser),
        "Cards selected in the card browser",
    )


def _menu_has_remove_clozes_action(menu, marker: str, text_label: str) -> bool:
    """True when Anki already copied our menu-bar action into ``menu``."""
    try:
        actions = menu.actions()
    except Exception:
        return False
    for action in actions or []:
        try:
            data = action.data() if callable(getattr(action, "data", None)) else None
        except Exception:
            data = None
        if data == marker:
            return True
        text = getattr(action, "text", None)
        try:
            text = text() if callable(text) else text
        except Exception:
            text = None
        if text == text_label:
            return True
    return False


def setup_browser_menus(browser) -> None:
    """Add both actions to the browser's Cards and Notes menus."""
    if not _menu_enabled() or browser is None:
        return
    if getattr(browser, "_remove_clozes_menu_actions", None) is not None:
        return
    form = getattr(browser, "form", None)
    menus = [
        menu
        for menu in (
            getattr(form, "menu_Cards", None),
            getattr(form, "menu_Notes", None),
        )
        if menu is not None
    ]
    if not menus:
        return
    try:
        # Imported lazily so importing this module stays cheap/light.
        from aqt.qt import QAction
    except Exception:
        return

    def _make_action(text: str, marker: str, slot) -> object:
        action = QAction(text, browser)
        try:
            action.setData(marker)
        except Exception:
            pass
        action.triggered.connect(
            lambda _checked=False, b=browser, s=slot: s(b)
        )
        return action

    actions = [
        _make_action(MENU_ACTION_TEXT, _MENU_ACTION_DATA, _start_for_browser),
        _make_action(
            AUTO_MENU_ACTION_TEXT,
            _AUTO_MENU_ACTION_DATA,
            _start_for_selected_cards,
        ),
    ]
    for menu in menus:
        menu.addSeparator()
        for action in actions:
            menu.addAction(action)
    try:
        browser._remove_clozes_menu_actions = actions
    except Exception:
        pass

    try:
        from aqt.qt import QKeySequence, QShortcut

        registered = []
        for hotkey in dict.fromkeys([configured_hotkey(), configured_backup_hotkey()]):
            if not hotkey:
                continue
            shortcut = QShortcut(QKeySequence(hotkey), browser)
            shortcut.activated.connect(lambda _checked=False, b=browser: _on_browser_hotkey(b))
            registered.append(shortcut)
            logger.log(f'Registered card-browser hotkey: {hotkey}')
        browser._remove_clozes_browser_shortcuts = registered
    except Exception as error:
        logger.log(f'Failed to register card-browser hotkeys: {error}')


def on_browser_context_menu(browser, menu) -> None:
    if not _menu_enabled() or menu is None:
        return
    # Anki copies the main Cards/Notes menu actions into this menu first;
    # our menu-bar actions (same QActions) are then already present, so
    # only add whichever of the two is missing (e.g. the menu-bar setup
    # ran while the feature was disabled in config).
    has_dialog = _menu_has_remove_clozes_action(
        menu, _MENU_ACTION_DATA, MENU_ACTION_TEXT
    )
    has_auto = _menu_has_remove_clozes_action(
        menu, _AUTO_MENU_ACTION_DATA, AUTO_MENU_ACTION_TEXT
    )
    if has_dialog and has_auto:
        return

    def _add(text, slot, enabled):
        action = menu.addAction(text, lambda b=browser, s=slot: s(b))
        if action is not None and hasattr(action, "setEnabled"):
            try:
                action.setEnabled(bool(enabled))
            except Exception:
                pass

    added_separator = False

    def _ensure_separator() -> None:
        nonlocal added_separator
        if not added_separator:
            menu.addSeparator()
            added_separator = True

    if not has_dialog:
        try:
            nids = _selected_browser_note_ids(browser)
        except Exception:
            nids = []
        _ensure_separator()
        _add(MENU_ACTION_TEXT, _start_for_browser, bool(nids))

    if not has_auto and not _browser_is_notes_mode(browser):
        try:
            card_ids = _selected_browser_card_ids(browser)
        except Exception:
            card_ids = []
        _ensure_separator()
        _add(AUTO_MENU_ACTION_TEXT, _start_for_selected_cards, bool(card_ids))


def on_sidebar_context_menu(sidebar, menu, item, index) -> None:
    if not _menu_enabled() or menu is None or item is None:
        return
    item_type = _item_type_name(item)
    if item_type not in ("TAG", "DECK"):
        return

    selected_items = list(_selected_sidebar_items(sidebar, item))
    kind_label = "Tag(s)" if item_type == "TAG" else "Deck(s)"

    def _trigger(
        sb=sidebar, items=tuple(selected_items), label=kind_label
    ) -> None:
        col = getattr(mw, "col", None)
        if col is None:
            showInfo("No collection is loaded.", parent=sb)
            return
        try:
            nids = _note_ids_for_sidebar_items(col, list(items))
        except Exception as error:
            logger.log(f"Failed to resolve notes for selected {label}: {error}")
            showInfo(f"Could not find notes for the selected {label.lower()}:\n{error}", parent=sb)
            return
        names = [
            str(getattr(i, "full_name", None) or getattr(i, "name", "") or "")
            for i in items
        ]
        names_label = ", ".join(names[:3])
        if len(names) > 3:
            names_label += ", …"
        start_remove_clozes_for_notes(
            sb if sb is not None else mw,
            nids,
            f"{label}: {names_label}" if names_label else label,
        )

    menu.addSeparator()
    menu.addAction(MENU_ACTION_TEXT, _trigger)
