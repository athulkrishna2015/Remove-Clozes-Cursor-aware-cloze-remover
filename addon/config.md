### `hotkey`

(string): Hotkey used to trigger cloze removal on selected text. Needs to be a valid key sequence. Default: `Ctrl+Alt+Shift+R`. The v3.0.1 default `Ctrl+Shift+R` conflicts with Anki's card-browser sidebar toggle, so installs still storing exactly that value are migrated back to `Ctrl+Alt+Shift+R` once (persisted marker); any other stored value — including a deliberately restored `Ctrl+Shift+R` — is kept thereafter. See `backup_hotkey` for the secondary shortcut.

### `backup_hotkey`

(string): Secondary hotkey that also triggers cloze removal in the editor (Add/Edit and EFDRC review editing; intentionally not registered in the card browser). Default: `Ctrl+Shift+R`. Both `hotkey` and `backup_hotkey` can be changed in the add-on Config GUI; if they are set to the same combination, only the primary registration is made.

### `strip_pasted_clozes_in_non_cloze_fields`

(boolean): Automatically remove cloze markup from pasted content when the target field does not use the `cloze:` filter. Default: `true`

### `process_clozes_inside_mathjax`

(boolean): When enabled, the add-on attempts to process and remove clozes found inside MathJax formulas. Disabling this can prevent certain rendering artifacts (like duplication on Undo) in some Anki versions. Default: `true`

### `backend_mode`

(string): Controls which backend handles cloze removal.

- `auto` (default): Uses Python only when the current selection touches MathJax, otherwise uses JavaScript.
- `javascript`: Always use JavaScript (best native undo and cursor preservation).
- `python`: Always use Python (avoids MathJax duplication but loses native undo for selections).

Legacy keys `safe_backend_mode` and `safe_backend_auto_mode` are still respected if `backend_mode` is not set.

### `multi_cloze_removal_mode`

(string): Controls how cursor-based and selection-based removal in the editor handle Anki's multi-cloze syntax (e.g. `{{c1,2,3,4::feminine}}`). Card Browser bulk removal and automatic per-card removal always remove only the targeted cloze numbers, preserving any remaining numbers and hints.

- `whole` (default): Treats a multi-cloze deletion as a single unit and removes the entire cloze markup.
- `individual`: Removes only the targeted cloze number(s) when the cursor is on/adjacent to a number or the selection stays within the opener (`{{c`, numbers, commas, `::`); otherwise removes the entire cloze markup.

### `browser_context_menu`

(boolean): Show "Remove Clozes by Number..." in the card browser's right-click context menus — for selected cards, and for selected tags/decks in the browser sidebar. The entry scans the notes in scope and lets you tick single or multiple cloze numbers (e.g. only `c2`) to remove from all of them. Default: `true`

---
