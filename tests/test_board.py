"""Run with: python3 -m unittest discover tests"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import board  # noqa: E402

GOOD = {
    "MIGRATION_NOTES.md": "# Notes", "UNITS.md": "# Units", "TESTS.md": "# Tests",
    "VERIFICATION.md": "# V\n\n| | |\n|---|---|\n| Verdict | **PASS WITH NOTES** |\n\n"
                       "| Original | New | Verdict | Note |\n|---|---|---|---|\n| a | b | FAIL | c |",
    "REVIEW.md": "text\n\nVerdict: ship", "REVIEW-tests.md": "## Verdict\n\nVerdict: ship. Fine.",
    "SUMMARY.md": "# S", "REVIEW-summary.md": "**Verdict:** `ship`",
}


class Runs(unittest.TestCase):
    def run_with(self, **changes):
        files = {**GOOD, **{k.replace("__", "-") + ".md": v for k, v in changes.items()}}
        with tempfile.TemporaryDirectory() as d:
            for name, text in files.items():
                if text is not None:
                    with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                        f.write(text)
            if "extraction.patch" in self.newer:
                path = os.path.join(d, "extraction.patch")
                open(path, "w").close()
                os.utime(path, (time.time() + 60,) * 2)
            return board.read_run("dunereco-X", d, None)

    newer = ()

    def test_finished_run_is_marked_not_built(self):
        r = self.run_with()
        self.assertEqual((r["who"], r["step"][:9]), ("you", "NOT BUILT"))
        self.assertEqual(r["cells"]["verif"], board.NOTES)

    def test_built_run(self):
        r = self.run_with(VALIDATION="rows\n\nidentical, in all 8 configurations")
        self.assertEqual(r["cells"]["build"], board.OK)
        self.assertIn("commit", r["step"])

    def test_problem_verdicts(self):
        for name, text, col, who in (
                ("REVIEW", "Verdict: fix first", "revw", "agent"),
                ("REVIEW", "Verdict: needs discussion", "revw", "you"),
                ("REVIEW__tests", "Verdict: fix first", "t-rev", "agent"),
                ("REVIEW__summary", "Verdict: fix first", "s-rev", "agent"),
                ("VALIDATION", "Verdict: different", "build", "agent"),
                ("VALIDATION", "could not validate: no input", "build", "you"),
                ("ANALYSIS", "## Verdict\n\n`differs`: one row", "analy", "agent")):
            r = self.run_with(**{name: text})
            self.assertEqual((r["cells"][col], r["who"]), (board.BAD, who), text)

    def test_partial_analysis_is_not_a_pass(self):
        r = self.run_with(ANALYSIS="## Verdict\n\nreproduces on reached paths: a, b")
        self.assertEqual(r["cells"]["analy"], board.NOTES)

    def test_unclear_verdicts_are_not_guessed(self):
        for text in ("no verdict here", "| Verdict | PASS / PASS WITH NOTES / FAIL |",
                     "| Verdict | passable |", ""):
            r = self.run_with(VERIFICATION=text)
            self.assertEqual((r["cells"]["verif"], r["who"]), (board.ODD, "you"), text)

    def test_layouts_seen_in_real_reports(self):
        table = "# Review\n\n| File | Verdict | Findings |\n|---|---|---|\n| `SUMMARY.md` | %s | none |\n" \
                "| `explainer.html` | **ship** (round 3) | 1 nit |\n| HANDOFF.md | | 1 |\n\nEnd."
        for text, state in (
                ("## Verdict\n\nReasons first.\n\n**ship**", board.OK),
                (table % "**ship**", board.OK), (table % "fix first", board.BAD),
                (table % "unsure", board.ODD),
                ("**Round 2 verdict: ship.** All fixed.\n\nEnd.", board.OK),
                ("**Current verdict (round 3): fix first.** x\n\n## Round 1 (verdict: ship)\n\nEnd.",
                 board.BAD),
                ("Verdict then: **fix first**.\n\n`SUMMARY.md`: ship. `explainer.html`: ship.", board.OK),
                ("Verdict then: x\n\n`SUMMARY.md`: ship. `explainer.html`: fix first.", board.BAD)):
            r = self.run_with(**{"REVIEW__summary": text})
            self.assertEqual(r["cells"]["s-rev"], state, text)

    def test_two_failed_rounds_stop(self):
        r = self.run_with(VERIFICATION="| Verdict | FAIL |")
        self.assertEqual(r["who"], "agent")
        r = self.run_with(VERIFICATION="| Verdict | FAIL |", **{"VERIFICATION__round1": "x"})
        self.assertEqual(r["who"], "you")

    def test_old_report_after_a_fix(self):
        self.newer = ("extraction.patch",)
        r = self.run_with()
        self.assertEqual((r["cells"]["verif"], r["who"]), (board.STALE, "agent"))

    def test_worktree_without_notes(self):
        self.assertEqual(board.read_run("a-B", None, "/x")["step"], "separate and extract")


class Tracked(unittest.TestCase):
    def page(self, answer):
        """The page for one finished run when gh gives this answer."""
        real = board.run
        board.run = lambda argv, timeout=8: answer if argv[0] == "gh" else None
        try:
            with tempfile.TemporaryDirectory() as d:
                os.makedirs(os.path.join(d, "larsim-X"))
                for name, text in GOOD.items():
                    with open(os.path.join(d, "larsim-X", name), "w", encoding="utf-8") as f:
                        f.write(text)
                ini = os.path.join(d, "p.ini")
                with open(ini, "w") as f:
                    f.write(f"[board]\nnotes = {d}\ntracker = my-org/7\n")
                return "\n".join(board.build(board.load_config(ini), board.Git(), {}, 130, False,
                                             board.Tracker(), wait=True)[0])
        finally:
            board.run = real

    def item(self, stage):
        return json.dumps({"items": [{"title": "larsim: X", "stage": stage, "review": "In review",
                                      "validation": "Art compare identical"}]})

    def test_handed_off_run_does_not_wait_for_you(self):
        page = self.page(self.item("Validation and review"))
        self.assertIn("nothing waiting", page)
        self.assertIn("Art compare identical, review: in review", page)

    def test_open_run_shows_both(self):
        page = self.page(self.item("Agent run"))
        self.assertIn("1 waiting for you", page)
        self.assertIn("tracker: Agent run", page)

    def test_tracker_failure_is_shown_and_hides_nothing(self):
        for answer in (None, "not json", "{}"):
            page = self.page(answer)
            self.assertIn("cannot read GitHub project my-org/7", page)
            self.assertIn("1 waiting for you", page)


class Plugin(unittest.TestCase):
    def test_first_start_with_an_empty_home(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "PATH": "/usr/bin:/bin", "PYTHONIOENCODING": "utf-8",
                   "PYTHONDONTWRITEBYTECODE": "1"}
            p = subprocess.run([sys.executable, os.path.join(board.HERE, "board.py"), "--once"],
                               env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            self.assertEqual((p.returncode, p.stderr), (0, b""))
            self.assertIn("none listed", p.stdout.decode("utf-8"))

    def test_plugin_manifest(self):
        try:
            import tomllib
        except ImportError:
            self.skipTest("needs Python 3.11")
        with open(os.path.join(board.HERE, "herdr-plugin.toml"), "rb") as f:
            plugin = tomllib.load(f)
        self.assertEqual(plugin["id"], "dune.board")   # board.py asks herdr for this name
        for entry in plugin["panes"] + plugin["actions"]:
            self.assertTrue(os.path.isfile(os.path.join(board.HERE, entry["command"][1])))


class Helpers(unittest.TestCase):
    def test_every_line_fits_the_window(self):
        with tempfile.NamedTemporaryFile("w", suffix=".ini") as f:
            f.write("[project A long project name that goes on]\nnext = " + "word " * 40)
            f.flush()
            for width in (38, 69, 70, 130):
                lines = board.build(board.load_config(f.name), board.Git(), {}, width, False)[0]
                self.assertLessEqual(max(map(board.cells, lines)), width)

    def test_emoji_take_two_cells_and_none_need_a_variation_selector(self):
        for icon in [*board.EMOJI.values(), *board.MOONS]:
            self.assertEqual((len(icon), board.cells(icon)), (1, 2), icon)
        self.assertEqual(board.cells(board.fit("🎲🎲🎲", 4)), 4)

    def test_logo_loads_and_every_row_is_as_wide_as_the_first(self):
        logos = board.load_logos()
        widths = {sum(board.cells(part[0]) for part in row) for row in logos["dune"]}
        self.assertEqual((len(logos["dune"]), len(widths)), (5, 1))

    def test_example_settings_load_and_name_no_missing_paths(self):
        cfg = board.load_config(os.path.join(board.HERE, "projects.example.ini"))
        self.assertIsNone(cfg["error"])
        self.assertEqual(cfg["projects"], [])

    def test_board_works_without_the_logo_file(self):
        real, board.HERE = board.HERE, "/nonexistent"
        try:
            lines = board.build(board.load_config("/nonexistent"), board.Git(), {}, 130, False)[0]
        finally:
            board.HERE = real
        self.assertIn(board.WORDMARK[0], "\n".join(lines))

    def test_card_edges_line_up_in_every_icon_style(self):
        for icons in ("all", "emoji", "plain"):
            with tempfile.NamedTemporaryFile("w", suffix=".ini") as f:
                f.write(f"[board]\nicons = {icons}\n[project larsim]\n[project X]\nicon = 🐟\n")
                f.flush()
                lines = board.build(board.load_config(f.name), board.Git(), {}, 100, False)[0]
            edges = [line for line in lines if line and line[0] in "╭│╰"]
            self.assertTrue(edges)
            self.assertEqual({board.cells(line) for line in edges}, {100}, icons)

    def test_key_explains_every_mark_and_fits(self):
        self.assertEqual({state for state, _ in board.KEY}, set(board.MARK))
        self.assertLessEqual({c for c, _ in board.COLUMNS}, {s[0] for s in board.STAGES})
        for width in (36, 66, 134):
            rows = ["".join(p[0] if isinstance(p, tuple) else p for p in row)
                    for row in board.key_rows(width)]
            self.assertLessEqual(max(map(board.cells, rows)), width)
            for _, label in board.KEY + board.COLUMNS:
                self.assertIn(label, "\n".join(rows))

    def test_memory_counts_descendants_once(self):
        table = {1: (10, "bash"), 2: (20, "claude"), 3: (50, "cc1plus"), 4: (99, "other")}
        self.assertEqual(board.tree_memory(1, table, {1: [2], 2: [3], 3: [1]}), (80, "cc1plus"))

    def test_escape_codes_are_dropped(self):
        self.assertEqual(board.clean("a\033[2Jb\n"), "a[2Jb")

    def test_broken_settings_do_not_crash(self):
        with tempfile.NamedTemporaryFile("w", suffix=".ini") as f:
            f.write("path without section")
            f.flush()
            self.assertTrue(board.load_config(f.name)["error"])


if __name__ == "__main__":
    unittest.main()
