from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from mteam_seed_recommender.push import (
    PushOptions,
    TorrentPushItem,
    extract_download_url,
    normalize_push_items,
    push_torrents_to_qb,
)
from mteam_seed_recommender.qbittorrent import QbittorrentError, _parse_add_response


class FakeMTeamClient:
    def post_json(self, endpoint, payload=None):
        torrent_id = endpoint.rsplit("=", 1)[-1]
        return {"code": "0", "message": "SUCCESS", "data": f"https://dl.example/{torrent_id}.torrent"}


class FakeQbClient:
    def __init__(self) -> None:
        self.calls = []

    def add_urls(self, urls, *, paused=True, category=None, tags=None, save_path=None):
        self.calls.append(
            {
                "urls": urls,
                "paused": paused,
                "category": category,
                "tags": tags,
                "save_path": save_path,
            }
        )
        return "Ok."


class PushTests(unittest.TestCase):
    def test_extract_download_url_accepts_string_response(self) -> None:
        url = extract_download_url({"data": "https://api.m-team.cc/api/rss/dlv2?tid=1"})
        self.assertEqual(url, "https://api.m-team.cc/api/rss/dlv2?tid=1")

    def test_normalize_push_items_deduplicates_ids(self) -> None:
        items = normalize_push_items(
            {
                "torrents": [
                    {"id": "1", "name": "one"},
                    {"id": "1", "name": "duplicate"},
                    {"torrentId": 2},
                    "3",
                ]
            }
        )
        self.assertEqual([item.torrent_id for item in items], ["1", "2", "3"])
        self.assertEqual(items[0].name, "one")

    def test_push_torrents_to_qb_generates_urls_and_adds_each_item(self) -> None:
        qb = FakeQbClient()
        with patch.dict(os.environ, {"MTEAM_API_KEY": "token", "QBITTORRENT_URL": "http://qb"}, clear=True):
            result = push_torrents_to_qb(
                [TorrentPushItem("1", "one"), TorrentPushItem("2", "two")],
                options=PushOptions(paused=True, category="mteam", tags="recommend"),
                mteam_client=FakeMTeamClient(),
                qb_client=qb,
            )

        self.assertTrue(result["ok"])
        self.assertEqual(result["succeeded"], 2)
        self.assertEqual(len(qb.calls), 2)
        self.assertEqual(qb.calls[0]["urls"], ["https://dl.example/1.torrent"])
        self.assertTrue(qb.calls[0]["paused"])
        self.assertEqual(qb.calls[0]["category"], "mteam")
        self.assertEqual(qb.calls[0]["tags"], "recommend")

    def test_qb_add_response_accepts_pending_json(self) -> None:
        message = _parse_add_response('{"added_torrent_ids":[],"failure_count":0,"pending_count":1,"success_count":0}')
        self.assertIn("pending=1", message)

    def test_qb_add_response_rejects_failure_json(self) -> None:
        with self.assertRaises(QbittorrentError):
            _parse_add_response('{"failure_count":1,"pending_count":0,"success_count":0}')


if __name__ == "__main__":
    unittest.main()
