from __future__ import annotations

from datetime import datetime, timezone
import unittest

from mteam_seed_recommender.models import normalize_candidates, parse_size_gb
from mteam_seed_recommender.scoring import recommend, score_candidates


NOW = datetime(2026, 6, 24, tzinfo=timezone.utc)


class ParseSizeTests(unittest.TestCase):
    def test_parse_string_units(self) -> None:
        self.assertAlmostEqual(parse_size_gb("1 TiB"), 1024)
        self.assertAlmostEqual(parse_size_gb("512 MiB"), 0.5)

    def test_parse_numeric_auto_treats_large_numbers_as_bytes(self) -> None:
        self.assertAlmostEqual(parse_size_gb(1024**3, "auto"), 1.0)
        self.assertAlmostEqual(parse_size_gb(100, "auto"), 100.0)

    def test_parse_numeric_string_auto_treats_large_values_as_bytes(self) -> None:
        self.assertAlmostEqual(parse_size_gb(str(1024**3), "auto"), 1.0)
        self.assertAlmostEqual(parse_size_gb("100", "auto"), 100.0)


class ScoringTests(unittest.TestCase):
    def test_normalize_expands_list_of_api_page_responses(self) -> None:
        payload = [
            {
                "code": 0,
                "data": {
                    "data": [
                        {
                            "id": 1,
                            "name": "seed",
                            "size": "1 GB",
                            "seeders": 1,
                            "createdDate": "2026-04-01T00:00:00+00:00",
                        }
                    ]
                },
            }
        ]
        candidates = normalize_candidates(payload, now=NOW)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].torrent_id, "1")

    def test_outside_score_only_counts_official_candidates(self) -> None:
        payload = [
            {
                "id": 1,
                "name": "official-large",
                "size": "100 GB",
                "seeders": 2,
                "createdDate": "2026-04-01T00:00:00+00:00",
                "official": True,
            },
            {
                "id": 2,
                "name": "normal-large",
                "size": "100 GB",
                "seeders": 2,
                "createdDate": "2026-04-01T00:00:00+00:00",
                "official": False,
            },
        ]
        rows = score_candidates(normalize_candidates(payload, now=NOW))
        by_id = {row.candidate.torrent_id: row for row in rows}
        self.assertGreater(by_id["1"].outside_score, 0)
        self.assertEqual(by_id["2"].outside_score, 0)

    def test_large_official_has_higher_official_per_gb_than_small_official(self) -> None:
        payload = [
            {
                "id": 1,
                "name": "official-large",
                "size": "100 GB",
                "seeders": 1,
                "createdDate": "2026-04-01T00:00:00+00:00",
                "official": True,
            },
            {
                "id": 2,
                "name": "official-small",
                "size": "1 GB",
                "seeders": 1,
                "createdDate": "2026-04-01T00:00:00+00:00",
                "official": True,
            },
        ]
        candidates = normalize_candidates(payload, now=NOW)
        by_id = {candidate.torrent_id: candidate for candidate in candidates}
        self.assertGreater(by_id["1"].official_per_gb, by_id["2"].official_per_gb)

    def test_discount_changes_estimated_download_cost(self) -> None:
        payload = [
            {
                "id": 1,
                "name": "free-seed",
                "size": "100 GB",
                "seeders": 1,
                "createdDate": "2026-04-01T00:00:00+00:00",
                "status": {"discount": "FREE"},
            },
            {
                "id": 2,
                "name": "half-seed",
                "size": "100 GB",
                "seeders": 1,
                "createdDate": "2026-04-01T00:00:00+00:00",
                "status": {"discount": "PERCENT_50"},
            },
        ]
        candidates = normalize_candidates(payload, now=NOW)
        by_id = {candidate.torrent_id: candidate for candidate in candidates}
        self.assertEqual(by_id["1"].download_cost_gb, 0)
        self.assertEqual(by_id["1"].discount_label, "FREE")
        self.assertAlmostEqual(by_id["2"].download_cost_gb, 50)

    def test_recommend_respects_top_n_and_disk_limit(self) -> None:
        payload = [
            {
                "id": i,
                "name": f"seed-{i}",
                "size": "10 GB",
                "seeders": i,
                "createdDate": "2026-04-01T00:00:00+00:00",
                "official": i % 2 == 0,
            }
            for i in range(1, 10)
        ]
        rec = recommend(normalize_candidates(payload, now=NOW), top_n=3, disk_limit_gb=25)
        self.assertLessEqual(len(rec.top50_rows), 2)
        self.assertLessEqual(rec.total_disk_gb, 25)
        self.assertTrue(all(row.zone == "TOP50" for row in rec.top50_rows))

    def test_recommend_respects_download_limit(self) -> None:
        payload = [
            {
                "id": 1,
                "name": "free-large",
                "size": "100 GB",
                "seeders": 1,
                "createdDate": "2026-04-01T00:00:00+00:00",
                "status": {"discount": "FREE"},
            },
            {
                "id": 2,
                "name": "paid-large",
                "size": "100 GB",
                "seeders": 1,
                "createdDate": "2026-04-01T00:00:00+00:00",
                "status": {"discount": "NORMAL"},
            },
        ]
        rec = recommend(normalize_candidates(payload, now=NOW), top_n=2, download_limit_gb=1)
        self.assertEqual(len(rec.rows), 1)
        self.assertEqual(rec.total_download_gb, 0)
        self.assertEqual(rec.rows[0].candidate.torrent_id, "1")


if __name__ == "__main__":
    unittest.main()
