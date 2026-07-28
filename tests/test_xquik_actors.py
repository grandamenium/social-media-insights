import unittest

from xquik_actors import (
    FOLLOWER_ACTOR_ID,
    TWEET_ACTOR_ID,
    XquikConfigError,
    build_xquik_plan,
    find_tweet_result,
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


if __name__ == "__main__":
    unittest.main()
