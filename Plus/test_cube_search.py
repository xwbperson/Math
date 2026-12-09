"""Correctness tests for the fixed-target randomized collision search."""

import json
import multiprocessing as mp
from pathlib import Path
import queue
import random
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import cube_core
import cube_search
from cube_core import (SearchConfig, TARGETS, build_pair_filters, classify_sum,
                       floor_cuberoot, generate_candidate, nearest_cancellation_z,
                       search_worker, signed_random_integer, validate_config)


class ExactSearchTests(unittest.TestCase):
    def test_integer_cube_root_at_boundaries(self):
        for n in range(20000):
            root = floor_cuberoot(n)
            self.assertLessEqual(root**3, n)
            self.assertLess(n, (root + 1)**3)
        rng = random.Random(2026)
        for _ in range(100):
            value = rng.randrange(10**39, 10**40)
            for n in (value**3 - 1, value**3, value**3 + 1):
                root = floor_cuberoot(n)
                self.assertLessEqual(root**3, n)
                self.assertLess(n, (root + 1)**3)
        with self.assertRaises(ValueError):
            floor_cuberoot(-1)

    def test_fixed_targets_and_three_digit_filter(self):
        self.assertEqual(TARGETS, {114, 390, 627, 633, 732, 921, 975})
        for k in TARGETS:
            self.assertEqual(classify_sum(k), (True, True))
        for value in (-114, 0, 34, 41, 99, 1000):
            self.assertEqual(classify_sum(value), (False, False))
        self.assertEqual(classify_sum(100), (True, False))
        self.assertEqual(classify_sum(999), (True, False))

    def test_worker_counts_complete_sums_by_absolute_digit_length(self):
        maximum = 10**40 - 1
        triples = [
            (1, -1, 0), (1, -1, -2),          # 0 and -8
            (1, 1, 2), (2, 3, 4),            # 10 and 99
            (7, -6, -3), (-7, 6, 3), (10, -1, 0),  # 100, -100 and 999
            (1, -1, 10),                     # 1000
            (1, -1, 300), (1, -1, -300),      # 27 million, either sign
            (maximum, maximum, maximum),    # 121 digits
        ]
        candidates = [(x, y, z, x**3 + y**3) for x, y, z in triples] + [None]
        stop_event = Mock()
        stop_event.is_set.side_effect = [False, True]
        messages = queue.Queue()
        with patch.object(cube_core, "generate_candidate", side_effect=candidates), \
             patch.object(cube_core, "WORK_BATCH_SIZE", len(candidates)):
            search_worker(SearchConfig(1, maximum, 1, 2026), 0, stop_event, messages)

        reports = list(cube_core.drain_messages(messages))
        self.assertFalse([report for report in reports if report["type"] == "error"])
        self.assertEqual(sum(reports[0]["digit_counts"]), 0)
        done = reports[-1]
        counts = {digits: count for digits, count in enumerate(done["digit_counts"], 1) if count}
        self.assertEqual(counts, {1: 2, 2: 2, 3: 3, 4: 1, 8: 2, 121: 1})
        self.assertEqual(done["tested"], len(triples))
        self.assertEqual(done["rounds"], len(candidates))
        self.assertEqual(done["three_digit"], 2)

    def test_modular_pair_sieve_is_a_necessary_condition(self):
        ordered = sorted(TARGETS)
        tables, _ = build_pair_filters(TARGETS)
        for modulus, masks in tables:
            for index, target in enumerate(ordered):
                for z in range(modulus):
                    pair_residue = (target - z**3) % modulus
                    self.assertTrue(masks[pair_residue] & (1 << index),
                                    (modulus, target, z))

    def test_cancellation_generation_includes_known_large_solutions(self):
        examples = [
            (33, (8866128975287528, -8778405442862239, -2736111468807040)),
            (42, (-80538738812075974, 80435758145817515, 12602123297335631)),
        ]
        for target, (x, y, z) in examples:
            self.assertEqual(x**3 + y**3 + z**3, target)
            cancellation = -(x**3 + y**3)
            root = floor_cuberoot(abs(cancellation))
            self.assertIn(abs(z), (root, root + 1))
            self.assertEqual(z < 0, cancellation < 0)
            self.assertEqual(x % 3, y % 3)
            self.assertEqual(y % 3, z % 3)
            self.assertEqual(nearest_cancellation_z(x**3 + y**3, z % 3, 1,
                                                    max(abs(x), abs(y), abs(z))), z)

    def test_nearest_cancellation_is_exact(self):
        for minimum, maximum in ((1, 9), (10, 20), (1, 1), (3, 3)):
            for residue in (1, 2):
                allowed = [z for z in range(-maximum, maximum + 1)
                           if minimum <= abs(z) <= maximum and z % 3 == residue]
                for pair_sum in range(-3000, 3001, 17):
                    z = nearest_cancellation_z(pair_sum, residue, minimum, maximum)
                    if not allowed:
                        self.assertIsNone(z)
                    else:
                        self.assertIn(z, allowed)
                        self.assertEqual(abs(pair_sum + z**3),
                                         min(abs(pair_sum + other**3) for other in allowed))
        minimum, maximum = 10**39, 10**40 - 1
        for pair_sum in (10**120 - 100, -10**120 + 999):
            for residue in (1, 2):
                z = nearest_cancellation_z(pair_sum, residue, minimum, maximum)
                self.assertEqual(z % 3, residue)
                self.assertTrue(minimum <= abs(z) <= maximum)
                for other in (z - 3, z + 3):
                    if minimum <= abs(other) <= maximum:
                        self.assertLessEqual(abs(pair_sum + z**3), abs(pair_sum + other**3))

    def test_wide_digit_range_is_balanced(self):
        config = SearchConfig(10**16, 10**30 - 1, 1, 2026)
        rng = random.Random(45)
        counts = {digits: 0 for digits in range(17, 31)}
        for i in range(28000):
            residue = i % 2 + 1
            value = signed_random_integer(rng, config, residue)
            self.assertEqual(value % 3, residue)
            counts[len(str(abs(value)))] += 1
        self.assertTrue(all(1750 <= count <= 2250 for count in counts.values()), counts)

    def test_small_integer_ranges_and_necessary_residue_conditions(self):
        for x in range(-20, 21):
            for y in range(-20, 21):
                for z in range(-20, 21):
                    total_mod9 = (x**3 + y**3 + z**3) % 9
                    if total_mod9 in (3, 6):
                        expected_residue = 1 if total_mod9 == 3 else 2
                        self.assertEqual((x % 3, y % 3, z % 3),
                                         (expected_residue,) * 3)
        for minimum, maximum in ((1, 1), (2, 2), (3, 3), (7, 11)):
            cfg = SearchConfig(minimum, maximum, 1, 1)
            if minimum == maximum == 3:
                with self.assertRaises(ValueError):
                    validate_config(cfg)
                continue
            validate_config(cfg)
            rng = random.Random(2)
            for residue in (1, 2):
                for _ in range(20):
                    number = signed_random_integer(rng, cfg, residue)
                    self.assertTrue(minimum <= abs(number) <= maximum)
                    self.assertEqual(number % 3, residue)

    def test_random_candidates_stay_in_bounds_and_include_both_signs(self):
        cfg = SearchConfig(10**16, 10**30 - 1, 1, 2026)
        validate_config(cfg)
        rng = random.Random(cfg.seed)
        values = [generate_candidate(cfg, rng) for _ in range(500)]
        self.assertTrue(all(item is not None for item in values),
                        "Wide digit ranges should sample valid pairs directly")
        self.assertTrue(any(v > 0 for item in values for v in item[:3]))
        self.assertTrue(any(v < 0 for item in values for v in item[:3]))
        for x, y, z, pair_sum in values:
            self.assertTrue(all(cfg.minimum <= abs(v) <= cfg.maximum for v in (x, y, z)))
            self.assertEqual(pair_sum, x**3 + y**3)
            self.assertTrue(cube_core.possible_pair(pair_sum))
            self.assertIn(x % 3, (1, 2))
            self.assertEqual(x % 3, y % 3)
            self.assertEqual(y % 3, z % 3)

    def test_mock_hit_computes_sum_and_reports(self):
        # 192 has a tiny known representation. The real app keeps its seven
        # targets fixed; only this isolated test substitutes a target.
        targets = frozenset((192,))
        filters, all_bits = build_pair_filters(targets)
        config = SearchConfig(1, 9, 1, 2026)
        event, messages = threading.Event(), queue.Queue()
        class StopAfterHit(queue.Queue):
            def put(self, item, *args, **kwargs):
                super().put(item, *args, **kwargs)
                if item["type"] == "found":
                    event.set()

        messages = StopAfterHit()
        with patch.object(cube_core, "TARGETS", targets), \
             patch.object(cube_core, "PAIR_FILTERS", filters), \
             patch.object(cube_core, "ALL_TARGET_BITS", all_bits):
            worker = threading.Thread(target=search_worker, args=(config, 0, event, messages), daemon=True)
            worker.start()
            worker.join(timeout=5)
            if worker.is_alive():
                event.set()
                worker.join(timeout=1)
                self.fail("test worker did not find the known small representation")
        items = list(cube_core.drain_messages(messages))
        self.assertFalse([item for item in items if item["type"] == "error"])
        hits = [item for item in items if item["type"] == "found"]
        self.assertTrue(hits)
        for hit in hits:
            self.assertEqual(hit["target"], 192)
            self.assertEqual(sum(v**3 for v in hit["triple"]), 192)
            self.assertEqual({v % 3 for v in hit["triple"]}, {1})
        self.assertTrue(event.is_set())

    def test_real_spawn_worker_starts_and_stops(self):
        ctx = mp.get_context("spawn")
        event, messages = ctx.Event(), ctx.Queue()
        config = SearchConfig(10**17, 10**18 - 1, 1, 2026)
        process = ctx.Process(target=search_worker, args=(config, 0, event, messages))
        process.start()
        items = []
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    item = messages.get(timeout=0.3)
                    items.append(item)
                    if item["type"] == "progress" and item["rounds"] > 0:
                        break
                except queue.Empty:
                    pass
            event.set()
            while time.monotonic() < deadline:
                try:
                    item = messages.get(timeout=0.3)
                    items.append(item)
                    if item["type"] == "done":
                        break
                except queue.Empty:
                    pass
            process.join(timeout=3)
            self.assertEqual(process.exitcode, 0)
            self.assertFalse([item for item in items if item["type"] == "error"])
            self.assertTrue(any(item["rounds"] > 0 for item in items if item["type"] == "done"))
            self.assertFalse([item for item in items if item["type"] == "found"])
        finally:
            event.set()
            if process.is_alive():
                process.terminate()
                process.join()
            messages.close()

    def test_only_verified_fixed_targets_are_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "solutions.jsonl"
            record = {"target": "100", "x": "7", "y": "-6", "z": "-3"}
            with self.assertRaises(ValueError):
                cube_search.write_result(path, record)
            self.assertFalse(path.exists())
            with patch.object(cube_search, "TARGETS", frozenset((100,))):
                cube_search.write_result(path, record)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), record)
                with self.assertRaises(ValueError):
                    cube_search.write_result(path, dict(record, x="8"))
            self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 1)

    def test_ui_hit_handling_rechecks_and_saves(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "solutions.jsonl"
            app = cube_search.CubeSearchApp.__new__(cube_search.CubeSearchApp)
            app.config = SearchConfig(1, 9, 1, 2026)
            app.event = threading.Event()
            app.found_keys = set()
            app.worker_errors = []
            app.latest_result = ""
            app.show_text, app.copy_button, app.status = Mock(), Mock(), Mock()
            with patch.object(cube_search, "TARGETS", frozenset((100,))), \
                 patch.object(cube_search, "RESULTS_FILE", path):
                app.accept_solution({"target": 100, "triple": (7, -6, -3), "worker": 0})
                self.assertTrue(path.exists())
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["target"], "100")
                self.assertFalse(app.event.is_set())
                self.assertIn("100", app.latest_result)
                app.accept_solution({"target": 100, "triple": (7, -6, -3), "worker": 0})
                self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 1)


if __name__ == "__main__":
    mp.freeze_support()
    unittest.main(verbosity=2)
