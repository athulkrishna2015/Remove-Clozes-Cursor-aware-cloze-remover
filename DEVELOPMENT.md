# Remove Clozes (Cursor-aware cloze remover) - Developer Documentation

This repository contains the source code for the **Remove Clozes (Cursor-aware cloze remover)** Anki add-on.

## Quick Links

- **Main Repository**: [https://github.com/athulkrishna2015/Remove-Clozes-Cursor-aware-cloze-remover/](https://github.com/athulkrishna2015/Remove-Clozes-Cursor-aware-cloze-remover/)
- **Install via AnkiWeb**: [Add-on ID 836994508](https://ankiweb.net/shared/info/836994508)
- **Report an Issue**: [Issues Page](https://github.com/athulkrishna2015/Remove-Clozes-Cursor-aware-cloze-remover/issues)
- **Latest Releases**: [Releases Page](https://github.com/athulkrishna2015/Remove-Clozes-Cursor-aware-cloze-remover/releases)

---

## Project Structure

- `addon/`: The core add-on code that gets bundled into the `.ankiaddon` file.
  - `Support/`: QR codes and assets for the Support tab.
  - `web/`: JavaScript files (`editor.js`) injected into Anki editor.
  - `__init__.py`: Add-on entry point, hooks into Anki.
  - `backend.py`: Safe backend mode flow (selection-only Python rewrite).
  - `cloze_text.py`: Pure-Python cloze parsing/removal by cloze number (no Anki imports; used for bulk browser operations).
  - `browser_actions.py`: Card-browser context-menu hooks (selected cards, selected sidebar tags/decks), note resolution, scanning and applying bulk removal.
  - `browser_cloze_dialog.py`: "Remove Clozes by Number" selection dialog (checkboxes per cloze number found in scope).
  - `config.py`: Configuration UI logic (General and Support tabs).
  - `config.md`: Config key reference for AnkiWeb.
  - `manifest.json`: Anki add-on metadata.
  - `VERSION`: Plain text file containing the current version.
- `tests/`: Unit tests for Python hooks and configuration.
- `make_ankiaddon.py`: Build script that auto-bumps the version and creates the `.ankiaddon` package.
- `new_version.py`: Utility script to sync version numbers.
- `bump.py`: Standalone script to increment the version.

---

## Development Workflow

### 1. Local Testing (Symlinking)
The fastest way to test changes is to symlink the `addon/` folder into your Anki add-ons directory:

**Linux:**
```shell
ln -s "$(pwd)/addon" ~/.local/share/Anki2/addons21/remove_clozes_dev
```

**Windows (Admin PowerShell):**
```powershell
New-Item -ItemType SymbolicLink -Path "$env:APPDATA\Anki2\addons21\remove_clozes_dev" -Target "$pwd\addon"
```

### 2. Running Tests
The project includes unit tests to verify the Python-side logic and configuration:
```shell
python -m unittest discover tests
```

For JavaScript logic, open the browser-based test runner:
```shell
xdg-open tests/test_runner.html
```
If you are on Windows, open `tests\\test_runner.html` in a browser.

### 3. Manual Verification Checklist
Use this when validating fixes that touch selection handling or MathJax:
- In the editor, test cursor-only removal inside a cloze (no selection).
- **No-selection behavior (issue #2)**: with a collapsed cursor anywhere in a field containing several clozes (inside or outside a cloze), triggering removal deletes *all* clozes in that field, keeping their text. With a text selection, only clozes inside the selection are removed.
- **No field focused**: click away from all fields (or press the hotkey with no field focused) and trigger removal via RC button or shortcut — clozes should be removed from *all* fields of the note. The RC button must never appear disabled.
- **Hotkey default/migration (issue #1)**: fresh install defaults to `Ctrl+Alt+Shift+R`. An install still storing exactly `Ctrl+Shift+R` (the v3.0.1 default) is migrated once at startup (marker `_hotkey_default_migrated_v302`); after that, deliberately setting either combination (any word order) in Config is preserved across restarts and config saves. `Ctrl+Shift+R` additionally works as a configurable backup in the editor (Add/Edit + EFDRC review editing; Config → *Backup hotkey*, `backup_hotkey` key, also injected into the editor JS as `backupHotkey`) — verify it does **not** hijack the sidebar toggle in the card browser (editor-only registration).
- In the editor, test selection removal spanning multiple clozes.
- Toggle **MathJax Preview** on and repeat both tests.
- Toggle **Safe Backend Mode** on and confirm:
- Selection removal works and does not duplicate MathJax.
- Cursor-only removal still uses JS and preserves behavior.
- If testing in review with EFDRC, ensure the hotkey still works there.
- **MathJax `<`/`>` escaping**: In a field containing MathJax with `<` or `>` (e.g., `\langle`, `x < y`), remove a cloze (even outside the MathJax). Verify that `<` and `>` inside MathJax are **not** replaced with `&lt;` / `&gt;`.
- **Browser bulk removal**: In the card browser, select cards containing `{{c1::…}} {{c2::…}}`, right-click → **Remove Clozes by Number…**, remove only `c2`, and confirm: text kept, `c1` markup untouched, one undo step. Repeat from the sidebar by right-clicking a tag and a deck (check that sub-tags/sub-decks are included, matching a sidebar click). Verify removed-cloze cards show up as empty cards (Cards → Empty Cards), as with manual edits.
- **Browser hotkeys**: In Cards mode, press the primary/backup hotkey with one or more cloze cards selected (only each selected card corresponding cloze goes; other clozes in those notes stay intact, an unselected note is untouched). In Notes mode the same key opens the by-number dialog.
- **Automatic per-card removal**: In Cards mode, select the `c1` card of one note and the `c2` card of another (each note also containing the other cloze), then choose **Remove Corresponding Clozes from Selected Cards** from Cards/Notes menu or right-click: only `c1` is removed from the first note and only `c2` from the second, no dialog shown. Selecting both cards of one note removes both its numbers.

### 4. Building and Releasing
To build locally:
```shell
python make_ankiaddon.py
```
*Note: Local builds will also increment the version number using `bump.py`.*

To manually bump the version:
```shell
python bump.py
```

### 4. Creating a Release on GitHub
1. **Commit and Tag**:
    ```bash
    git add .
    git commit -m "Bump version to v1.x.x"
    git tag v1.x.x
    git push origin master --tags
    ```
2. **Build and Upload to Releases**:
    Use the GitHub CLI (`gh`) or upload manually the `.ankiaddon` file generated by `make_ankiaddon.py`.

---

## Known Bugs

### MathJax `<` / `>` Escaped on Cloze Removal
When removing clozes from a field that contains MathJax, `<` and `>` characters inside MathJax formulas are replaced with `&lt;` and `&gt;` — even if the MathJax is outside the selected text.

**Root cause**: `serializeFieldHTML()` in `editor.js` converts `<anki-mathjax>` elements back to text nodes (e.g., `\( formula \)`) and then reads `.innerHTML`. The browser's `.innerHTML` HTML-escapes any `<` / `>` in those text nodes. The same issue affects `removeClozesInSelection()` where `tmpDiv.innerHTML` is used as `replacementHTML`.

**Affected paths**:
- `serializeFieldHTML()` — backend serialization (`editor.js` line ~272)
- `removeClozesInSelection()` — JS selection replacement (`editor.js` line ~1100)

---

## Code Standards
We follow clean coding practices. Please ensure any modifications maintain compatibility with Anki's editor and shadow DOM structure.

---

*This project is an evolution of the cursor-aware cloze removal logic, optimized for modern Anki versions.*
