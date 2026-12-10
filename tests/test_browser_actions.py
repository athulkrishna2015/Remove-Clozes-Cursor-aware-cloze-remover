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
    def __init__(self, nid, fields):
        self.id = nid
        self.nid = nid
        self.fields = list(fields)


class FakeCol:
    def __init__(self, notes=None, cards=None, search_results=None):
        self.notes = dict(notes or {})
        self.cards = dict(cards or {})  # cid -> nid
        self.search_results = dict(search_results or {})
        self.queries = []
        self.saved = []

    def get_note(self, nid):
        return self.notes[nid]

    def get_card(self, cid):
        return types.SimpleNamespace(nid=self.cards[cid])

    def build_search_string(self, node):
        return node if isinstance(node, str) else node.query

    def find_notes(self, query):
        self.queries.append(query)
        return list(self.search_results[query])

    def update_notes(self, notes):
        self.saved.extend(notes)


class FakeAction:
    def __init__(self):
        self.enabled = None

    def setEnabled(self, enabled):
        self.enabled = enabled


class FakeMenu:
    def __init__(self):
        self.actions = []  # (text, callable, FakeAction)
        self.separators = 0

    def addSeparator(self):
        self.separators += 1

    def addAction(self, text, fn=None):
        action = FakeAction()
        self.actions.append((text, fn, action))
        return action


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

        self.assertEqual(len(menu.actions), 1)
        text, fn, action = menu.actions[0]
        self.assertEqual(text, "Remove Clozes by Number...")
        self.assertTrue(action.enabled)
        fn()  # trigger with fresh selection; dialog cancelled
        self.assertEqual(dialog.calls[0]["total_notes"], 2)  # deduplicated

    def test_browser_menu_disabled_without_selection(self):
        browser = types.SimpleNamespace(selected_notes=lambda: [])
        menu = FakeMenu()
        self.mod.on_browser_context_menu(browser, menu)
        self.assertFalse(menu.actions[0][2].enabled)

    def test_browser_menu_hidden_when_config_disabled(self):
        mod, _state = load_browser_actions_module({"browser_context_menu": False})
        menu = FakeMenu()
        mod.on_browser_context_menu(
            types.SimpleNamespace(selected_notes=lambda: [1]), menu
        )
        self.assertEqual(menu.actions, [])

    def test_selected_browser_note_ids_falls_back_to_cards(self):
        col = FakeCol(cards={101: 7, 102: 7, 103: 8})
        browser = types.SimpleNamespace(selected_cards=lambda: [101, 102, 103])
        self.assertEqual(self.mod._selected_browser_note_ids(browser, col), [7, 8])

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

        self.assertEqual(len(menu.actions), 1)
        menu.actions[0][1]()  # trigger; dialog cancelled
        self.assertEqual(col.queries, ['(tag:"parent") OR (tag:"other")'])
        self.assertEqual(dialog.calls[0]["total_notes"], 2)
        self.assertIn("Tag(s): parent, other", dialog.calls[0]["scope_label"])

    def test_sidebar_menu_ignores_non_tag_deck_items(self):
        item = FakeItem("NOTETYPE", "Basic")
        menu = FakeMenu()
        self.mod.on_sidebar_context_menu(FakeSidebar([item]), menu, item, object())
        self.assertEqual(menu.actions, [])

    def test_sidebar_note_ids_fallback_search_string(self):
        col = FakeCol()
        col.build_search_string = None
        col.search_results = {'deck:"Foo::Bar"': [5]}
        item = FakeItem("DECK", "Foo::Bar", search_node=object())
        self.assertEqual(self.mod._note_ids_for_sidebar_items(col, [item]), [5])
        self.assertEqual(col.queries, ['deck:"Foo::Bar"'])


if __name__ == "__main__":
    unittest.main()
