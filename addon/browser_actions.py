# -*- coding: utf-8 -*-
"""Card-browser context-menu actions: remove clozes by cloze number.

Two entry points share one flow (scan -> pick numbers -> remove):

- Right-clicking selected cards/notes in the browser table
  (``browser_will_show_context_menu``).
- Right-clicking selected tags or decks in the browser sidebar
  (``browser_sidebar_will_show_context_menu``), which applies to every
  note matching the selected tag(s)/deck(s), sub-tags/sub-decks included
  (the same semantics as clicking the item in the sidebar).

The actual text rewriting lives in :mod:`cloze_text`; this module only
resolves which notes are in scope and drives the dialog/progress UI.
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
_PROGRESS_THRESHOLD = 200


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


def _collect_changed_notes(
    col,
    nids: Sequence,
    target_numbers: Iterable[int],
    progress: Optional[_Progress] = None,
) -> Tuple[List, Counter]:
    """Load notes and rewrite fields; notes are modified but not yet saved."""
    targets = {int(num) for num in target_numbers}
    changed_notes: List = []
    removed_total: Counter = Counter()
    for index, nid in enumerate(nids, start=1):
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
    return changed_notes, removed_total


def _default_dialog_factory(parent, **kwargs):
    from .browser_cloze_dialog import show_remove_clozes_dialog

    return show_remove_clozes_dialog(parent, **kwargs)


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
        checkpoint = getattr(mw, "checkpoint", None)
        if callable(checkpoint):
            checkpoint("Remove Clozes by Number")
        _save_notes(col, changed_notes)
    except Exception as error:
        logger.log(f"Failed to save notes after cloze removal: {error}")
        showInfo(f"Could not save the updated notes:\n{error}", parent=parent)
        return False

    reset = getattr(mw, "reset", None)
    if callable(reset):
        try:
            reset()
        except Exception:
            pass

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


# -- context-menu hooks ----------------------------------------------------------


def on_browser_context_menu(browser, menu) -> None:
    if not _menu_enabled() or menu is None:
        return
    try:
        nids = _selected_browser_note_ids(browser)
    except Exception:
        nids = []
    menu.addSeparator()
    action = menu.addAction(
        MENU_ACTION_TEXT,
        lambda b=browser: start_remove_clozes_for_notes(
            b,
            _selected_browser_note_ids(b),
            "Cards selected in the card browser",
        ),
    )
    if action is not None and hasattr(action, "setEnabled"):
        try:
            action.setEnabled(bool(nids))
        except Exception:
            pass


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
