import importlib.util
import sys
import types
import unittest
from pathlib import Path


def load_browser_actions_module(config=None):
    state = {"tooltips": [], "show_infos": [], "logs": []}

    aqt = types.ModuleType("aqt")
    utils = types.ModuleType("aqt.utils")
    utils.tooltip = lambda text=None, *_a, **_k: state["tooltips"].append(text)
    utils.showInfo = lambda text=None, *_a, **_k: state["show_infos"].append(text)

    class DummyAddonManager:
        def __init__(self, cfg):
            self._cfg = cfg if cfg is not None else {}

        def getConfig(self, _name):
            return self._cfg

    aqt.mw = types.SimpleNamespace(addonManager=DummyAddonManager(config))
    sys.modules["aqt"] = aqt
    sys.modules["aqt.utils"] = utils

    qt = types.ModuleType("aqt.qt")
    qt.QAction = FakeQAction
    qt.QShortcut = FakeShortcut
    qt.QKeySequence = FakeKeySequence
    sys.modules["aqt.qt"] = qt

    addon_dir = Path(__file__).resolve().parents[1] / "addon"
    module_path = addon_dir / "browser_actions.py"
    module_name = "browser_actions_module_under_test"
    spec = importlib.util.spec_from_file_location(
        module_name, module_path, submodule_search_locations=[str(addon_dir)]
    )
    module = importlib.util.module_from_spec(spec)
    module.__package__ = module_name
    sys.modules[module_name] = module

    logger_mock = types.ModuleType("logger")
    logger_mock.log = lambda msg="": state["logs"].append(msg)
    sys.modules[f"{module_name}.logger"] = logger_mock

    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module, state


class FakeNote:
    def __init__(self, nid, fields, mid=1):
        self.id = nid
        self.nid = nid
        self.mid = mid
        self.fields = list(fields)


class FakeCol:
    def __init__(self, notes=None, cards=None, search_results=None):
        self.notes = dict(notes or {})
        self.cards = dict(cards or {})  # cid -> nid or (nid, ord)
        self.search_results = dict(search_results or {})
        self.queries = []
        self.saved = []
        # Default: a cloze note type (field ord 0 uses the cloze: filter).
        self.models = types.SimpleNamespace(cloze_fields=lambda mid: [0])

    def get_note(self, nid):
        return self.notes[nid]

    def get_card(self, cid):
        value = self.cards[cid]
        if isinstance(value, tuple):
            return types.SimpleNamespace(nid=value[0], ord=value[1])
        return types.SimpleNamespace(nid=value, ord=0)

    def build_search_string(self, node):
        return node if isinstance(node, str) else node.query

    def find_notes(self, query):
        self.queries.append(query)
        return list(self.search_results[query])

    def update_notes(self, notes):
        self.saved.extend(notes)


class FakeAction:
    def __init__(self, text=None):
        self.enabled = None
        self._text = text
        self._data = None

    def setShortcuts(self, shortcuts):
        self._shortcuts = [s.sequence for s in shortcuts]

    def shortcuts(self):
        return list(getattr(self, "_shortcuts", []))

    def setEnabled(self, enabled):
        self.enabled = enabled

    def text(self):
        return self._text

    def data(self):
        return self._data

    def setData(self, value):
        self._data = value


class _FakeSignal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)


class FakeQAction:
    """Stand-in for aqt.qt.QAction (created via QAction(text, parent))."""

    def __init__(self, text, parent=None):
        self._text = text
        self._parent = parent
        self._data = None
        self.enabled = None
        self.triggered = _FakeSignal()

    def text(self):
        return self._text

    def data(self):
        return self._data

    def setData(self, value):
        self._data = value

    def setEnabled(self, enabled):
        self.enabled = enabled


class FakeKeySequence:
    def __init__(self, sequence):
        self.sequence = sequence


class FakeShortcut:
    def __init__(self, key, parent=None, activated=None):
        self.key = key
        self.parent = parent
        self.activated = _FakeSignal()
        if activated is not None:
            self.activated.connect(activated)


class FakeMenu:
    def __init__(self):
        self.added = []  # (text-or-action, callable, action) added via addAction
        self._qactions = []
        self.separators = 0

    def addSeparator(self):
        self.separators += 1

    def actions(self):
        return list(self._qactions)

    def addAction(self, text, fn=None):
        if isinstance(text, str):
            action = FakeAction(text)
            self._qactions.append(action)
            self.added.append((text, fn, action))
            return action
        self._qactions.append(text)
        self.added.append((text, fn, text))
        return text


class FakeItem:
    def __init__(self, type_name, full_name, search_node=None):
        self.item_type = types.SimpleNamespace(name=type_name)
        self.full_name = full_name
        self.name = full_name.split("::")[-1]
        self.search_node = search_node


class FakeSidebar:
    def __init__(self, selected):
        self._selected = list(selected)

    def _selected_items(self):
        return list(self._selected)


class FakeDialogFactory:
    """Stands in for show_remove_clozes_dialog; records its kwargs."""

    def __init__(self, result):
        self.result = result
        self.calls = []

    def __call__(self, parent, **kwargs):
        self.calls.append(kwargs)
        return self.result


def sample_col():
    return FakeCol(
        notes={
            1: FakeNote(1, ["{{c1::a}} {{c2::b}}"]),
            2: FakeNote(2, ["no clozes here"]),
            3: FakeNote(3, ["{{c2::c}} and {{c2::d}}"]),
        }
    )


class BrowserActionsTests(unittest.TestCase):
    def setUp(self):
        self.mod, self.state = load_browser_actions_module()

    def test_scan_counts_occurrences_and_notes(self):
        col = sample_col()
        occ, per_note, notes_with = self.mod._scan_note_ids(col, [1, 2, 3])
        self.assertEqual(dict(occ), {1: 1, 2: 3})
        self.assertEqual(dict(per_note), {1: 1, 2: 2})
        self.assertEqual(notes_with, 2)

    def test_collect_changed_notes_and_save(self):
        col = sample_col()
        changed, removed = self.mod._collect_changed_notes(col, [1, 2, 3], {2})
        self.assertEqual([note.id for note in changed], [1, 3])
        self.assertEqual(sum(removed.values()), 3)
        self.assertEqual(col.notes[1].fields, ["{{c1::a}} b"])
        self.assertEqual(col.saved, [])  # not saved yet

        self.mod._save_notes(col, changed)
        self.assertEqual([note.id for note in col.saved], [1, 3])

    def test_start_flow_removes_only_chosen_number(self):
        col = sample_col()
        self.mod.mw.col = col
        calls = {"checkpoint": [], "reset": 0}
        self.mod.mw.checkpoint = lambda name: calls["checkpoint"].append(name)
        self.mod.mw.reset = lambda *a, **k: calls.__setitem__("reset", calls["reset"] + 1)
        dialog = FakeDialogFactory({2})

        result = self.mod.start_remove_clozes_for_notes(
            object(), [1, 2, 3], "scope", col=col, dialog_factory=dialog
        )

        self.assertTrue(result)
        self.assertEqual(len(dialog.calls), 1)
        call = dialog.calls[0]
        self.assertEqual(call["total_notes"], 3)
        self.assertEqual(call["notes_with_clozes"], 2)
        self.assertEqual(call["occurrence_counts"], {1: 1, 2: 3})
        self.assertEqual(col.notes[1].fields, ["{{c1::a}} b"])
        self.assertEqual(col.notes[3].fields, ["c and d"])
        self.assertEqual(calls["checkpoint"], ["Remove Clozes by Number"])
        self.assertEqual(calls["reset"], 1)
        self.assertTrue(any("c2" in t for t in self.state["tooltips"]))

    def test_start_flow_no_clozes_skips_dialog(self):
        col = FakeCol(notes={1: FakeNote(1, ["plain"])})
        dialog = FakeDialogFactory({1})
        result = self.mod.start_remove_clozes_for_notes(
            object(), [1], "scope", col=col, dialog_factory=dialog
        )
        self.assertFalse(result)
        self.assertEqual(dialog.calls, [])
        self.assertTrue(any("No cloze" in t for t in self.state["tooltips"]))

    def test_start_flow_cancelled_leaves_notes_unchanged(self):
        col = sample_col()
        result = self.mod.start_remove_clozes_for_notes(
            object(), [1], "scope", col=col, dialog_factory=FakeDialogFactory(None)
        )
        self.assertFalse(result)
        self.assertEqual(col.notes[1].fields, ["{{c1::a}} {{c2::b}}"])
        self.assertEqual(col.saved, [])

    def test_start_flow_empty_selection(self):
        result = self.mod.start_remove_clozes_for_notes(object(), [], "scope")
        self.assertFalse(result)
        self.assertTrue(any("Select" in t for t in self.state["tooltips"]))

    def test_browser_menu_adds_action_and_uses_selected_notes(self):
        col = sample_col()
        self.mod.mw.col = col
        dialog = FakeDialogFactory(None)  # cancel: no changes, just wiring
        self.mod._default_dialog_factory = dialog
        browser = types.SimpleNamespace(selected_notes=lambda: [1, 1, 3])
        menu = FakeMenu()

        self.mod.on_browser_context_menu(browser, menu)

        self.assertEqual(len(menu.added), 2)
        text, fn, action = menu.added[0]
        self.assertEqual(text, "Remove Clozes by Number...")
        self.assertTrue(action.enabled)
        fn()  # trigger with fresh selection; dialog cancelled
        self.assertEqual(dialog.calls[0]["total_notes"], 2)  # deduplicated
        # The automatic per-selected-card action sits next to it; this fake
        # browser has no selected_cards(), so it is disabled.
        auto_text, _auto_fn, auto_action = menu.added[1]
        self.assertEqual(
            auto_text, "Remove Corresponding Clozes from Selected Cards"
        )
        self.assertFalse(auto_action.enabled)

    def test_browser_menu_disabled_without_selection(self):
        browser = types.SimpleNamespace(selected_notes=lambda: [])
        menu = FakeMenu()
        self.mod.on_browser_context_menu(browser, menu)
        self.assertEqual(len(menu.added), 2)
        for _text, _fn, action in menu.added:
            self.assertFalse(action.enabled)

    def test_browser_menu_dedupes_copied_menu_bar_actions(self):
        menu = FakeMenu()
        for marker in (
            self.mod._MENU_ACTION_DATA,
            self.mod._AUTO_MENU_ACTION_DATA,
        ):
            copied = FakeAction("copied")
            copied.setData(marker)
            menu._qactions.append(copied)
        browser = types.SimpleNamespace(selected_notes=lambda: [1])
        self.mod.on_browser_context_menu(browser, menu)
        self.assertEqual(menu.added, [])

    def test_browser_menu_hidden_when_config_disabled(self):
        mod, _state = load_browser_actions_module({"browser_context_menu": False})
        menu = FakeMenu()
        mod.on_browser_context_menu(
            types.SimpleNamespace(selected_notes=lambda: [1]), menu
        )
        self.assertEqual(menu.added, [])

    def test_selected_browser_note_ids_falls_back_to_cards(self):
        col = FakeCol(cards={101: 7, 102: 7, 103: 8})
        browser = types.SimpleNamespace(selected_cards=lambda: [101, 102, 103])
        self.assertEqual(self.mod._selected_browser_note_ids(browser, col), [7, 8])

    # -- automatic removal for selected cards --------------------------------

    def _corresponding_col(self, notes, cards):
        col = FakeCol(notes=notes, cards=cards)
        self.mod.mw.col = col
        calls = {"checkpoint": [], "reset": 0}
        self.mod.mw.checkpoint = lambda name: calls["checkpoint"].append(name)
        self.mod.mw.reset = lambda *a, **k: calls.__setitem__(
            "reset", calls["reset"] + 1
        )
        return col, calls

    def test_corresponding_cloze_removed_per_selected_card_only(self):
        # User's example: c1 card of note 1 and c2 card of note 2 selected.
        col, calls = self._corresponding_col(
            {
                1: FakeNote(1, ["{{c1::a}} {{c2::b}}"]),
                2: FakeNote(2, ["{{c1::x}} {{c2::y}}"]),
            },
            cards={101: (1, 0), 102: (2, 1)},  # ord 0 -> c1, ord 1 -> c2
        )
        result = self.mod.start_remove_corresponding_clozes_for_cards(
            object(), [101, 102], col=col
        )
        self.assertTrue(result)
        self.assertEqual(col.notes[1].fields, ["a {{c2::b}}"])  # only c1 gone
        self.assertEqual(col.notes[2].fields, ["{{c1::x}} y"])  # only c2 gone
        self.assertEqual(calls["checkpoint"], ["Remove Corresponding Clozes"])
        self.assertEqual(calls["reset"], 1)
        self.assertTrue(
            any("2 selected card(s)" in t for t in self.state["tooltips"])
        )

    def test_corresponding_both_cards_of_one_note_removes_both_numbers(self):
        col, _calls = self._corresponding_col(
            {
                1: FakeNote(1, ["{{c1::a}} {{c2::b}} {{c3::c}}"]),
                2: FakeNote(2, ["{{c1::x}}"]),
            },
            cards={101: (1, 0), 102: (1, 2)},  # c1 and c3 cards of note 1
        )
        result = self.mod.start_remove_corresponding_clozes_for_cards(
            object(), [101, 102], col=col
        )
        self.assertTrue(result)
        self.assertEqual(col.notes[1].fields, ["a {{c2::b}} c"])
        self.assertEqual(col.notes[2].fields, ["{{c1::x}}"])  # untouched

    def test_corresponding_nonconsecutive_cloze_number(self):
        col, _calls = self._corresponding_col(
            {1: FakeNote(1, ["{{c2::b}} {{c5::e}}"])},
            cards={105: (1, 4)},  # ord 4 -> c5
        )
        result = self.mod.start_remove_corresponding_clozes_for_cards(
            object(), [105], col=col
        )
        self.assertTrue(result)
        self.assertEqual(col.notes[1].fields, ["{{c2::b}} e"])

    def test_corresponding_skips_non_cloze_and_stale_cards(self):
        col, _calls = self._corresponding_col(
            {
                1: FakeNote(1, ["{{c2::b}}"]),  # c1 card is stale (no c1)
                2: FakeNote(2, ["{{c1::x}} {{c2::y}}"], mid=99),
            },
            cards={101: (1, 0), 102: (2, 1), 103: (2, 0)},
        )
        col.models.cloze_fields = lambda mid: [] if mid == 99 else [0]
        result = self.mod.start_remove_corresponding_clozes_for_cards(
            object(), [101, 102, 103], col=col
        )
        self.assertFalse(result)
        self.assertEqual(col.notes[1].fields, ["{{c2::b}}"])
        self.assertEqual(col.notes[2].fields, ["{{c1::x}} {{c2::y}}"])
        self.assertTrue(
            any("None of the selected cards" in t for t in self.state["tooltips"])
        )

    def test_corresponding_mixed_selection_reports_skipped(self):
        col, _calls = self._corresponding_col(
            {
                1: FakeNote(1, ["{{c1::a}} {{c2::b}}"]),
                2: FakeNote(2, ["{{c2::only}}"]),
            },
            cards={101: (1, 0), 102: (2, 0)},  # 102 is a stale c1 card
        )
        result = self.mod.start_remove_corresponding_clozes_for_cards(
            object(), [101, 102], col=col
        )
        self.assertTrue(result)
        self.assertEqual(col.notes[1].fields, ["a {{c2::b}}"])
        self.assertEqual(col.notes[2].fields, ["{{c2::only}}"])
        self.assertTrue(
            any("Skipped 1 selected card(s)" in t for t in self.state["tooltips"])
        )

    def test_corresponding_targets_mapping(self):
        col = FakeCol(
            notes={
                1: FakeNote(1, ["{{c1::a}} {{c2::b}}"]),
                2: FakeNote(2, ["{{c1::x}} {{c2::y}}"]),
            },
            cards={101: (1, 0), 102: (2, 1), 103: (1, 1)},
        )
        mapping, skipped = self.mod._cloze_targets_for_card_ids(
            col, [101, 102, 103]
        )
        self.assertEqual(mapping, {1: {1, 2}, 2: {2}})
        self.assertEqual(skipped, 0)

    def test_start_for_selected_cards_notes_mode_tooltip(self):
        browser = types.SimpleNamespace(
            table=types.SimpleNamespace(is_notes_mode=lambda: True),
            selected_cards=lambda: [101],
        )
        self.assertFalse(self.mod._start_for_selected_cards(browser))
        self.assertTrue(
            any("Cards mode" in t for t in self.state["tooltips"])
        )

    def test_setup_browser_menus_adds_both_actions_idempotently(self):
        col, _calls = self._corresponding_col(
            {1: FakeNote(1, ["{{c1::a}} {{c2::b}}"])},
            cards={101: (1, 0)},
        )
        cards_menu = FakeMenu()
        notes_menu = FakeMenu()
        browser = types.SimpleNamespace(
            form=types.SimpleNamespace(
                menu_Cards=cards_menu, menu_Notes=notes_menu
            ),
            selected_cards=lambda: [101],
        )
        self.mod.setup_browser_menus(browser)
        self.mod.setup_browser_menus(browser)  # second call is a no-op

        for menu in (cards_menu, notes_menu):
            texts = [text.text() for text, _fn, _a in menu.added]
            self.assertEqual(
                texts,
                [
                    "Remove Clozes by Number...",
                    "Remove Corresponding Clozes from Selected Cards",
                ],
            )
            self.assertEqual(menu.separators, 1)

        # Triggering the automatic action from the menu bar removes only c1.
        auto_action = cards_menu.added[1][0]
        auto_action.triggered.callbacks[0]()
        self.assertEqual(col.notes[1].fields, ["a {{c2::b}}"])

    def test_hotkey_multiple_cards_removes_only_corresponding(self):
        # >=2 selected cards: only each card corresponding cloze goes.
        col, calls = self._corresponding_col(
            {
                1: FakeNote(1, ["{{c1::a}} {{c2::b}}"]),
                2: FakeNote(2, ["{{c1::x}} {{c2::y}} {{c3::z}}"]),
                3: FakeNote(3, ["{{c1::keep}}"]),
            },
            cards={101: (1, 0), 102: (2, 1)},
        )
        browser = types.SimpleNamespace(selected_cards=lambda: [101, 102])
        self.assertTrue(self.mod._on_browser_hotkey(browser))
        self.assertEqual(col.notes[1].fields, ["a {{c2::b}}"])
        self.assertEqual(col.notes[2].fields, ["{{c1::x}} y {{c3::z}}"])
        self.assertEqual(col.notes[3].fields, ["{{c1::keep}}"])
        self.assertEqual(calls["checkpoint"], ["Remove Corresponding Clozes"])

    def test_hotkey_single_card_removes_only_corresponding(self):
        col, _calls = self._corresponding_col(
            {1: FakeNote(1, ["{{c1::a}} {{c2::b}}"])},
            cards={101: (1, 0)},
        )
        browser = types.SimpleNamespace(selected_cards=lambda: [101])
        self.assertTrue(self.mod._on_browser_hotkey(browser))
        self.assertEqual(col.notes[1].fields, ["a {{c2::b}}"])

    def test_hotkey_notes_mode_opens_dialog(self):
        col = sample_col()
        self.mod.mw.col = col
        dialog = FakeDialogFactory(None)  # cancel: wiring only
        self.mod._default_dialog_factory = dialog
        browser = types.SimpleNamespace(
            selected_notes=lambda: [1, 3],
            table=types.SimpleNamespace(is_notes_mode=lambda: True),
        )
        self.assertFalse(self.mod._on_browser_hotkey(browser))
        self.assertEqual(dialog.calls[0]["total_notes"], 2)

    def test_setup_browser_menus_registers_hotkeys(self):
        col, _calls = self._corresponding_col(
            {1: FakeNote(1, ["{{c1::a}} {{c2::b}}"])},
            cards={101: (1, 0), 102: (1, 1)},
        )
        browser = types.SimpleNamespace(
            form=types.SimpleNamespace(menu_Cards=FakeMenu(), menu_Notes=FakeMenu()),
            selected_cards=lambda: [101, 102],
        )
        self.mod.setup_browser_menus(browser)
        shortcuts = browser._remove_clozes_browser_shortcuts
        self.assertEqual(
            [s.key.sequence for s in shortcuts],
            ["Ctrl+Alt+Shift+R", "Ctrl+Shift+R"],
        )
        # Activating a shortcut with 2 cards of one note removes both numbers.
        shortcuts[0].activated.callbacks[0]()
        self.assertEqual(col.notes[1].fields, ["a b"])

    def test_sidebar_menu_for_selected_tags_resolves_search_nodes(self):
        node1 = types.SimpleNamespace(query='tag:"parent"')
        node2 = types.SimpleNamespace(query='tag:"other"')
        tag1 = FakeItem("TAG", "parent", node1)
        tag2 = FakeItem("TAG", "other", node2)
        deck = FakeItem("DECK", "SomeDeck")
        sidebar = FakeSidebar([tag1, tag2, deck])
        col = sample_col()
        self.mod.mw.col = col
        col.search_results = {'(tag:"parent") OR (tag:"other")': [1, 3]}
        dialog = FakeDialogFactory(None)
        self.mod._default_dialog_factory = dialog
        menu = FakeMenu()

        self.mod.on_sidebar_context_menu(sidebar, menu, tag1, object())

        self.assertEqual(len(menu.added), 1)
        menu.added[0][1]()  # trigger; dialog cancelled
        self.assertEqual(col.queries, ['(tag:"parent") OR (tag:"other")'])
        self.assertEqual(dialog.calls[0]["total_notes"], 2)
        self.assertIn("Tag(s): parent, other", dialog.calls[0]["scope_label"])

    def test_sidebar_menu_ignores_non_tag_deck_items(self):
        item = FakeItem("NOTETYPE", "Basic")
        menu = FakeMenu()
        self.mod.on_sidebar_context_menu(FakeSidebar([item]), menu, item, object())
        self.assertEqual(menu.added, [])

    def test_sidebar_note_ids_fallback_search_string(self):
        col = FakeCol()
        col.build_search_string = None
        col.search_results = {'deck:"Foo::Bar"': [5]}
        item = FakeItem("DECK", "Foo::Bar", search_node=object())
        self.assertEqual(self.mod._note_ids_for_sidebar_items(col, [item]), [5])
        self.assertEqual(col.queries, ['deck:"Foo::Bar"'])


    def test_corresponding_cloze_removes_single_number_from_multi_cloze(self):
        note = FakeNote(
            1,
            [
                "{{c1::-té}}, {{c2::-sion}}, or {{c3::-tion}} "
                "are {{c1,2,3,4::feminine}}."
            ],
        )
        col = FakeCol(
            notes={1: note},
            cards={
                10: (1, 1),  # c2
                11: (1, 3),  # c4
            },
        )
        ok = self.mod.start_remove_corresponding_clozes_for_cards(
            None, [10], col=col
        )
        self.assertTrue(ok)
        self.assertEqual(
            note.fields[0],
            "{{c1::-té}}, -sion, or {{c3::-tion}} are {{c1,3,4::feminine}}.",
        )

        ok2 = self.mod.start_remove_corresponding_clozes_for_cards(
            None, [11], col=col
        )
        self.assertTrue(ok2)
        self.assertEqual(
            note.fields[0],
            "{{c1::-té}}, -sion, or {{c3::-tion}} are {{c1,3::feminine}}.",
        )

if __name__ == "__main__":
    unittest.main()
