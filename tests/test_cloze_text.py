import importlib.util
import sys
import unittest
from collections import Counter
from pathlib import Path


def load_cloze_text_module():
    module_path = (
        Path(__file__).resolve().parents[1] / "addon" / "cloze_text.py"
    )
    module_name = "cloze_text_under_test"
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class ClozeTextTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_cloze_text_module()

    # -- ranges / counting -------------------------------------------------

    def test_find_all_ranges_orders_by_opening_and_splits_hint(self):
        text = "{{c1::one {{c2::two}}::hint}} and {{C3::three}}"
        ranges = self.mod.find_all_cloze_ranges(text)
        self.assertEqual([r.cloze_num for r in ranges], [1, 2, 3])
        outer = ranges[0]
        self.assertEqual(text[outer.open_start : outer.text_start], "{{c1::")
        self.assertEqual(
            text[outer.text_start : outer.text_end], "one {{c2::two}}"
        )
        self.assertIsNotNone(outer.hint_start)
        self.assertEqual(text[outer.hint_start : outer.close_end], "::hint}}")

    def test_count_clozes_in_fields(self):
        counts = self.mod.count_clozes_in_fields(
            ["{{c1::a}} {{c1::b}}", "plain", "{{c2::c}}"]
        )
        self.assertEqual(counts, Counter({1: 2, 2: 1}))

    # -- selective removal --------------------------------------------------

    def test_remove_single_number_drops_hint_keeps_text(self):
        new, removed = self.mod.remove_clozes_by_number(
            "{{c1::Paris::the capital}} is in {{c2::France}}", {1}
        )
        self.assertEqual(new, "Paris is in {{c2::France}}")
        self.assertEqual(removed, Counter({1: 1}))

    def test_remove_multiple_numbers_and_every_occurrence(self):
        new, removed = self.mod.remove_clozes_by_number(
            "{{c1::a}} {{c2::b}} {{c1::c}} {{c3::d}}", {1, 3}
        )
        self.assertEqual(new, "a {{c2::b}} c d")
        self.assertEqual(removed, Counter({1: 2, 3: 1}))

    def test_remove_case_insensitive_opener(self):
        new, removed = self.mod.remove_clozes_by_number("{{C2::x}}", {2})
        self.assertEqual(new, "x")
        self.assertEqual(removed, Counter({2: 1}))

    def test_nested_remove_outer_keeps_inner_markup(self):
        new, _ = self.mod.remove_clozes_by_number(
            "{{c1::a {{c2::b}} c}}", {1}
        )
        self.assertEqual(new, "a {{c2::b}} c")

    def test_nested_remove_inner_keeps_outer_markup(self):
        new, _ = self.mod.remove_clozes_by_number(
            "{{c1::a {{c2::b}} c}}", {2}
        )
        self.assertEqual(new, "{{c1::a b c}}")

    def test_nested_remove_both_and_same_number_twice(self):
        new, removed = self.mod.remove_clozes_by_number(
            "{{c1::a {{c2::b}} c}}", {1, 2}
        )
        self.assertEqual(new, "a b c")
        self.assertEqual(removed, Counter({1: 1, 2: 1}))

        new, removed = self.mod.remove_clozes_by_number(
            "{{c1::a {{c1::b}} c}}", {1}
        )
        self.assertEqual(new, "a b c")
        self.assertEqual(removed, Counter({1: 2}))

    def test_html_around_and_inside_cloze_is_preserved(self):
        new, _ = self.mod.remove_clozes_by_number(
            "<b>{{c1::<i>bold</i> tail}}</b> {{c2::keep}}", {1}
        )
        self.assertEqual(new, "<b><i>bold</i> tail</b> {{c2::keep}}")

    def test_no_targets_or_no_clozes_is_identity(self):
        text = "{{c1::a}}"
        self.assertEqual(self.mod.remove_clozes_by_number(text, set()), (text, Counter()))
        self.assertEqual(
            self.mod.remove_clozes_by_number("plain", {1}), ("plain", Counter())
        )

    # -- MathJax ------------------------------------------------------------

    def test_cloze_inside_mathjax(self):
        text = r"\({{c1::\frac{a}{b}}}\) and {{c2::y}}"
        new, removed = self.mod.remove_clozes_by_number(text, {1})
        self.assertEqual(new, r"\(\frac{a}{b}\) and {{c2::y}}")
        self.assertEqual(removed, Counter({1: 1}))

    def test_mathjax_group_closing_next_to_cloze_end(self):
        new, _ = self.mod.remove_clozes_by_number(r"{{c1::\text{hello}}}", {1})
        self.assertEqual(new, r"\text{hello}")

    def test_double_colon_inside_mathjax_group_is_not_hint(self):
        new, _ = self.mod.remove_clozes_by_number(
            r"{{c1::\text{a::b}}}", {1}
        )
        self.assertEqual(new, r"\text{a::b}")

    def test_hint_inside_mathjax_cloze_is_dropped(self):
        new, _ = self.mod.remove_clozes_by_number(
            r"\({{c1::x::hint}}\)", {1}
        )
        self.assertEqual(new, r"\(x\)")

    # -- malformed input ----------------------------------------------------

    def test_unclosed_cloze_is_left_untouched(self):
        text = "{{c1::never closed"
        new, removed = self.mod.remove_clozes_by_number(text, {1})
        self.assertEqual(new, text)
        self.assertEqual(removed, Counter())

    def test_stray_single_brace_falls_back_to_cloze_nesting(self):
        new, removed = self.mod.remove_clozes_by_number(
            "{{c1::a { b}} and {{c2::x}}", {1}
        )
        self.assertEqual(new, "a { b and {{c2::x}}")
        self.assertEqual(removed, Counter({1: 1}))

    # -- AI hints ------------------------------------------------------------

    def test_strip_ai_hints_keeps_other_entries(self):
        text = (
            '{{c1::a}} <div class="ai-hints-json" contenteditable="false" '
            'style="display:none">{"c1": {"hints": ["h1"]}, "c2": {"hints": ["h2"]}}</div>'
        )
        new = self.mod.strip_ai_hints(text, {1})
        self.assertIn('"c2"', new)
        self.assertNotIn('"c1"', new)

    def test_strip_ai_hints_removes_div_when_empty(self):
        text = 'x<div class="ai-hints-json">{"c1": {}}</div>y'
        self.assertEqual(self.mod.strip_ai_hints(text, {1}), "xy")

    def test_strip_ai_hints_no_match_or_bad_json_is_identity(self):
        text = '<div class="ai-hints-json">not json</div>'
        self.assertEqual(self.mod.strip_ai_hints(text, {1}), text)
        self.assertEqual(self.mod.strip_ai_hints("plain", {1}), "plain")

    # -- whole-note fields ----------------------------------------------------

    def test_remove_from_fields_strips_hints_of_removed_numbers(self):
        fields = [
            "{{c1::a}} {{c2::b}}",
            '<div class="ai-hints-json">{"c1": {}, "c2": {}}</div>',
        ]
        new_fields, removed = self.mod.remove_cloze_numbers_from_fields(fields, {1})
        self.assertEqual(new_fields[0], "a {{c2::b}}")
        self.assertIn('"c2"', new_fields[1])
        self.assertNotIn('"c1"', new_fields[1])
        self.assertEqual(removed, Counter({1: 1}))

    def test_hint_kept_when_number_still_exists_somewhere(self):
        fields = [
            '{{c1::a}}<div class="ai-hints-json">{"c1": {}}</div>',
            "{{c1::unclosed",
        ]
        new_fields, removed = self.mod.remove_cloze_numbers_from_fields(fields, {1})
        # c1 was removed from field 0, but the malformed opener in field 1
        # remains, so its AI hint entry is kept.
        self.assertEqual(
            new_fields[0], 'a<div class="ai-hints-json">{"c1": {}}</div>'
        )
        self.assertEqual(new_fields[1], fields[1])
        self.assertEqual(removed, Counter({1: 1}))


    # -- multi-cloze syntax (issue #3) -------------------------------------

    def test_multi_cloze_ranges_and_counts(self):
        text = (
            "{{c1::-té}}, {{c2::-sion}}, or {{c3::-tion}} "
            "are {{c1,2,3,4::feminine}}."
        )
        ranges = self.mod.find_all_cloze_ranges(text)
        self.assertEqual(len(ranges), 4)
        self.assertEqual(ranges[3].cloze_nums, (1, 2, 3, 4))
        self.assertEqual(ranges[3].cloze_num, 1)
        self.assertEqual(
            self.mod.count_clozes_in_text(text),
            Counter({1: 2, 2: 2, 3: 2, 4: 1}),
        )

    def test_multi_cloze_partial_and_full_removal_examples(self):
        text = (
            "{{c1::-té}}, {{c2::-sion}}, or {{c3::-tion}} "
            "are {{c1,2,3,4::feminine}}."
        )
        new, removed = self.mod.remove_clozes_by_number(text, {2})
        self.assertEqual(
            new,
            "{{c1::-té}}, -sion, or {{c3::-tion}} are {{c1,3,4::feminine}}.",
        )
        self.assertEqual(removed, Counter({2: 2}))

        new, removed = self.mod.remove_clozes_by_number(text, {1, 3})
        self.assertEqual(
            new,
            "-té, {{c2::-sion}}, or -tion are {{c2,4::feminine}}.",
        )
        self.assertEqual(removed, Counter({1: 2, 3: 2}))

        new, removed = self.mod.remove_clozes_by_number(text, {1, 2, 3})
        self.assertEqual(
            new,
            "-té, -sion, or -tion are {{c4::feminine}}.",
        )
        self.assertEqual(removed, Counter({1: 2, 2: 2, 3: 2}))

        new, removed = self.mod.remove_clozes_by_number(text, {1, 2, 3, 4})
        self.assertEqual(new, "-té, -sion, or -tion are feminine.")
        self.assertEqual(removed, Counter({1: 2, 2: 2, 3: 2, 4: 1}))

    def test_multi_cloze_preserves_hint_and_case_until_all_removed(self):
        text = "{{C1,2::feminine::gender}}"
        new, removed = self.mod.remove_clozes_by_number(text, {1})
        self.assertEqual(new, "{{C2::feminine::gender}}")
        self.assertEqual(removed, Counter({1: 1}))

        new, removed = self.mod.remove_clozes_by_number(text, {1, 2})
        self.assertEqual(new, "feminine")
        self.assertEqual(removed, Counter({1: 1, 2: 1}))

    def test_multi_cloze_nested_and_mathjax(self):
        new, removed = self.mod.remove_clozes_by_number(
            r"\({{c1,2::\frac{a}{b}::hint}}\)", {1}
        )
        self.assertEqual(new, r"\({{c2::\frac{a}{b}::hint}}\)")
        self.assertEqual(removed, Counter({1: 1}))

        new, removed = self.mod.remove_clozes_by_number(
            "{{c1,2::outer {{c2::inner}}::h}}", {2}
        )
        self.assertEqual(new, "{{c1::outer inner::h}}")
        self.assertEqual(removed, Counter({2: 2}))

    def test_multi_cloze_ai_hints_and_malformed_opener(self):
        fields = [
            '{{c1,2::a}}<div class="ai-hints-json">{"c1": {}, "c2": {}}</div>',
            "{{c2,3::unclosed",
        ]
        new_fields, removed = self.mod.remove_cloze_numbers_from_fields(
            fields, {2}
        )
        self.assertEqual(
            new_fields[0],
            '{{c1::a}}<div class="ai-hints-json">{"c1": {}, "c2": {}}</div>',
        )
        self.assertEqual(removed, Counter({2: 1}))

        fields2 = [
            '{{c1,2::a}}<div class="ai-hints-json">{"c1": {}, "c2": {}}</div>',
        ]
        new_fields2, removed2 = self.mod.remove_cloze_numbers_from_fields(
            fields2, {2}
        )
        self.assertIn('"c1"', new_fields2[0])
        self.assertNotIn('"c2"', new_fields2[0])
        self.assertEqual(removed2, Counter({2: 1}))

if __name__ == "__main__":
    unittest.main()
