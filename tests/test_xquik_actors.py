import unittest

from xquik_actors import (
    FOLLOWER_ACTOR_ID,
    TWEET_ACTOR_ID,
    XquikConfigError,
    build_xquik_plan,
    find_tweet_result,
    normalize_tweet_result,
    run_xquik_plan,
)


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 300

    def json(self):
        return self.payload


class FakeHttpClient:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return FakeResponse({"data": {"id": "run-1"}}, 201)

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        if "/actor-runs/" in url:
            return FakeResponse(
                {
                    "data": {
                        "status": "SUCCEEDED",
                        "defaultDatasetId": "dataset-1",
                    }
                }
            )
        return FakeResponse([{"id": "123"}])


class PaginatedHttpClient(FakeHttpClient):
    def __init__(self, items):
        super().__init__()
        self.items = items

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        if "/actor-runs/" in url:
            return FakeResponse(
                {
                    "data": {
                        "status": "SUCCEEDED",
                        "defaultDatasetId": "dataset-1",
                    }
                }
            )
        offset = kwargs["params"]["offset"]
        limit = kwargs["params"]["limit"]
        return FakeResponse(self.items[offset : offset + limit])


class PendingHttpClient(FakeHttpClient):
    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/abort"):
            return FakeResponse({"data": {"id": "run-1", "status": "ABORTED"}})
        return FakeResponse({"data": {"id": "run-1"}}, 201)

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return FakeResponse({"data": {"id": "run-1", "status": "RUNNING"}})


class XquikActorTests(unittest.TestCase):
    def test_builds_bounded_tweet_and_audience_plan(self):
        plan = build_xquik_plan(
            [
                "https://x.com/example/status/123",
                "https://twitter.com/example/status/456",
            ],
            {
                "useTweetScraper": True,
                "maxTotalChargeUsdPerRun": 0.5,
                "audienceRequests": [
                    {
                        "twitterHandles": ["brand_a", "brand_b"],
                        "relation": "followers",
                        "maxItems": 20,
                        "maxItemsPerTarget": 10,
                    }
                ],
            },
        )

        self.assertTrue(plan["enabled"])
        self.assertEqual(plan["maximumAggregateChargeUsd"], 1.0)
        self.assertEqual(plan["runs"][0]["actorId"], TWEET_ACTOR_ID)
        self.assertEqual(plan["runs"][0]["input"]["tweetIds"], ["123", "456"])
        self.assertEqual(plan["runs"][0]["input"]["maxItems"], 2)
        self.assertEqual(plan["runs"][1]["actorId"], FOLLOWER_ACTOR_ID)
        self.assertEqual(plan["runs"][1]["input"]["maxItemsPerTarget"], 10)
        self.assertTrue(plan["runs"][1]["input"]["includeTargetMetadata"])

    def test_rejects_unbalanced_multi_target_request(self):
        with self.assertRaises(XquikConfigError):
            build_xquik_plan(
                [],
                {
                    "maxTotalChargeUsdPerRun": 0.5,
                    "audienceRequests": [
                        {
                            "twitterHandles": ["brand_a", "brand_b"],
                            "relation": "followers",
                            "maxItems": 20,
                        }
                    ],
                },
            )

    def test_matches_tweets_by_id_instead_of_position(self):
        items = [
            {"id": "456", "text": "second"},
            {"tweetUrl": "https://x.com/example/status/123", "text": "first"},
        ]
        result = find_tweet_result(items, "https://x.com/example/status/123")
        self.assertEqual(result["text"], "first")

    def test_normalizes_nested_tweet_author_and_engagement(self):
        result = normalize_tweet_result(
            {
                "text": "Schema-shaped post",
                "author": {"id": "42", "username": "example", "name": "Example"},
                "likeCount": 12,
                "replyCount": 3,
                "retweetCount": 2,
                "viewCount": 99,
            }
        )

        self.assertEqual(
            result,
            {
                "text": "Schema-shaped post",
                "author": "example",
                "likes": 12,
                "comments": 3,
                "shares": 2,
                "views": 99,
            },
        )

    def test_runner_uses_header_auth_and_server_charge_cap(self):
        plan = build_xquik_plan(
            ["https://x.com/example/status/123"],
            {
                "useTweetScraper": True,
                "maxTotalChargeUsdPerRun": 0.5,
            },
        )
        http_client = FakeHttpClient()
        result = run_xquik_plan(
            "test-token",
            plan,
            http_client=http_client,
            sleep_fn=lambda _: None,
        )

        self.assertEqual(result["tweets"], [{"id": "123"}])
        for _, url, kwargs in http_client.calls:
            self.assertNotIn("token" + "=", url)
            self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-token")
        self.assertEqual(
            http_client.calls[0][2]["params"]["maxTotalChargeUsd"],
            0.5,
        )

    def test_runner_fetches_every_bounded_dataset_page(self):
        item_count = 1005
        plan = build_xquik_plan(
            [],
            {
                "maxTotalChargeUsdPerRun": 0.5,
                "audienceRequests": [
                    {
                        "twitterHandles": ["example"],
                        "relation": "followers",
                        "maxItems": item_count,
                    }
                ],
            },
        )
        http_client = PaginatedHttpClient(
            [{"id": str(index)} for index in range(item_count)]
        )

        result = run_xquik_plan(
            "test-token",
            plan,
            http_client=http_client,
            sleep_fn=lambda _: None,
        )

        records = result["audienceProfiles"][0]["records"]
        self.assertEqual(len(records), item_count)
        dataset_calls = [
            call for call in http_client.calls if "/datasets/" in call[1]
        ]
        self.assertEqual(
            [call[2]["params"]["offset"] for call in dataset_calls],
            [0, 1000],
        )
        self.assertEqual(
            [call[2]["params"]["limit"] for call in dataset_calls],
            [1000, 5],
        )

    def test_runner_aborts_a_run_that_exceeds_the_poll_limit(self):
        plan = build_xquik_plan(
            ["https://x.com/example/status/123"],
            {
                "useTweetScraper": True,
                "maxTotalChargeUsdPerRun": 0.5,
            },
        )
        http_client = PendingHttpClient()

        with self.assertRaisesRegex(
            RuntimeError,
            "run run-1 was aborted after 2 poll attempts",
        ):
            run_xquik_plan(
                "test-token",
                plan,
                http_client=http_client,
                sleep_fn=lambda _: None,
                poll_attempts=2,
            )

        abort_calls = [
            call for call in http_client.calls if call[1].endswith("/run-1/abort")
        ]
        self.assertEqual(len(abort_calls), 1)


if __name__ == "__main__":
    unittest.main()
