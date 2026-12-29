import importlib.util
import sys
import types
import unittest
from pathlib import Path

def load_addon_module(config: dict | None = None):
    aqt = types.ModuleType("aqt")
    qt = types.ModuleType("aqt.qt")
    utils = types.ModuleType("aqt.utils")
    gui_hooks = types.ModuleType("aqt.gui_hooks")

    # Mock Editor
    editor = types.ModuleType("aqt.editor")
    class Editor:
        pass
    editor.Editor = Editor
    sys.modules["aqt.editor"] = editor

    # Mock Reviewer
    reviewer = types.ModuleType("aqt.reviewer")
    class Reviewer:
        pass
    reviewer.Reviewer = Reviewer
    sys.modules["aqt.reviewer"] = reviewer

    # Mock Browser/Previewer
    browser = types.ModuleType("aqt.browser")
    previewer = types.ModuleType("aqt.browser.previewer")
    class MultiCardPreviewer:
        pass
    previewer.MultiCardPreviewer = MultiCardPreviewer
    sys.modules["aqt.browser"] = browser
    sys.modules["aqt.browser.previewer"] = previewer

    class DummyAction:
        def __init__(self, *args, **kwargs):
            pass

    class DummyAddonManager:
        def __init__(self, cfg):
            self._cfg = cfg

        def getConfig(self, _name):
            return self._cfg

        def setConfigAction(self, _name, _callback):
            return None

        def writeConfig(self, _name, cfg):
            self._cfg = cfg
            
        def setWebExports(self, *args, **kwargs):
            pass

    qt.QAction = DummyAction

    class DummyKeySequence:
        def __init__(self, sequence):
            self.sequence = sequence

    class DummyShortcut:
        instances = []

        def __init__(self, key, parent=None, activated=None):
            self.key = key
            self.parent = parent
            self.activated_callback = activated
            DummyShortcut.instances.append(self)

    qt.QShortcut = DummyShortcut
    qt.QKeySequence = DummyKeySequence
    utils.tooltip = lambda *_args, **_kwargs: None
    utils.showInfo = lambda *_args, **_kwargs: None
    gui_hooks.editor_did_init_buttons = []
    gui_hooks.webview_will_set_content = []
    gui_hooks.browser_will_show_context_menu = []
    gui_hooks.browser_sidebar_will_show_context_menu = []
    gui_hooks.browser_menus_did_init = []
    aqt.mw = types.SimpleNamespace(addonManager=DummyAddonManager(config or {}))

    sys.modules["aqt"] = aqt
    sys.modules["aqt.qt"] = qt
    sys.modules["aqt.utils"] = utils
    sys.modules["aqt.gui_hooks"] = gui_hooks

    module_path = Path(__file__).resolve().parents[1] / "addon" / "__init__.py"
    module_name = "addon_module_under_test"
    spec = importlib.util.spec_from_file_location(
        module_name, module_path, submodule_search_locations=[str(module_path.parent)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    assert spec.loader is not None
    # Mock .config import since it might fail in test env
    sys.modules[f"{module_name}.config"] = types.ModuleType("config")
    sys.modules[f"{module_name}.config"].init_config = lambda: None
    
    spec.loader.exec_module(module)
    return module

class ClozeParsingTests(unittest.TestCase):
    def test_module_loads(self):
        mod = load_addon_module()
        self.assertIsNotNone(mod)
        self.assertEqual(len(sys.modules["aqt.gui_hooks"].editor_did_init_buttons), 1)
        self.assertEqual(len(sys.modules["aqt.gui_hooks"].webview_will_set_content), 1)
        self.assertEqual(len(sys.modules["aqt.gui_hooks"].browser_will_show_context_menu), 1)
        self.assertEqual(
            len(sys.modules["aqt.gui_hooks"].browser_sidebar_will_show_context_menu), 1
        )
        self.assertEqual(len(sys.modules["aqt.gui_hooks"].browser_menus_did_init), 1)

    def test_default_hotkey(self):
        mod = load_addon_module()
        self.assertEqual(mod._configured_hotkey(), "Ctrl+Alt+Shift+R")

    def test_v301_default_migrates_once_at_startup(self):
        # Loading the module runs the one-time migration: the stored
        # v3.0.1 default is rewritten and the marker persisted.
        mod = load_addon_module({"hotkey": "Ctrl+Shift+R"})
        cfg = mod.mw.addonManager._cfg
        self.assertEqual(cfg["hotkey"], "Ctrl+Alt+Shift+R")
        self.assertTrue(cfg["_hotkey_default_migrated_v302"])
        self.assertEqual(mod._configured_hotkey(), "Ctrl+Alt+Shift+R")

    def test_deliberate_hotkey_not_remigrated(self):
        # With the marker present, a deliberately restored Ctrl+Shift+R
        # (issue #1) survives both migration and reads.
        mod = load_addon_module(
            {"hotkey": "Ctrl+Shift+R", "_hotkey_default_migrated_v302": True}
        )
        self.assertEqual(mod._configured_hotkey(), "Ctrl+Shift+R")
        # The reporter's permuted-spelling workaround is also preserved.
        mod = load_addon_module({"hotkey": "Ctrl+Shift+Alt+R"})
        self.assertEqual(mod._configured_hotkey(), "Ctrl+Shift+Alt+R")

    def test_custom_hotkey(self):
        mod = load_addon_module({"hotkey": "Ctrl+F10"})
        self.assertEqual(mod._configured_hotkey(), "Ctrl+F10")

    def test_configured_backup_hotkey(self):
        mod = load_addon_module()
        self.assertEqual(mod._configured_backup_hotkey(), "Ctrl+Shift+R")
        mod = load_addon_module({"backup_hotkey": "Ctrl+Alt+9"})
        self.assertEqual(mod._configured_backup_hotkey(), "Ctrl+Alt+9")
        mod = load_addon_module({"backup_hotkey": "  "})
        self.assertEqual(mod._configured_backup_hotkey(), "Ctrl+Shift+R")

    def test_backup_registration_uses_configured_value(self):
        mod = load_addon_module({"backup_hotkey": "Ctrl+Alt+9"})
        editor = self._fake_editor_with_web()
        mod.add_remove_clozes_button([], editor)
        shortcuts = sys.modules["aqt.qt"].QShortcut.instances
        self.assertEqual([s.key.sequence for s in shortcuts], ["Ctrl+Alt+9"])

    def _fake_editor_with_web(self):
        class FakeWeb:
            def __init__(self):
                self.evals = []

            def eval(self, js):
                self.evals.append(js)

        class FakeEditor:
            def __init__(self):
                self.widget = object()
                self.web = FakeWeb()
                self.saved_callbacks = []

            def addButton(self, *args, **kwargs):
                self.button_kwargs = kwargs
                return "button-html"

            def call_after_note_saved(self, callback, keepFocus=False):
                self.saved_callbacks.append(callback)

        return FakeEditor()

    def test_backup_editor_hotkey_registered(self):
        mod = load_addon_module()
        editor = self._fake_editor_with_web()
        buttons = []
        self.assertEqual(mod.add_remove_clozes_button(buttons, editor), ["button-html"])
        # RC stays clickable even with no field focused/cursor in editor.
        self.assertIs(editor.button_kwargs.get("disables"), False)

        shortcuts = sys.modules["aqt.qt"].QShortcut.instances
        self.assertEqual(len(shortcuts), 1)
        self.assertEqual(shortcuts[0].key.sequence, "Ctrl+Shift+R")
        self.assertIs(shortcuts[0].parent, editor.widget)

        shortcuts[0].activated_callback()
        self.assertEqual(len(editor.saved_callbacks), 1)
        editor.saved_callbacks[0]()
        self.assertTrue(any("removeClozes()" in js for js in editor.web.evals))

    def test_backup_editor_hotkey_skipped_when_primary_is_backup(self):
        mod = load_addon_module(
            {"hotkey": "Ctrl+Shift+R", "_hotkey_default_migrated_v302": True}
        )
        editor = self._fake_editor_with_web()
        mod.add_remove_clozes_button([], editor)
        self.assertEqual(sys.modules["aqt.qt"].QShortcut.instances, [])

    def test_multi_cloze_removal_mode_config(self):
        mod = load_addon_module()
        self.assertEqual(mod._multi_cloze_removal_mode(), "whole")
        mod = load_addon_module({"multi_cloze_removal_mode": "individual"})
        self.assertEqual(mod._multi_cloze_removal_mode(), "individual")
        mod = load_addon_module({"multi_cloze_removal_mode": "INDIVIDUAL"})
        self.assertEqual(mod._multi_cloze_removal_mode(), "individual")
        mod = load_addon_module({"multi_cloze_removal_mode": "unknown"})
        self.assertEqual(mod._multi_cloze_removal_mode(), "whole")

    def test_inject_editor_script_includes_multi_cloze_mode(self):
        mod = load_addon_module({"multi_cloze_removal_mode": "individual"})
        editor = sys.modules["aqt.editor"].Editor()
        web_content = types.SimpleNamespace(js="", head="")
        mod.inject_editor_script(web_content, editor)
        self.assertIn('"multiClozeRemovalMode": "individual"', web_content.js)

if __name__ == "__main__":
    unittest.main()
