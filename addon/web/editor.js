/* 
Remove Clozes Add-on for Anki


Copyright (C) 2016-2022  Aristotelis P. <https//glutanimate.com/>


This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as
published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version, with the additions
listed at the end of the accompanied license file.


This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU Affero General Public License for more details.


You should have received a copy of the GNU Affero General Public License
along with this program.  If not, see <https://www.gnu.org/licenses/>.


NOTE: This program is subject to certain additional terms pursuant to
Section 7 of the GNU Affero General Public License.  You should have
received a copy of these additional terms immediately following the
terms and conditions of the GNU Affero General Public License which
accompanied this program.


If not, please request a copy through one of the means of contact
listed here: <https://glutanimate.com/contact/>.


Any modifications to this file must keep this entire header intact.
*/

/* Modified by https://github.com/athulkrishna2015/ on 2025‑11‑02: 
   Implemented cursor‑aware, nested‑safe cloze removal with native undo. */

/*
Cursor-aware, nested-safe cloze remover with native undo
- Removes only the innermost cloze that encloses the cursor (or selection start)
- Correctly skips nested {{c…::…}} while finding the matching }}
- Drops optional ::hint/comments
- Uses a single insertHTML command to create one undo step
- Fix: if caret is on the opener {{cN::, delete that cloze, not the parent
*/

(function () {
  // ==========================================
  // 1. CONFIGURATION & STATE
  // ==========================================
  function readRemoveClozesConfig() {
    if (window.RemoveClozesConfig && typeof window.RemoveClozesConfig === "object") {
      return window.RemoveClozesConfig;
    }

    const configTag = document.getElementById("remove-clozes-config");
    if (configTag && configTag.textContent) {
      try {
        const parsed = JSON.parse(configTag.textContent);
        if (parsed && typeof parsed === "object") {
          window.RemoveClozesConfig = parsed;
          return parsed;
        }
      } catch (e) {}
    }

    return {};
  }

  function getRemoveClozesConfig() {
    return readRemoveClozesConfig();
  }

  function getStripPastedClozesInNonClozeFields() {
    const config = getRemoveClozesConfig();
    return config.stripPastedClozesInNonClozeFields !== false;
  }

  function getProcessClozesInsideMathjax() {
    const config = getRemoveClozesConfig();
    return config.processClozesInsideMathjax !== false;
  }

  function getMultiClozeRemovalMode() {
    const config = getRemoveClozesConfig();
    const mode = typeof config.multiClozeRemovalMode === "string"
      ? config.multiClozeRemovalMode.toLowerCase()
      : "";
    return mode === "individual" ? "individual" : "whole";
  }

  function getConfiguredHotkey() {
    const config = getRemoveClozesConfig();
    return typeof config.hotkey === "string" && config.hotkey.trim()
      ? config.hotkey
      : "Ctrl+Alt+Shift+R";
  }

  function getConfiguredBackupHotkey() {
    const config = getRemoveClozesConfig();
    return typeof config.backupHotkey === "string" && config.backupHotkey.trim()
      ? config.backupHotkey
      : "Ctrl+Shift+R";
  }

  let cachedReviewClozeFieldNames = null;
  let cachedReviewClozeFieldNamesKey = null;

  function getReviewClozeFieldNames() {
    const config = getRemoveClozesConfig();
    const names = config.reviewClozeFieldNames;
    if (!Array.isArray(names)) {
      cachedReviewClozeFieldNames = null;
      cachedReviewClozeFieldNamesKey = null;
      return null;
    }

    const key = names.join("\u0000");
    if (key !== cachedReviewClozeFieldNamesKey) {
      cachedReviewClozeFieldNamesKey = key;
      cachedReviewClozeFieldNames = new Set(names);
    }
    return cachedReviewClozeFieldNames;
  }

  let editorClozeFields = null;

  // ==========================================
  // 2. SHORTCUTS & HOTKEYS
  // ==========================================
  function parseShortcut(shortcut) {
    if (!shortcut || typeof shortcut !== "string") return null;
    const keys = shortcut.toLowerCase().split(/[+]/).map((k) => k.trim()).filter(Boolean);
    if (!keys.length) return null;
    const main = keys[keys.length - 1];
    const mod = {
      ctrl: keys.includes("ctrl") || keys.includes("cmd") || keys.includes("meta"),
      shift: keys.includes("shift"),
      alt: keys.includes("alt"),
      key: main,
    };
    return mod;
  }

  function shortcutMatches(event, parsed) {
    if (!parsed) return false;
    if ((event.ctrlKey || event.metaKey) !== parsed.ctrl) return false;
    if (!!event.shiftKey !== parsed.shift) return false;
    if (!!event.altKey !== parsed.alt) return false;

    const code = (event.code || "").toLowerCase();
    const key = (event.key || "").toLowerCase();
    const main = parsed.key;

    if (main.length === 1) {
      if (/[a-z]/.test(main)) return code === `key${main}` || key === main;
      if (/\d/.test(main)) return code === `digit${main}` || key === main;
      return key === main;
    }

    return key === main || code === main;
  }

  function isEFDRCEditingContext() {
    if (!window.EFDRC) return false;
    const active = document.activeElement;
    if (!active) return false;
    return !!active.closest("[data-EFDRCfield]");
  }

  function installReviewShortcutIfNeeded() {
    const parsed = parseShortcut(getConfiguredHotkey());
    // Backup shortcut (configurable via backupHotkey in __init__.py);
    // only bound in editor/review contexts, never the card browser.
    const backupParsed = parseShortcut(getConfiguredBackupHotkey());
    if (!parsed && !backupParsed) return;
    if (window.__removeClozesReviewShortcutBound) return;

    window.addEventListener("keydown", function (event) {
      if (event.repeat) return;
      if (!isEFDRCEditingContext()) return;
      if (!shortcutMatches(event, parsed) && !shortcutMatches(event, backupParsed)) return;
      removeClozesInSelection();
      event.preventDefault();
      event.stopPropagation();
    }, true);

    window.__removeClozesReviewShortcutBound = true;
  }

  // Backup shortcut inside the editor webview itself. The Qt-side
  // QShortcut for the backup (see __init__.py) may not be delivered
  // when the editor webview has focus, so also catch it here at
  // capture phase while a field is focused. Whichever path
  // Qt/Chromium delivers first consumes the event, so removal still
  // happens exactly once.
  function installEditorBackupShortcutIfNeeded() {
    const backupParsed = parseShortcut(getConfiguredBackupHotkey());
    if (!backupParsed) return;
    if (window.__removeClozesEditorBackupBound) return;

    window.addEventListener("keydown", function (event) {
      if (event.repeat) return;
      if (!shortcutMatches(event, backupParsed)) return;
      if (!getFocusedEditable(getActiveRoot())) return;
      removeClozesInSelection();
      event.preventDefault();
      event.stopPropagation();
    }, true);

    window.__removeClozesEditorBackupBound = true;
  }

  // ==========================================
  // 3. UTILITIES & HELPERS
  // ==========================================
  function interceptWindowFunction(name, beforeCall) {
    const wrap = function (fn) {
      if (typeof fn !== "function" || fn.__removeClozesWrapped) {
        return fn;
      }

      const wrapped = function (...args) {
        beforeCall(...args);
        return fn.apply(this, args);
      };
      wrapped.__removeClozesWrapped = true;
      return wrapped;
    };

    let current = wrap(window[name]);
    try {
      Object.defineProperty(window, name, {
        configurable: true,
        get() {
          return current;
        },
        set(value) {
          current = wrap(value);
        },
      });
    } catch (e) {
      if (typeof current === "function") {
        window[name] = current;
      }
    }
  }

  function decodeBase64Unicode(value) {
    if (!value) return "";
    try {
      return decodeURIComponent(
        window.atob(value)
          .split("")
          .map(function (char) {
            return `%${(`00${char.charCodeAt(0).toString(16)}`).slice(-2)}`;
          })
          .join("")
      );
    } catch (e) {
      return "";
    }
  }

  // ==========================================
  // 4. DOM & SELECTION HELPERS
  // ==========================================
  function getRootSelection(root) {
    return root && root.getSelection ? root.getSelection() : document.getSelection();
  }

  function canUseCommand(name) {
    return typeof document.queryCommandSupported === "function"
      ? document.queryCommandSupported(name)
      : true;
  }

  function collapseSelectionToEnd(selection) {
    if (selection && selection.collapseToEnd) {
      try {
        selection.collapseToEnd();
      } catch (e) {}
    }
  }

  function notifyInput(editable) {
    try {
      editable.dispatchEvent(new InputEvent("input", { bubbles: true }));
    } catch (e) {
      const evt = document.createEvent("Event");
      evt.initEvent("input", true, false);
      editable.dispatchEvent(evt);
    }
  }

  function stripRenderedMathjax(container) {
    if (!container || !container.querySelectorAll) return;
    const mathjaxNodes = container.querySelectorAll("anki-mathjax");
    if (!mathjaxNodes.length) return;

    mathjaxNodes.forEach((node) => {
      if (node.hasAttribute("data-formula") || node.hasAttribute("data-mathjax")) {
        // Prevent serialized HTML from capturing rendered MathJax nodes.
        node.innerHTML = "";
      }
    });
  }

  function getMathjaxFormulaText(node) {
    if (!node) return "";
    return node.getAttribute("data-formula") ||
      node.getAttribute("data-mathjax") ||
      node.textContent ||
      "";
  }

  function serializeHTMLWithMathjax(container, serializeMathjax) {
    if (!container) return "";

    const clone = container.cloneNode(true);
    const mathjaxNodes = clone.querySelectorAll
      ? clone.querySelectorAll("anki-mathjax")
      : [];
    const replacements = [];

    mathjaxNodes.forEach((node, index) => {
      const marker = "__REMOVE_CLOZES_MATHJAX_" + index + "__";
      replacements.push({
        marker: "<!--" + marker + "-->",
        value: serializeMathjax(node),
      });
      node.replaceWith(document.createComment(marker));
    });

    let html = clone.innerHTML;
    replacements.forEach((replacement) => {
      html = html.split(replacement.marker).join(replacement.value);
    });
    return html;
  }

  function serializeMathjaxSource(node) {
    const formula = getMathjaxFormulaText(node);
    return node.classList.contains("mjx-block")
      ? "\\[" + formula + "\\]"
      : "\\(" + formula + "\\)";
  }

  function serializeMathjaxElementHTML(node) {
    const clone = node.cloneNode(false);
    if (
      node.childNodes &&
      node.childNodes.length === 1 &&
      node.firstChild &&
      node.firstChild.nodeType === Node.TEXT_NODE
    ) {
      clone.textContent = node.textContent || "";
    }
    return clone.outerHTML;
  }

  function serializeReplacementHTML(container) {
    return serializeHTMLWithMathjax(container, serializeMathjaxElementHTML);
  }

  function serializeFieldHTML(container) {
    return serializeHTMLWithMathjax(container, serializeMathjaxSource);
  }

  function getActiveFieldIndex(editable) {
    const container = getClosestMatchingNode(editable, ".field-container");
    if (!container) return null;
    const rawIndex = container.getAttribute("data-index") || "";
    const fieldIndex = Number.parseInt(rawIndex, 10);
    return Number.isNaN(fieldIndex) ? null : fieldIndex;
  }

  function getSourceIndexForBoundary(container, node, offset) {
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();
    let current = node;
    while (current && current !== container) {
      const root = current.getRootNode ? current.getRootNode() : null;
      if (root && root.nodeType === Node.DOCUMENT_FRAGMENT_NODE && root.host) {
        const host = root.host;
        if (host.tagName && host.tagName.toUpperCase() === "ANKI-MATHJAX") {
          const lightRange = document.createRange();
          lightRange.setStartBefore(container.firstChild || container);
          lightRange.setEndBefore(host);
          const frag = lightRange.cloneContents();
          const offsetBefore = getEditableSourceText(frag).length;
          return processClozesInsideMathjax ? offsetBefore + 2 : offsetBefore;
        }
        current = host;
      } else {
        break;
      }
    }

    const range = document.createRange();
    try {
      range.setStartBefore(container.firstChild || container);
      range.setEnd(node, offset);
    } catch (e) {
      return -1;
    }
    const frag = range.cloneContents();
    return getEditableSourceText(frag).length;
  }

  function getClosestMatchingNode(node, selector) {
    let current = node && node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
    while (current) {
      if (current.matches && current.matches(selector)) {
        return current;
      }
      if (current.closest) {
        const match = current.closest(selector);
        if (match) return match;
      }
      const root = current.getRootNode ? current.getRootNode() : null;
      current = root && root.host ? root.host : null;
    }
    return null;
  }

  function getEditableFromEvent(event) {
    if (event && typeof event.composedPath === "function") {
      const path = event.composedPath();
      for (const node of path) {
        if (node && node.nodeType === Node.ELEMENT_NODE && node.isContentEditable) {
          return node;
        }
      }
    }

    const root = getActiveRoot();
    return getEditableDiv(root);
  }

  // ==========================================
  // 5. FIELD & CONTEXT CHECKING
  // ==========================================
  function editorFieldUsesClozeFilter(editable) {
    if (!Array.isArray(editorClozeFields)) return null;

    const container = getClosestMatchingNode(editable, ".field-container");
    if (!container) return null;

    const rawIndex = container.getAttribute("data-index") || "";
    const fieldIndex = Number.parseInt(rawIndex, 10);
    if (Number.isNaN(fieldIndex)) return null;
    return !!editorClozeFields[fieldIndex];
  }

  function reviewFieldUsesClozeFilter(editable) {
    const reviewClozeFieldNames = getReviewClozeFieldNames();
    if (!reviewClozeFieldNames) return null;

    const field = getClosestMatchingNode(editable, "[data-EFDRCfield]");
    if (!field) return null;

    const encodedFieldName = field.getAttribute("data-EFDRCfield");
    return reviewClozeFieldNames.has(decodeBase64Unicode(encodedFieldName));
  }

  function shouldStripPastedClozes(editable) {
    if (!getStripPastedClozesInNonClozeFields() || !editable) return false;

    const reviewFieldIsCloze = reviewFieldUsesClozeFilter(editable);
    if (reviewFieldIsCloze !== null) {
      return !reviewFieldIsCloze;
    }

    const editorFieldIsCloze = editorFieldUsesClozeFilter(editable);
    if (editorFieldIsCloze !== null) {
      return !editorFieldIsCloze;
    }

    return false;
  }

  function getActiveRoot() {
    const el = document.activeElement;
    if (!el) return document;
    return el.shadowRoot || document;
  }

  function getEditableDiv(root) {
    if (!root) return null;
    const active = root.activeElement || document.activeElement;
    if (active && (active.isContentEditable || active.tagName === "TEXTAREA")) {
      return active;
    }
    return root.querySelector('[contenteditable="true"]') || root.querySelector('textarea');
  }

  // ==========================================
  // 6. SOURCE TEXT & MAPPING (MATHJAX)
  // ==========================================
  function getEditableSourceText(container) {
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();
    let text = "";
    const walker = document.createTreeWalker(
      container,
      NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT,
      {
        acceptNode(node) {
          if (node.nodeType === Node.ELEMENT_NODE) {
            const tag = node.tagName.toUpperCase();
            if (tag === "ANKI-MATHJAX" || tag === "BR") return NodeFilter.FILTER_ACCEPT;
            return NodeFilter.FILTER_SKIP;
          }
          return NodeFilter.FILTER_ACCEPT;
        },
      }
    );

    let node;
    while ((node = walker.nextNode())) {
      if (node.nodeType === Node.TEXT_NODE) {
        text += node.textContent;
      } else if (node.tagName.toUpperCase() === "ANKI-MATHJAX") {
        if (processClozesInsideMathjax) {
          const formula = node.getAttribute("data-formula") || node.getAttribute("data-mathjax") || "";
          if (node.classList.contains("mjx-block")) {
            text += "\\[" + formula + "\\]";
          } else {
            text += "\\(" + formula + "\\)";
          }
        } else {
          // Treat as a single atomic character placeholder to keep indices stable
          text += "\uFFFC"; 
        }
      } else if (node.tagName.toUpperCase() === "BR") {
        text += "\n";
      }
    }
    return text;
  }

  function mapSourceIndexToNodeOffset(container, idx, favorEnd = false) {
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();
    const walker = document.createTreeWalker(
      container,
      NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT,
      {
        acceptNode(node) {
          if (node.nodeType === Node.ELEMENT_NODE) {
            const tag = node.tagName.toUpperCase();
            if (tag === "ANKI-MATHJAX" || tag === "BR") return NodeFilter.FILTER_ACCEPT;
            return NodeFilter.FILTER_SKIP;
          }
          return NodeFilter.FILTER_ACCEPT;
        },
      }
    );

    let node;
    let remaining = idx;
    const nodes = [];
    while ((node = walker.nextNode())) {
      nodes.push(node);
    }

    for (const node of nodes) {
      let len = 0;
      const tag = node.nodeType === Node.ELEMENT_NODE ? node.tagName.toUpperCase() : "";
      if (node.nodeType === Node.TEXT_NODE) {
        len = node.textContent.length;
      } else if (tag === "ANKI-MATHJAX") {
        if (processClozesInsideMathjax) {
          const formula = node.getAttribute("data-formula") || node.getAttribute("data-mathjax") || "";
          const delimLen = 4; // \( and \) or \[ and \]
          len = formula.length + delimLen;
        } else {
          len = 1; // Length of the \uFFFC placeholder
        }
      } else if (tag === "BR") {
        len = 1;
      }

      if (favorEnd ? (remaining <= len && (len > 0 || remaining === 0)) : remaining < len) {
        if (node.nodeType === Node.TEXT_NODE) {
          return { node, offset: remaining };
        }
        if (tag === "ANKI-MATHJAX") {
          return { node, offset: remaining };
        }
        // For other atomic elements (BR), return position before/after based on remaining
        const parent = node.parentNode;
        const index = Array.from(parent.childNodes).indexOf(node);
        return { node: parent, offset: remaining === 0 ? index : index + 1 };
      }
      remaining -= len;
    }
    return { node: container, offset: container.childNodes.length };
  }

  function getCursorIndexInSource(container, selection) {
    if (!selection || selection.rangeCount === 0) return -1;
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();

    let range = selection.getRangeAt(0);
    let node = range.startContainer;
    let offset = range.startOffset;

    // Handle Shadow DOM (Rendered MathJax)
    // Standard Ranges cannot cross shadow boundaries. If we are inside, we climb to host.
    let current = node;
    while (current && current !== container) {
      const root = current.getRootNode ? current.getRootNode() : null;
      if (root && root.nodeType === Node.DOCUMENT_FRAGMENT_NODE && root.host) {
        const host = root.host;
        if (host.tagName.toUpperCase() === "ANKI-MATHJAX") {
          // We are inside rendered math. Map cursor to just after delimiter or placeholder.
          const lightRange = document.createRange();
          lightRange.setStartBefore(container.firstChild || container);
          lightRange.setEndBefore(host);
          const frag = lightRange.cloneContents();
          const offsetBefore = getEditableSourceText(frag).length;
          return processClozesInsideMathjax ? offsetBefore + 2 : offsetBefore;
        }
        current = host;
      } else {
        break;
      }
    }

    const preCaretRange = range.cloneRange();
    try {
      preCaretRange.setStartBefore(container.firstChild || container);
      preCaretRange.setEnd(node, offset);
    } catch (e) {
      return -1;
    }

    const frag = preCaretRange.cloneContents();
    return getEditableSourceText(frag).length;
  }

  // ==========================================
  // 7. STRING PARSING & CLOZE MATH
  // ==========================================
  function findAllClozeRanges(text) {
    const ranges = [];
    let i = 0;
    while (i < text.length) {
      if (text.toLowerCase().startsWith("{{c", i)) {
        const mm = text.slice(i).match(/^\{\{(c)(\d+(?:,\d+)*)::/i);
        if (mm) {
          const start = i;
          const cPrefix = mm[1];
          const numbersStart = start + 3;
          const numbersEnd = numbersStart + mm[2].length;
          const rawList = mm[2].split(",");
          const clozeNumbers = [];
          let numOffset = numbersStart;
          for (const raw of rawList) {
            clozeNumbers.push({
              num: parseInt(raw, 10),
              raw,
              start: numOffset,
              end: numOffset + raw.length,
            });
            numOffset += raw.length + 1;
          }
          const clozeNums = clozeNumbers.map((entry) => entry.num);
          let j = i + mm[0].length;
          let depth = 0;
          let hintStart = null;
          while (j < text.length) {
            if (depth === 0 && text.startsWith("::", j) && hintStart === null) {
              hintStart = j;
              j += 2;
              continue;
            }
            if (depth === 0 && text.startsWith("}}", j)) {
              ranges.push({
                openStart: start,
                cPrefix,
                numbersStart,
                numbersEnd,
                textStart: start + mm[0].length,
                textEnd: hintStart !== null ? hintStart : j,
                closeEnd: j + 2,
                clozeNum: clozeNums[0],
                clozeNums,
                clozeNumbers,
              });
              // Do not jump i to j+1, because it will skip entirely any clozes
              // inside this cloze!
              // Instead, we can safely jump over the start tag `{{c...::`
              i += mm[0].length - 1;
              break;
            }
            const ch = text[j];
            if (ch === "{") depth++;
            else if (ch === "}" && depth > 0) depth--;
            j++;
          }
        }
      }
      i++;
    }
    return ranges;
  }

  function findInnermostClozeAt(text, pos) {
    const all = findAllClozeRanges(text);
    const candidates = all.filter(r => pos >= r.openStart && pos <= r.closeEnd);
    if (!candidates.length) return null;
    return candidates.reduce((a, b) => (b.closeEnd - b.openStart < a.closeEnd - a.openStart ? b : a));
  }

  function getClozeNumbersFromBounds(bounds) {
    if (!bounds) return [];
    if (Array.isArray(bounds.clozeNums) && bounds.clozeNums.length) {
      return bounds.clozeNums.slice();
    }
    return bounds.clozeNum ? [bounds.clozeNum] : [];
  }

  function resolveMultiClozeEdit(bounds, minPos, maxPos, mode) {
    if (!bounds) return { action: "noop", removedNums: [] };
    const allNums = getClozeNumbersFromBounds(bounds);
    const entries = Array.isArray(bounds.clozeNumbers) ? bounds.clozeNumbers : [];
    const effectiveMode = mode || getMultiClozeRemovalMode();

    if (effectiveMode !== "individual" || entries.length <= 1) {
      return { action: "unwrap", removedNums: allNums };
    }

    if (minPos === maxPos) {
      const hitIndex = entries.findIndex(
        (entry) => minPos >= entry.start && minPos <= entry.end
      );
      if (hitIndex === -1) {
        return { action: "unwrap", removedNums: allNums };
      }
      const remaining = entries.filter((_, idx) => idx !== hitIndex);
      if (!remaining.length) {
        return { action: "unwrap", removedNums: allNums };
      }
      return {
        action: "rewrite-numbers",
        newNumbersText: remaining.map((entry) => entry.raw).join(","),
        removedNums: [entries[hitIndex].num],
      };
    }

    if (minPos >= bounds.openStart && maxPos <= bounds.textStart) {
      const selectedIndices = [];
      entries.forEach((entry, idx) => {
        if (minPos < entry.end && maxPos > entry.start) {
          selectedIndices.push(idx);
        }
      });
      if (!selectedIndices.length) {
        return { action: "noop", removedNums: [] };
      }
      const selectedSet = new Set(selectedIndices);
      const remaining = entries.filter((_, idx) => !selectedSet.has(idx));
      const removedNums = selectedIndices.map((idx) => entries[idx].num);
      if (!remaining.length) {
        return { action: "unwrap", removedNums: allNums };
      }
      return {
        action: "rewrite-numbers",
        newNumbersText: remaining.map((entry) => entry.raw).join(","),
        removedNums,
      };
    }

    return { action: "unwrap", removedNums: allNums };
  }

  // ==========================================
  // 8. ACTION & REPLACEMENT LOGIC
  // ==========================================
  const deletedHintsHistory = {};

  function removeAiHint(container, clozeNum) {
    if (!container || !clozeNum) return;
    const aiHintsDiv = container.querySelector("div.ai-hints-json");
    if (!aiHintsDiv) return;

    try {
      const text = aiHintsDiv.textContent.trim();
      if (!text) return;
      const data = JSON.parse(text);
      const key = "c" + clozeNum;
      if (data.hasOwnProperty(key)) {
        // Back up before deleting
        deletedHintsHistory[key] = data[key];
        const addonId = aiHintsDiv.getAttribute("data-ai-hints-addon-id");
        if (addonId) {
          deletedHintsHistory._addonId = addonId;
        }

        delete data[key];
        if (Object.keys(data).length === 0) {
          aiHintsDiv.remove();
        } else {
          aiHintsDiv.textContent = JSON.stringify(data, null, 2);
        }
      }
    } catch (e) {
      console.error("Error updating AI hints:", e);
    }
  }

  function syncAiHintsFromHistory(container) {
    if (!container) return;
    const text = getEditableSourceText(container);
    const ranges = findAllClozeRanges(text);
    if (!ranges.length) return;

    let aiHintsDiv = container.querySelector("div.ai-hints-json");
    let data = {};
    let hasHintsDiv = !!aiHintsDiv;

    if (hasHintsDiv) {
      try {
        const jsonText = aiHintsDiv.textContent.trim();
        if (jsonText) {
          data = JSON.parse(jsonText);
        }
      } catch (e) {
        console.error("Error parsing AI hints in sync:", e);
      }
    }

    let updated = false;
    for (const range of ranges) {
      for (const clozeNum of getClozeNumbersFromBounds(range)) {
        if (!clozeNum) continue;
        const key = "c" + clozeNum;
        if (!data.hasOwnProperty(key) && deletedHintsHistory.hasOwnProperty(key)) {
          data[key] = deletedHintsHistory[key];
          updated = true;
        }
      }
    }

    if (updated) {
      if (!aiHintsDiv) {
        aiHintsDiv = document.createElement("div");
        aiHintsDiv.className = "ai-hints-json";
        aiHintsDiv.setAttribute("contenteditable", "false");
        aiHintsDiv.style.display = "none";
        aiHintsDiv.setAttribute("data-ai-hints-addon-id", deletedHintsHistory._addonId || "2119980872");
        container.appendChild(aiHintsDiv);
      }
      aiHintsDiv.textContent = JSON.stringify(data, null, 2);
    }
  }

  function removeUnusedAiHints(container, candidateNums) {
    if (!container || !Array.isArray(candidateNums) || !candidateNums.length) return;
    const remainingNums = new Set();
    const ranges = findAllClozeRanges(getEditableSourceText(container));
    for (const range of ranges) {
      for (const num of getClozeNumbersFromBounds(range)) {
        remainingNums.add(num);
      }
    }
    const seen = new Set();
    for (const num of candidateNums) {
      if (!num || seen.has(num) || remainingNums.has(num)) continue;
      seen.add(num);
      removeAiHint(container, num);
    }
  }

  function unwrapClozeInContainerByBounds(container, bounds) {
    const { openStart, textStart, textEnd, closeEnd } = bounds;
    const innerStartPos = mapSourceIndexToNodeOffset(container, textStart, false);
    const innerEndPos = mapSourceIndexToNodeOffset(container, textEnd, true);
    const outerStartPos = mapSourceIndexToNodeOffset(container, openStart, false);
    const outerEndPos = mapSourceIndexToNodeOffset(container, closeEnd, true);

    const innerRange = document.createRange();
    innerRange.setStart(innerStartPos.node, innerStartPos.offset);
    innerRange.setEnd(innerEndPos.node, innerEndPos.offset);
    const innerFrag = innerRange.cloneContents();

    const outerRange = document.createRange();
    outerRange.setStart(outerStartPos.node, outerStartPos.offset);
    outerRange.setEnd(outerEndPos.node, outerEndPos.offset);

    outerRange.deleteContents();
    outerRange.insertNode(innerFrag);
    if (container.normalize) {
      container.normalize();
    }
    return true;
  }

  function replaceClozeByBoundsInContainer(container, bounds) {
    const { openStart, textStart, textEnd, closeEnd } = bounds;
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();

    const startInfo = mapSourceIndexToNodeOffset(container, openStart);
    const mathjax = processClozesInsideMathjax ? getClosestMatchingNode(startInfo.node, "anki-mathjax") : null;
    if (mathjax) {
      const formula = mathjax.getAttribute("data-formula") || mathjax.getAttribute("data-mathjax") || "";
      const source = getEditableSourceText(container);
      const fullRepr = mathjax.classList.contains("mjx-block") 
                       ? "\\[" + formula + "\\]" 
                       : "\\(" + formula + "\\)";
      const mjIdx = source.indexOf(fullRepr, Math.max(0, openStart - fullRepr.length - 10));
      
      if (mjIdx !== -1) {
        const formulaContentStartInSource = mjIdx + 2;
        const relOpen = openStart - formulaContentStartInSource;
        const relText = textStart - formulaContentStartInSource;
        const relEnd = textEnd - formulaContentStartInSource;
        const relClose = closeEnd - formulaContentStartInSource;

        if (relOpen >= 0 && relClose <= formula.length) {
          const newFormula = formula.slice(0, relOpen) + 
                             formula.slice(relText, relEnd) + 
                             formula.slice(relClose);
          
          const newEl = mathjax.cloneNode(true);
          newEl.setAttribute("data-formula", newFormula);
          if (newEl.hasAttribute("data-mathjax")) newEl.setAttribute("data-mathjax", newFormula);
          // Clear internal HTML to prevent duplicate rendering artifacts in undo stack
          newEl.innerHTML = "";
          if (newEl.textContent === formula) newEl.textContent = newFormula;

          mathjax.replaceWith(newEl);
          stripRenderedMathjax(container);
          removeUnusedAiHints(container, getClozeNumbersFromBounds(bounds));
          return true;
        }
      }
    }

    if (!unwrapClozeInContainerByBounds(container, bounds)) {
      return false;
    }
    stripRenderedMathjax(container);
    removeUnusedAiHints(container, getClozeNumbersFromBounds(bounds));
    return true;
  }

  function replaceClozeNumbersInContainer(container, bounds, newNumbersText, removedNums) {
    const { openStart, numbersStart, numbersEnd } = bounds;
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();

    const startInfo = mapSourceIndexToNodeOffset(container, openStart);
    const mathjax = processClozesInsideMathjax ? getClosestMatchingNode(startInfo.node, "anki-mathjax") : null;
    if (mathjax) {
      const formula = mathjax.getAttribute("data-formula") || mathjax.getAttribute("data-mathjax") || "";
      const source = getEditableSourceText(container);
      const fullRepr = mathjax.classList.contains("mjx-block")
                       ? "\\[" + formula + "\\]"
                       : "\\(" + formula + "\\)";
      const mjIdx = source.indexOf(fullRepr, Math.max(0, openStart - fullRepr.length - 10));

      if (mjIdx !== -1) {
        const formulaContentStartInSource = mjIdx + 2;
        const relNumStart = numbersStart - formulaContentStartInSource;
        const relNumEnd = numbersEnd - formulaContentStartInSource;

        if (relNumStart >= 0 && relNumEnd <= formula.length) {
          const newFormula = formula.slice(0, relNumStart) +
                             newNumbersText +
                             formula.slice(relNumEnd);

          const newEl = mathjax.cloneNode(true);
          newEl.setAttribute("data-formula", newFormula);
          if (newEl.hasAttribute("data-mathjax")) newEl.setAttribute("data-mathjax", newFormula);
          newEl.innerHTML = "";
          if (newEl.textContent === formula) newEl.textContent = newFormula;

          mathjax.replaceWith(newEl);
          stripRenderedMathjax(container);
          removeUnusedAiHints(container, removedNums);
          return true;
        }
      }
    }

    const numStartPos = mapSourceIndexToNodeOffset(container, numbersStart, false);
    const numEndPos = mapSourceIndexToNodeOffset(container, numbersEnd, true);
    const numRange = document.createRange();
    numRange.setStart(numStartPos.node, numStartPos.offset);
    numRange.setEnd(numEndPos.node, numEndPos.offset);
    numRange.deleteContents();
    numRange.insertNode(document.createTextNode(newNumbersText));
    if (container.normalize) {
      container.normalize();
    }
    stripRenderedMathjax(container);
    removeUnusedAiHints(container, removedNums);
    return true;
  }

  function applySingleClozeEditInContainer(container, bounds, minPos, maxPos) {
    const edit = resolveMultiClozeEdit(bounds, minPos, maxPos);
    if (edit.action === "noop") return false;
    if (edit.action === "rewrite-numbers") {
      return replaceClozeNumbersInContainer(container, bounds, edit.newNumbersText, edit.removedNums);
    }
    return replaceClozeByBoundsInContainer(container, bounds);
  }

  function removeClozeRangesFromContainer(container, ranges) {
    if (!ranges.length) return false;
    const sorted = ranges.slice().sort((a, b) => b.openStart - a.openStart);
    let replaced = false;

    for (const next of sorted) {
      if (!replaceClozeByBoundsInContainer(container, next)) {
        continue;
      }
      replaced = true;
    }

    if (replaced) {
      stripRenderedMathjax(container);
    }

    return replaced;
  }

  function removeClozesInContainerBySelection(container, start, end) {
    if (start < 0 || end < 0) return false;
    const text = getEditableSourceText(container);
    const minPos = Math.min(start, end);
    const maxPos = Math.max(start, end);

    if (minPos === maxPos) {
      const bounds = findInnermostClozeAt(text, minPos);
      if (!bounds) return false;
      return applySingleClozeEditInContainer(container, bounds, minPos, maxPos);
    }

    const ranges = findAllClozeRanges(text).filter(
      (r) => r.openStart >= minPos && r.closeEnd <= maxPos
    );
    if (!ranges.length) {
      const fallback = findInnermostClozeAt(text, minPos);
      if (!fallback) return false;
      return applySingleClozeEditInContainer(container, fallback, minPos, maxPos);
    }

    return removeClozeRangesFromContainer(container, ranges);
  }

  function removeAllClozesFromContainer(container) {
    const removedClozeNums = [];
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();

    while (true) {
      const text = getEditableSourceText(container);
      const ranges = findAllClozeRanges(text);
      if (!ranges.length) break;

      // Process the right-most cloze to keep indices stable for the next iteration
      let next = ranges[0];
      for (let i = 1; i < ranges.length; i++) {
        if (ranges[i].openStart > next.openStart) {
          next = ranges[i];
        }
      }

      // Check if this cloze is inside a MathJax element
      const startInfo = mapSourceIndexToNodeOffset(container, next.openStart);
      const mathjax = processClozesInsideMathjax ? getClosestMatchingNode(startInfo.node, "anki-mathjax") : null;

      if (mathjax) {
        const formula = mathjax.getAttribute("data-formula") || mathjax.getAttribute("data-mathjax") || "";
        const source = getEditableSourceText(container);
        const fullRepr = mathjax.classList.contains("mjx-block") 
                         ? "\\[" + formula + "\\]" 
                         : "\\(" + formula + "\\)";
        const mjIdx = source.indexOf(fullRepr, Math.max(0, next.openStart - fullRepr.length - 10));
        
        if (mjIdx !== -1) {
          const formulaContentStartInSource = mjIdx + 2;
          const relOpen = next.openStart - formulaContentStartInSource;
          const relText = next.textStart - formulaContentStartInSource;
          const relEnd = next.textEnd - formulaContentStartInSource;
          const relClose = next.closeEnd - formulaContentStartInSource;

          if (relOpen >= 0 && relClose <= formula.length) {
            const newFormula = formula.slice(0, relOpen) + 
                               formula.slice(relText, relEnd) + 
                               formula.slice(relClose);
            
            const newEl = mathjax.cloneNode(true);
            newEl.setAttribute("data-formula", newFormula);
            if (newEl.hasAttribute("data-mathjax")) newEl.setAttribute("data-mathjax", newFormula);
            // Clear internal HTML to prevent rendering duplication in undo stack
            newEl.innerHTML = "";
            if (newEl.textContent === formula) newEl.textContent = newFormula;
            
            mathjax.replaceWith(newEl);
            for (const num of getClozeNumbersFromBounds(next)) {
              removedClozeNums.push(num);
            }
            continue;
          }
        }
      }

      // Fallback: standard plain-text unwrapping
      if (!unwrapClozeInContainerByBounds(container, next)) {
        break;
      }
      for (const num of getClozeNumbersFromBounds(next)) {
        removedClozeNums.push(num);
      }
    }

    if (removedClozeNums.length > 0) {
      stripRenderedMathjax(container);
      removeUnusedAiHints(container, removedClozeNums);
    }

    return removedClozeNums;
  }

  function stripClozesFromHTML(html) {
    if (!html || !html.toLowerCase().includes("{{c")) return null;

    const tmpDiv = document.createElement("div");
    tmpDiv.innerHTML = html;
    if (!findAllClozeRanges(getEditableSourceText(tmpDiv)).length) {
      return null;
    }

    return removeAllClozesFromContainer(tmpDiv).length > 0 ? serializeReplacementHTML(tmpDiv) : null;
  }

  function stripClozesFromText(text) {
    if (!text || !text.toLowerCase().includes("{{c")) return null;

    const tmpDiv = document.createElement("div");
    tmpDiv.textContent = text;
    if (!findAllClozeRanges(getEditableSourceText(tmpDiv)).length) {
      return null;
    }

    return removeAllClozesFromContainer(tmpDiv).length > 0 ? (tmpDiv.textContent || "") : null;
  }

  function insertPasteReplacement(root, range, replacement) {
    const selection = getRootSelection(root);
    if (!selection) return false;

    selection.removeAllRanges();
    selection.addRange(range);

    if (Object.prototype.hasOwnProperty.call(replacement, "html")) {
      if (canUseCommand("insertHTML")) {
        document.execCommand("insertHTML", false, replacement.html);
        collapseSelectionToEnd(selection);
        return true;
      }

      range.deleteContents();
      const frag = range.createContextualFragment(replacement.html);
      const lastNode = frag.lastChild;
      range.insertNode(frag);
      if (lastNode) {
        range.setStartAfter(lastNode);
        range.collapse(true);
        selection.removeAllRanges();
        selection.addRange(range);
      }
      return true;
    }

    if (canUseCommand("insertText")) {
      document.execCommand("insertText", false, replacement.text);
      collapseSelectionToEnd(selection);
      return true;
    }

    range.deleteContents();
    const textNode = document.createTextNode(replacement.text);
    range.insertNode(textNode);
    range.setStartAfter(textNode);
    range.collapse(true);
    selection.removeAllRanges();
    selection.addRange(range);
    return true;
  }

  function handlePasteStripClozes(event) {
    if (event.defaultPrevented) return;

    const editable = getEditableFromEvent(event);
    if (!shouldStripPastedClozes(editable)) return;

    const clipboard = event.clipboardData || window.clipboardData;
    if (!clipboard || typeof clipboard.getData !== "function") return;

    const html = clipboard.getData("text/html") || "";
    const text = clipboard.getData("text/plain") || "";

    let replacement = null;
    const strippedHTML = stripClozesFromHTML(html);
    if (strippedHTML !== null) {
      replacement = { html: strippedHTML };
    } else {
      const strippedText = stripClozesFromText(text);
      if (strippedText === null) return;
      replacement = { text: strippedText };
    }

    const root = editable && editable.getRootNode ? editable.getRootNode() : getActiveRoot();
    const selection = getRootSelection(root);
    if (!selection || selection.rangeCount === 0) return;

    event.preventDefault();
    event.stopPropagation();

    const range = selection.getRangeAt(0).cloneRange();
    if (!insertPasteReplacement(root, range, replacement)) return;
    notifyInput(editable);
  }

  function installPasteHandlerIfNeeded() {
    if (window.__removeClozesPasteHandlerBound) return;

    document.addEventListener("paste", handlePasteStripClozes, true);
    window.__removeClozesPasteHandlerBound = true;
  }

  // ==========================================
  // 8. ACTION & REPLACEMENT LOGIC
  // ==========================================
  function replaceClozeByBounds(root, editable, bounds) {
    const { openStart, textStart, textEnd, closeEnd } = bounds;
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();

    const startInfo = mapSourceIndexToNodeOffset(editable, openStart, false);
    
    const mathjax = processClozesInsideMathjax ? getClosestMatchingNode(startInfo.node, "anki-mathjax") : null;
    if (mathjax) {
      const formula = mathjax.getAttribute("data-formula") || mathjax.getAttribute("data-mathjax") || "";
      const source = getEditableSourceText(editable);
      const fullRepr = mathjax.classList.contains("mjx-block") 
                       ? "\\[" + formula + "\\]" 
                       : "\\(" + formula + "\\)";
      const mjIdx = source.indexOf(fullRepr, Math.max(0, openStart - fullRepr.length - 10));
      
      if (mjIdx !== -1) {
        const formulaContentStartInSource = mjIdx + 2;
        const relOpen = openStart - formulaContentStartInSource;
        const relText = textStart - formulaContentStartInSource;
        const relEnd = textEnd - formulaContentStartInSource;
        const relClose = closeEnd - formulaContentStartInSource;

        if (relOpen >= 0 && relClose <= formula.length) {
          const newFormula = formula.slice(0, relOpen) + 
                             formula.slice(relText, relEnd) + 
                             formula.slice(relClose);
          
          const newEl = mathjax.cloneNode(true);
          newEl.setAttribute("data-formula", newFormula);
          if (newEl.hasAttribute("data-mathjax")) newEl.setAttribute("data-mathjax", newFormula);
          // Clear internal HTML to prevent duplicate rendering artifacts in undo stack
          newEl.innerHTML = "";
          if (newEl.textContent === formula) newEl.textContent = newFormula;

          const range = document.createRange();
          range.setStartBefore(mathjax);
          range.setEndAfter(mathjax);
          
          const sel = getRootSelection(root);
          sel.removeAllRanges();
          sel.addRange(range);

          if (canUseCommand("insertHTML")) {
            document.execCommand("insertHTML", false, newEl.outerHTML);
          } else {
            mathjax.replaceWith(newEl);
          }
          return true;
        }
      }
    }

    const innerStartPos = mapSourceIndexToNodeOffset(editable, textStart, false);
    const innerEndPos = mapSourceIndexToNodeOffset(editable, textEnd, true);
    const outerStartPos = mapSourceIndexToNodeOffset(editable, openStart, false);
    const outerEndPos = mapSourceIndexToNodeOffset(editable, closeEnd, true);

    const innerRange = document.createRange();
    innerRange.setStart(innerStartPos.node, innerStartPos.offset);
    innerRange.setEnd(innerEndPos.node, innerEndPos.offset);
    const innerFrag = innerRange.cloneContents();
    const tmpDiv = document.createElement("div");
    tmpDiv.appendChild(innerFrag);
    const innerHTML = serializeReplacementHTML(tmpDiv);

    const outerRange = document.createRange();
    outerRange.setStart(outerStartPos.node, outerStartPos.offset);
    outerRange.setEnd(outerEndPos.node, outerEndPos.offset);

    const editSel = getRootSelection(root);
    if (!editSel) return false;
    editSel.removeAllRanges();
    editSel.addRange(outerRange);

    if (canUseCommand("insertHTML")) {
      document.execCommand("insertHTML", false, innerHTML);
      collapseSelectionToEnd(editSel);
    } else {
      outerRange.deleteContents();
      const frag = outerRange.createContextualFragment(innerHTML);
      outerRange.insertNode(frag);
      // Fallback caret positioning (simple)
      editSel.removeAllRanges();
    }

    return true;
  }

  function replaceClozeNumbersByBounds(root, editable, bounds, newNumbersText) {
    const { openStart, numbersStart, numbersEnd } = bounds;
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();

    const startInfo = mapSourceIndexToNodeOffset(editable, openStart, false);
    const mathjax = processClozesInsideMathjax ? getClosestMatchingNode(startInfo.node, "anki-mathjax") : null;
    if (mathjax) {
      const formula = mathjax.getAttribute("data-formula") || mathjax.getAttribute("data-mathjax") || "";
      const source = getEditableSourceText(editable);
      const fullRepr = mathjax.classList.contains("mjx-block")
                       ? "\\[" + formula + "\\]"
                       : "\\(" + formula + "\\)";
      const mjIdx = source.indexOf(fullRepr, Math.max(0, openStart - fullRepr.length - 10));

      if (mjIdx !== -1) {
        const formulaContentStartInSource = mjIdx + 2;
        const relNumStart = numbersStart - formulaContentStartInSource;
        const relNumEnd = numbersEnd - formulaContentStartInSource;

        if (relNumStart >= 0 && relNumEnd <= formula.length) {
          const newFormula = formula.slice(0, relNumStart) +
                             newNumbersText +
                             formula.slice(relNumEnd);

          const newEl = mathjax.cloneNode(true);
          newEl.setAttribute("data-formula", newFormula);
          if (newEl.hasAttribute("data-mathjax")) newEl.setAttribute("data-mathjax", newFormula);
          newEl.innerHTML = "";
          if (newEl.textContent === formula) newEl.textContent = newFormula;

          const range = document.createRange();
          range.setStartBefore(mathjax);
          range.setEndAfter(mathjax);

          const sel = getRootSelection(root);
          sel.removeAllRanges();
          sel.addRange(range);

          if (canUseCommand("insertHTML")) {
            document.execCommand("insertHTML", false, newEl.outerHTML);
          } else {
            mathjax.replaceWith(newEl);
          }
          return true;
        }
      }
    }

    const numStartPos = mapSourceIndexToNodeOffset(editable, numbersStart, false);
    const numEndPos = mapSourceIndexToNodeOffset(editable, numbersEnd, true);

    const numRange = document.createRange();
    numRange.setStart(numStartPos.node, numStartPos.offset);
    numRange.setEnd(numEndPos.node, numEndPos.offset);

    const editSel = getRootSelection(root);
    if (!editSel) return false;
    editSel.removeAllRanges();
    editSel.addRange(numRange);

    if (canUseCommand("insertText")) {
      document.execCommand("insertText", false, newNumbersText);
      collapseSelectionToEnd(editSel);
    } else if (canUseCommand("insertHTML")) {
      document.execCommand("insertHTML", false, newNumbersText);
      collapseSelectionToEnd(editSel);
    } else {
      numRange.deleteContents();
      const textNode = document.createTextNode(newNumbersText);
      numRange.insertNode(textNode);
      numRange.setStartAfter(textNode);
      numRange.collapse(true);
      editSel.removeAllRanges();
      editSel.addRange(numRange);
    }

    return true;
  }

  function applySingleClozeEditInEditable(root, editable, bounds, minPos, maxPos) {
    const edit = resolveMultiClozeEdit(bounds, minPos, maxPos);
    if (edit.action === "noop") return false;
    if (edit.action === "rewrite-numbers") {
      if (!replaceClozeNumbersByBounds(root, editable, bounds, edit.newNumbersText)) {
        return false;
      }
      removeUnusedAiHints(editable, edit.removedNums);
      return true;
    }
    if (!replaceClozeByBounds(root, editable, bounds)) {
      return false;
    }
    removeUnusedAiHints(editable, edit.removedNums);
    return true;
  }

  function applySingleClozeEditInTextarea(textarea, bounds, minPos, maxPos) {
    const edit = resolveMultiClozeEdit(bounds, minPos, maxPos);
    if (edit.action === "noop") return false;
    const text = textarea.value;
    if (edit.action === "rewrite-numbers") {
      textarea.value =
        text.slice(0, bounds.numbersStart) +
        edit.newNumbersText +
        text.slice(bounds.numbersEnd);
      textarea.selectionStart = textarea.selectionEnd =
        bounds.numbersStart + edit.newNumbersText.length;
      return true;
    }
    const content = text.slice(bounds.textStart, bounds.textEnd);
    textarea.value =
      text.slice(0, bounds.openStart) +
      content +
      text.slice(bounds.closeEnd);
    textarea.selectionStart = textarea.selectionEnd =
      bounds.openStart + content.length;
    return true;
  }

  function removeClozeAtCursor() {
    const root = getActiveRoot();
    const editable = getEditableDiv(root);
    if (!editable) return;
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();
    if (editable.tagName === "TEXTAREA" && !processClozesInsideMathjax) return;

    if (editable.focus) editable.focus();

    if (editable.tagName === "TEXTAREA") {
      const minPos = Math.min(editable.selectionStart, editable.selectionEnd);
      const maxPos = Math.max(editable.selectionStart, editable.selectionEnd);
      const bounds = findInnermostClozeAt(editable.value, minPos);
      if (!bounds) return;
      if (!applySingleClozeEditInTextarea(editable, bounds, minPos, maxPos)) return;
      notifyInput(editable);
      return;
    }

    const sel = root.getSelection ? root.getSelection() : document.getSelection();
    if (!sel || sel.rangeCount === 0) return;

    let range = sel.getRangeAt(0);
    let minPos;
    let maxPos;
    if (!range.collapsed) {
      const startIndex = getSourceIndexForBoundary(editable, range.startContainer, range.startOffset);
      const endIndex = getSourceIndexForBoundary(editable, range.endContainer, range.endOffset);
      if (startIndex < 0 || endIndex < 0) return;
      minPos = Math.min(startIndex, endIndex);
      maxPos = Math.max(startIndex, endIndex);
    } else {
      const pos = getCursorIndexInSource(editable, sel);
      if (pos < 0) return;
      minPos = pos;
      maxPos = pos;
    }

    const text = getEditableSourceText(editable);
    const bounds = findInnermostClozeAt(text, minPos);
    if (!bounds) return;

    if (!applySingleClozeEditInEditable(root, editable, bounds, minPos, maxPos)) return;

    // Notify Anki
    notifyInput(editable);
  }

  function getFocusedEditable(root) {
    const active = (root && root.activeElement) || document.activeElement;
    if (!active) return null;
    if (active.tagName === "TEXTAREA") return active;
    // isContentEditable is not reliable in every DOM (jsdom, shadow
    // retargeting), so also accept the contenteditable attribute.
    const contentEditableAttr =
      typeof active.getAttribute === "function"
        ? active.getAttribute("contenteditable")
        : null;
    if (
      active.isContentEditable ||
      active.contentEditable === "true" ||
      (contentEditableAttr !== null && contentEditableAttr !== "false")
    ) {
      return active;
    }
    return null;
  }

  function collectEditables(root) {
    const found = [];
    const seen = new Set();
    const gather = (scope) => {
      if (!scope || !scope.querySelectorAll) return;
      scope
        .querySelectorAll('[contenteditable="true"], textarea')
        .forEach((el) => {
          if (!seen.has(el)) {
            seen.add(el);
            found.push(el);
          }
        });
    };
    gather(root);
    // Fields may live inside shadow roots below the active root.
    const docScope = root && root.querySelectorAll ? root : document;
    docScope.querySelectorAll("*").forEach((el) => {
      if (el.shadowRoot) gather(el.shadowRoot);
    });
    return found;
  }

  function removeAllClozesFromTextarea(textarea) {
    const tmpDiv = document.createElement("div");
    tmpDiv.textContent = textarea.value;
    const removedClozeNums = removeAllClozesFromContainer(tmpDiv);
    if (!removedClozeNums || !removedClozeNums.length) return false;
    const newValue = tmpDiv.textContent || "";
    const cursor = Math.min(textarea.selectionStart || 0, newValue.length);
    textarea.value = newValue;
    textarea.selectionStart = textarea.selectionEnd = cursor;
    return true;
  }

  // Plan/apply split: compute every field's replacement from clones
  // upfront, then apply all of them before notifying Anki. Applying +
  // notifying field-by-field lets Anki re-render mid-loop and invalidates
  // the remaining fields' replacements.
  function _planRemoveAllClozesFromEditable(editable) {
    if (editable.tagName === "TEXTAREA") {
      const tmpDiv = document.createElement("div");
      tmpDiv.textContent = editable.value;
      const removedClozeNums = removeAllClozesFromContainer(tmpDiv);
      if (!removedClozeNums || !removedClozeNums.length) return null;
      return { editable, kind: "textarea", value: tmpDiv.textContent || "" };
    }
    const clone = editable.cloneNode(true);
    const removedClozeNums = removeAllClozesFromContainer(clone);
    if (!removedClozeNums || !removedClozeNums.length) return null;
    return {
      editable,
      kind: "html",
      html: serializeReplacementHTML(clone),
    };
  }

  function _applyRemoveAllPlan(root, plan) {
    const editable = plan.editable;
    if (plan.kind === "textarea") {
      const cursor = Math.min(editable.selectionStart || 0, plan.value.length);
      editable.value = plan.value;
      editable.selectionStart = editable.selectionEnd = cursor;
      return true;
    }

    const range = document.createRange();
    range.selectNodeContents(editable);
    const editSel = getRootSelection(root);
    if (!editSel) return false;

    // execCommand insertHTML replaces the *focused* field's selection;
    // for an unfocused field it appends at the caret instead of
    // replacing this field's contents (duplication bug). Only use it
    // when this field is the focused one; otherwise manipulate the
    // range directly, which works regardless of focus.
    const isFocused = getFocusedEditable(root) === editable;
    if (isFocused && canUseCommand("insertHTML")) {
      editSel.removeAllRanges();
      editSel.addRange(range);
      document.execCommand("insertHTML", false, plan.html);
      collapseSelectionToEnd(editSel);
    } else {
      range.deleteContents();
      const newFrag = range.createContextualFragment(plan.html);
      const lastNode = newFrag.lastChild;
      range.insertNode(newFrag);
      if (lastNode) {
        range.setStartAfter(lastNode);
        range.collapse(true);
        editSel.removeAllRanges();
        editSel.addRange(range);
      } else {
        editSel.removeAllRanges();
      }
    }
    return true;
  }

  function removeAllClozesFromEditable(root, editable) {
    // Work on a clone so index mapping stays stable, then replace the
    // whole field content in a single edit (one undo step).
    const plan = _planRemoveAllClozesFromEditable(editable);
    if (!plan) return false;
    return _applyRemoveAllPlan(root, plan);
  }

  function removeAllClozesFromAllEditables(root) {
    const plans = [];
    for (const editable of collectEditables(root)) {
      const plan = _planRemoveAllClozesFromEditable(editable);
      if (plan) {
        const fieldRoot =
          editable.getRootNode && editable.getRootNode() !== document
            ? editable.getRootNode()
            : root;
        plans.push({ plan, fieldRoot });
      }
    }
    let removedAny = false;
    for (const { plan, fieldRoot } of plans) {
      if (_applyRemoveAllPlan(fieldRoot, plan)) removedAny = true;
    }
    for (const { plan } of plans) {
      notifyInput(plan.editable);
    }
    return removedAny;
  }

  // Collapsed-cursor behavior: with multiple clozes in the field and
  // the cursor inside one of them, remove only that cloze (the original
  // cursor-aware behavior). With the cursor outside every cloze — or
  // with a single cloze in the field — remove all clozes in the field.
  function removeClozesForCollapsedCursorInEditable(root, editable, sel) {
    const text = getEditableSourceText(editable);
    const ranges = findAllClozeRanges(text);
    if (!ranges.length) return false;
    if (sel) {
      const pos = getCursorIndexInSource(editable, sel);
      const innermost = pos >= 0 ? findInnermostClozeAt(text, pos) : null;
      const isIndividualMulti =
        innermost &&
        getMultiClozeRemovalMode() === "individual" &&
        Array.isArray(innermost.clozeNumbers) &&
        innermost.clozeNumbers.length > 1;
      if (innermost && (ranges.length > 1 || isIndividualMulti)) {
        return applySingleClozeEditInEditable(root, editable, innermost, pos, pos);
      }
    }
    return removeAllClozesFromEditable(root, editable);
  }

  function removeClozesInSelection() {
    const root = getActiveRoot();
    const focusedEditable = getFocusedEditable(root);
    const editable = focusedEditable || getEditableDiv(root);
    if (!editable) return;
    const processClozesInsideMathjax = getProcessClozesInsideMathjax();
    if (editable.tagName === "TEXTAREA" && !processClozesInsideMathjax) return;

    if (editable.focus) editable.focus();

    if (!focusedEditable) {
      // Cursor is not inside any editor field (e.g. toolbar button or
      // shortcut pressed with no field focused): remove clozes from
      // every field instead of doing nothing.
      removeAllClozesFromAllEditables(root);
      return;
    }

    const sel = root.getSelection ? root.getSelection() : document.getSelection();
    
    // Handle Textarea (MathJax Editor Popup)
    if (editable.tagName === "TEXTAREA") {
      const start = editable.selectionStart;
      const end = editable.selectionEnd;
      if (start === end) {
        // Collapsed cursor: multiple clozes (or individual mode on a multi-cloze)
        // + cursor inside one -> edit only that cloze; otherwise remove all in the field.
        const ranges = findAllClozeRanges(editable.value);
        const innermost = findInnermostClozeAt(editable.value, start);
        const isIndividualMulti =
          innermost &&
          getMultiClozeRemovalMode() === "individual" &&
          Array.isArray(innermost.clozeNumbers) &&
          innermost.clozeNumbers.length > 1;
        if (innermost && (ranges.length > 1 || isIndividualMulti)) {
          if (applySingleClozeEditInTextarea(editable, innermost, start, start)) {
            notifyInput(editable);
          }
          return;
        }
        if (removeAllClozesFromTextarea(editable)) {
          notifyInput(editable);
        }
        return;
      }
      
      const minPos = Math.min(start, end);
      const maxPos = Math.max(start, end);
      const selectionText = editable.value.slice(minPos, maxPos);
      const tmpDiv = document.createElement("div");
      tmpDiv.textContent = selectionText;
      
      const removedClozeNums = removeAllClozesFromContainer(tmpDiv);
      if (!removedClozeNums || !removedClozeNums.length) {
        const fallback = findInnermostClozeAt(editable.value, minPos);
        if (fallback && applySingleClozeEditInTextarea(editable, fallback, minPos, maxPos)) {
          notifyInput(editable);
        }
        return;
      }
      
      const before = editable.value.slice(0, minPos);
      const after = editable.value.slice(maxPos);
      const newContent = tmpDiv.textContent;
      editable.value = before + newContent + after;
      editable.selectionStart = minPos;
      editable.selectionEnd = minPos + newContent.length;
      
      notifyInput(editable);
      return;
    }

    if (!sel || sel.rangeCount === 0) {
      // Field focused but no selection range survived: same as a
      // collapsed cursor — remove all clozes in this field.
      if (removeAllClozesFromEditable(root, editable)) {
        notifyInput(editable);
      }
      return;
    }

    let range = sel.getRangeAt(0);
    if (range.collapsed) {
      if (removeClozesForCollapsedCursorInEditable(root, editable, sel)) {
        notifyInput(editable);
      }
      return;
    }

    // Work on a detached fragment to preserve structure, then replace selection once.
    const frag = range.cloneContents();
    const tmpDiv = document.createElement("div");
    tmpDiv.appendChild(frag);

    if (!findAllClozeRanges(getEditableSourceText(tmpDiv)).length) {
      // No clozes fully inside the selection; fall back to cursor-based removal.
      removeClozeAtCursor();
      return;
    }

    const removedClozeNums = removeAllClozesFromContainer(tmpDiv);
    if (!removedClozeNums || !removedClozeNums.length) return;

    const replacementHTML = serializeReplacementHTML(tmpDiv);
    const editSel = getRootSelection(root);
    if (!editSel) return;
    editSel.removeAllRanges();
    editSel.addRange(range);

    if (canUseCommand("insertHTML")) {
      document.execCommand("insertHTML", false, replacementHTML);
      collapseSelectionToEnd(editSel);
    } else {
      range.deleteContents();
      const newFrag = range.createContextualFragment(replacementHTML);
      const lastNode = newFrag.lastChild;
      range.insertNode(newFrag);
      if (lastNode) {
        range.setStartAfter(lastNode);
        range.collapse(true);
        editSel.removeAllRanges();
        editSel.addRange(range);
      }
    }

    removeUnusedAiHints(editable, removedClozeNums);

    // Notify Anki
    notifyInput(editable);
  }

  // ==========================================
  // 9. EVENT LISTENERS & SETUP
  // ==========================================
  interceptWindowFunction("setClozeFields", function (fields) {
    editorClozeFields = Array.isArray(fields) ? fields.map(Boolean) : null;
  });

  // Public API expected by the add-on’s Python side and hotkey
  window.removeClozes = function () {
    removeClozesInSelection();
  };

  window.removeClozesBackend = function () {
    const root = getActiveRoot();
    const editable = getEditableDiv(root);
    // No focused field/selection: let the Python side fall back to the
    // JS path, which removes clozes from all fields in that case.
    if (!editable) return { changed: false, reason: "selection-collapsed" };

    const selection = root.getSelection ? root.getSelection() : document.getSelection();
    if (!selection || selection.rangeCount === 0) return { changed: false, reason: "selection-collapsed" };

    if (editable.tagName === "TEXTAREA") {
      const start = editable.selectionStart;
      const end = editable.selectionEnd;
      if (start === null || end === null) return { changed: false };
      if (start === end) return { changed: false, reason: "selection-collapsed" };

      const tmpDiv = document.createElement("div");
      tmpDiv.textContent = editable.value;
      const changed = removeClozesInContainerBySelection(tmpDiv, start, end);
      if (!changed) return { changed: false };
      return { changed: true, kind: "textarea", text: tmpDiv.textContent || "" };
    }

    const range = selection.getRangeAt(0);
    if (range.collapsed) return { changed: false, reason: "selection-collapsed" };
    const startIndex = getSourceIndexForBoundary(editable, range.startContainer, range.startOffset);
    const endIndex = getSourceIndexForBoundary(editable, range.endContainer, range.endOffset);
    if (startIndex < 0 || endIndex < 0) return { changed: false };

    const tmpDiv = document.createElement("div");
    tmpDiv.innerHTML = editable.innerHTML;
    const changed = removeClozesInContainerBySelection(tmpDiv, startIndex, endIndex);
    if (!changed) return { changed: false };

    const fieldIndex = getActiveFieldIndex(editable);
    if (fieldIndex === null) return { changed: false };
    return { changed: true, fieldIndex, html: serializeFieldHTML(tmpDiv) };
  };

  window.removeClozesShouldUseBackend = function () {
    if (!getProcessClozesInsideMathjax()) {
      return { useBackend: false, reason: "mathjax-processing-disabled" };
    }

    const root = getActiveRoot();
    const editable = getEditableDiv(root);
    if (!editable) return { useBackend: false, reason: "no-editable" };

    const selection = root.getSelection ? root.getSelection() : document.getSelection();
    if (!selection || selection.rangeCount === 0) {
      return { useBackend: false, reason: "no-selection" };
    }

    const range = selection.getRangeAt(0);
    if (range.collapsed) {
      return { useBackend: false, reason: "selection-collapsed" };
    }

    if (getClosestMatchingNode(range.startContainer, "anki-mathjax")) {
      return { useBackend: true, reason: "start-in-mathjax" };
    }
    if (getClosestMatchingNode(range.endContainer, "anki-mathjax")) {
      return { useBackend: true, reason: "end-in-mathjax" };
    }

    const frag = range.cloneContents();
    if (frag && frag.querySelector && frag.querySelector("anki-mathjax")) {
      return { useBackend: true, reason: "selection-contains-mathjax" };
    }

    return { useBackend: false, reason: "no-mathjax" };
  };

  window.applyRemoveClozesTextarea = function (value) {
    const root = getActiveRoot();
    const editable = getEditableDiv(root);
    if (!editable || editable.tagName !== "TEXTAREA") return false;
    if (typeof value !== "string") return false;
    editable.value = value;
    notifyInput(editable);
    return true;
  };

  // Export internal functions for unit testing
  window._RemoveClozesTestAPI = {
    findAllClozeRanges,
    findInnermostClozeAt,
    getMultiClozeRemovalMode,
    resolveMultiClozeEdit,
    removeClozesInContainerBySelection,
    getEditableSourceText,
    getCursorIndexInSource,
    mapSourceIndexToNodeOffset,
    serializeFieldHTML,
    serializeReplacementHTML,
    stripClozesFromHTML,
    stripClozesFromText,
    removeAllClozesFromContainer,
    removeAllClozesFromEditable,
    removeAllClozesFromTextarea,
    removeAllClozesFromAllEditables,
    replaceClozeByBounds,
    replaceClozeByBoundsInContainer,
    removeAiHint,
    syncAiHintsFromHistory,
  };

  function installUndoSyncHandler() {
    document.addEventListener("input", function (event) {
      const editable = getEditableFromEvent(event);
      if (editable && editable.tagName !== "TEXTAREA") {
        syncAiHintsFromHistory(editable);
      }
    });

    document.addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        setTimeout(() => {
          const root = getActiveRoot();
          const editable = getEditableDiv(root);
          if (editable && editable.tagName !== "TEXTAREA") {
            syncAiHintsFromHistory(editable);
          }
        }, 0);
      }
    });
  }

  installPasteHandlerIfNeeded();
  installReviewShortcutIfNeeded();
  installEditorBackupShortcutIfNeeded();
  installUndoSyncHandler();
})();
