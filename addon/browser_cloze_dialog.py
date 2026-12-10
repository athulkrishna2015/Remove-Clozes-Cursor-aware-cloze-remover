# -*- coding: utf-8 -*-
"""Dialog for picking cloze numbers to remove from selected notes.

Shown from the card-browser context menus (selected cards, or selected
tags/decks in the browser sidebar). The caller scans the target notes
first and passes the per-number counts, so the dialog itself never
touches the collection.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Optional, Set

from aqt.qt import *


def _plural(count: int, singular: str, plural: str) -> str:
    return singular if count == 1 else plural


class RemoveClozesByNumberDialog(QDialog):
    def __init__(
        self,
        parent,
        *,
        scope_label: str,
        total_notes: int,
        notes_with_clozes: int,
        occurrence_counts: Mapping[int, int],
        note_counts: Optional[Mapping[int, int]] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Remove Clozes by Number")
        self.setMinimumSize(440, 420)
        self.resize(480, 520)

        self._occurrence_counts = dict(occurrence_counts)
        self._note_counts = dict(note_counts or {})
        self._checkboxes: dict[int, QCheckBox] = {}

        layout = QVBoxLayout(self)

        scope_text = QLabel(scope_label)
        scope_text.setWordWrap(True)
        layout.addWidget(scope_text)

        summary = QLabel(
            f"{total_notes} {_plural(total_notes, 'note', 'notes')} in scope, "
            f"{notes_with_clozes} {_plural(notes_with_clozes, 'contains', 'contain')} clozes. "
            "Tick the cloze numbers to remove from all of them:"
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)

        if self._occurrence_counts:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            container = QWidget()
            list_layout = QVBoxLayout(container)
            list_layout.setContentsMargins(0, 0, 0, 0)
            for cloze_num in sorted(self._occurrence_counts):
                occurrences = self._occurrence_counts[cloze_num]
                notes = self._note_counts.get(cloze_num, 0)
                label = (
                    f"c{cloze_num} — {occurrences} "
                    f"{_plural(occurrences, 'occurrence', 'occurrences')}"
                )
                if notes:
                    label += (
                        f" in {notes} {_plural(notes, 'note', 'notes')}"
                    )
                checkbox = QCheckBox(label)
                checkbox.toggled.connect(self._update_remove_button)
                self._checkboxes[cloze_num] = checkbox
                list_layout.addWidget(checkbox)
            list_layout.addStretch()
            scroll.setWidget(container)
            layout.addWidget(scroll, 1)
        else:
            layout.addWidget(QLabel("No cloze deletions found."), 1)

        selection_layout = QHBoxLayout()
        for text, slot in (
            ("Select all", self._select_all),
            ("Select none", self._select_none),
            ("Invert", self._invert_selection),
        ):
            button = QPushButton(text)
            button.clicked.connect(slot)
            selection_layout.addWidget(button)
        selection_layout.addStretch()
        layout.addLayout(selection_layout)

        warning = QLabel(
            "The cloze text is kept; only the {{c…::…}} markup (and any ::hint) "
            "is removed. Cards created by the removed clozes will become empty "
            "cards (as when editing a note by hand) — remove them via "
            "Cards > Empty Cards if you no longer want them. "
            "You can undo afterwards with Ctrl+Z."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)
        buttons.addWidget(cancel_button)
        self.remove_button = QPushButton("Remove Clozes")
        self.remove_button.setDefault(True)
        self.remove_button.clicked.connect(self.accept)
        buttons.addWidget(self.remove_button)
        layout.addLayout(buttons)

        self._update_remove_button()

    # -- selection helpers ---------------------------------------------------

    def _set_all_checked(self, checked: bool) -> None:
        for checkbox in self._checkboxes.values():
            checkbox.setChecked(checked)

    def _select_all(self) -> None:
        self._set_all_checked(True)

    def _select_none(self) -> None:
        self._set_all_checked(False)

    def _invert_selection(self) -> None:
        for checkbox in self._checkboxes.values():
            checkbox.setChecked(not checkbox.isChecked())

    def _update_remove_button(self, *_args) -> None:
        selected = self.selected_numbers()
        if not selected:
            self.remove_button.setText("Remove Clozes")
            self.remove_button.setEnabled(False)
            return
        occurrences = sum(self._occurrence_counts.get(num, 0) for num in selected)
        numbers = ", ".join(f"c{num}" for num in sorted(selected))
        self.remove_button.setText(
            f"Remove {numbers} ({occurrences} "
            f"{_plural(occurrences, 'occurrence', 'occurrences')})"
        )
        self.remove_button.setEnabled(True)

    # -- public API ------------------------------------------------------------

    def selected_numbers(self) -> Set[int]:
        return {
            num for num, checkbox in self._checkboxes.items() if checkbox.isChecked()
        }

    def accept(self) -> None:
        if not self.selected_numbers():
            return
        super().accept()


def show_remove_clozes_dialog(
    parent,
    *,
    scope_label: str,
    total_notes: int,
    notes_with_clozes: int,
    occurrence_counts: Mapping[int, int],
    note_counts: Optional[Mapping[int, int]] = None,
) -> Optional[Set[int]]:
    """Show the dialog; return the chosen cloze numbers, or None if cancelled."""
    dialog = RemoveClozesByNumberDialog(
        parent,
        scope_label=scope_label,
        total_notes=total_notes,
        notes_with_clozes=notes_with_clozes,
        occurrence_counts=occurrence_counts,
        note_counts=note_counts,
    )
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    selected = dialog.selected_numbers()
    return selected or None
