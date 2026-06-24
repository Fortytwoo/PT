from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mteam_seed_recommender.config import load_dotenv
from mteam_seed_recommender.scoring import Weights
from mteam_seed_recommender.service import RecommendationOptions, run_recommendation


class ServiceTests(unittest.TestCase):
    def test_run_recommendation_with_sample_data(self) -> None:
        with patch.dict(
            os.environ,
            {"MTEAM_API_KEY": "", "MTEAM_COOKIE": "", "MTEAM_BASE_URL": "https://api.m-team.cc/api"},
            clear=True,
        ):
            result = run_recommendation(
                RecommendationOptions(
                    use_sample=True,
                    top_n=2,
                    outside_limit=2,
                    disk_limit_gb=150,
                    weights=Weights(),
                )
            )
        self.assertEqual(result["summary"]["candidates"], 3)
        self.assertEqual(result["summary"]["top50"], 2)
        self.assertEqual(result["summary"]["outside"], 0)
        self.assertEqual(len(result["recommendations"]), 2)
        self.assertEqual(result["summary"]["diskLimitGb"], 150)
        self.assertEqual(result["summary"]["currentHourlyBonus"], 0)
        self.assertGreater(result["summary"]["estimatedHourlyGain"], 0)
        self.assertEqual(
            result["summary"]["projectedHourlyBonus"],
            result["summary"]["estimatedHourlyGain"],
        )
        self.assertIn("estimated_hourly_gain", result["recommendations"][0])
        self.assertIn("resource_impact", result["recommendations"][0])
        self.assertIn("reason", result["recommendations"][0])

    def test_load_dotenv_keeps_existing_environment_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text(
                "MTEAM_API_KEY=from_file\n"
                "MTEAM_BASE_URL='https://test.example/api'\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"MTEAM_API_KEY": "existing"}, clear=True):
                load_dotenv(env_file)
                self.assertEqual(os.environ["MTEAM_API_KEY"], "existing")
                self.assertEqual(os.environ["MTEAM_BASE_URL"], "https://test.example/api")


if __name__ == "__main__":
    unittest.main()
