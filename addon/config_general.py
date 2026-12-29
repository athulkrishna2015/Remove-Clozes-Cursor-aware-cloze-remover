from aqt.qt import *

def create_general_tab(dialog) -> QWidget:
    tab = QWidget()
    layout = QVBoxLayout()
    backend_mode = dialog._normalized_backend_mode()
    multi_cloze_mode = dialog._normalized_multi_cloze_mode()

    # Hotkey
    hotkey_layout = QHBoxLayout()
    hotkey_layout.addWidget(QLabel("Hotkey:"))
    # Show the stored hotkey exactly as-is: the one-time default
    # migration runs at add-on startup (see _migrate_hotkey_once), and a
    # deliberately restored hotkey must never be rewritten here.
    dialog.hotkey_input = QLineEdit(dialog.config.get("hotkey", "Ctrl+Alt+Shift+R"))
    hotkey_layout.addWidget(dialog.hotkey_input)
    layout.addLayout(hotkey_layout)

    # Backup hotkey (editor only; intentionally not used in the browser)
    backup_layout = QHBoxLayout()
    backup_layout.addWidget(QLabel("Backup hotkey:"))
    dialog.backup_hotkey_input = QLineEdit(dialog.config.get("backup_hotkey", "Ctrl+Shift+R"))
    dialog.backup_hotkey_input.setToolTip(
        "Secondary cloze-removal shortcut in the editor. Leave the primary "
        "hotkey unchanged and set this to a different combination to use both."
    )
    backup_layout.addWidget(dialog.backup_hotkey_input)
    layout.addLayout(backup_layout)

    # Strip pasted clozes
    dialog.strip_cb = QCheckBox("Strip pasted clozes in non-cloze fields")
    dialog.strip_cb.setChecked(dialog.config.get("strip_pasted_clozes_in_non_cloze_fields", True))
    layout.addWidget(dialog.strip_cb)

    # Process MathJax clozes
    dialog.mathjax_cb = QCheckBox("Process clozes inside MathJax elements")
    dialog.mathjax_cb.setChecked(dialog.config.get("process_clozes_inside_mathjax", True))
    layout.addWidget(dialog.mathjax_cb)

    # Browser context menus
    dialog.browser_menu_cb = QCheckBox(
        "Show cloze-removal actions in card browser menus "
        "(by number, and automatic per selected card)"
    )
    dialog.browser_menu_cb.setChecked(dialog.config.get("browser_context_menu", True))
    layout.addWidget(dialog.browser_menu_cb)

    # Backend mode
    backend_layout = QHBoxLayout()
    backend_layout.addWidget(QLabel("Backend mode:"))
    dialog.backend_mode_combo = QComboBox()
    dialog.backend_mode_combo.addItem("Auto (MathJax selections only)", "auto")
    dialog.backend_mode_combo.addItem("JavaScript (native undo)", "javascript")
    dialog.backend_mode_combo.addItem("Python (safe backend)", "python")
    dialog.backend_mode_combo.setCurrentIndex(
        max(0, dialog.backend_mode_combo.findData(backend_mode))
    )
    backend_layout.addWidget(dialog.backend_mode_combo)
    layout.addLayout(backend_layout)

    # Multi-cloze removal mode (editor cursor/selection behavior)
    multi_cloze_layout = QHBoxLayout()
    multi_cloze_layout.addWidget(QLabel("Multi-cloze removal:"))
    dialog.multi_cloze_mode_combo = QComboBox()
    dialog.multi_cloze_mode_combo.addItem(
        "Remove entire multi-cloze (single unit)", "whole"
    )
    dialog.multi_cloze_mode_combo.addItem(
        "Remove individual numbers at cursor/selection", "individual"
    )
    dialog.multi_cloze_mode_combo.setToolTip(
        "Controls editor cursor/selection removal on multi-clozes like {{c1,2,3::text}}.\n"
        "• Single unit: always removes the entire cloze markup.\n"
        "• Individual numbers: cursor on/adjacent to a number, or selecting numbers/commas "
        "in the opener, removes only those numbers; otherwise removes the entire cloze.\n"
        "Card Browser bulk/automatic removal always removes only the targeted cloze numbers."
    )
    dialog.multi_cloze_mode_combo.setCurrentIndex(
        max(0, dialog.multi_cloze_mode_combo.findData(multi_cloze_mode))
    )
    multi_cloze_layout.addWidget(dialog.multi_cloze_mode_combo)
    layout.addLayout(multi_cloze_layout)

    layout.addStretch()
    tab.setLayout(layout)
    return tab
