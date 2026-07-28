#!/usr/bin/env python3
"""Plan and run bounded Xquik Apify Actor requests."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

TWEET_ACTOR_ID = "wAusCMrm284Voaw86"
FOLLOWER_ACTOR_ID = "AaT0BcKU5GQh97wdt"
TWEET_ACTOR_URL = "https://apify.com/xquik/x-tweet-scraper"
FOLLOWER_ACTOR_URL = "https://apify.com/xquik/x-follower-scraper"

_FOLLOWER_TARGET_FIELDS = ("twitterHandles", "userIds", "listIds", "communityIds")
_FOLLOWER_ALLOWED_FIELDS = frozenset(
    {
        *_FOLLOWER_TARGET_FIELDS,
        "relation",
        "relations",
        "maxItems",
        "maxItemsPerTarget",
        "outputMode",
        "includeTargetMetadata",
        "dedupeMode",
        "overlapMode",
    }
)
_FOLLOWER_RELATIONS = frozenset(
    {
        "followers",
        "following",
        "verified_followers",
        "list_members",
        "list_followers",
        "community_members",
    }
)
_CONFIG_FIELDS = frozenset(
    {
        "useTweetScraper",
        "audienceRequests",
        "maxTotalChargeUsdPerRun",
    }
)


class XquikConfigError(ValueError):
    """Raised when an Xquik Actor request is not safely bounded."""


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise XquikConfigError(f"{field} must be a positive integer")
    return value


def _positive_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise XquikConfigError(f"{field} must be a positive number")
    return float(value)


def _tweet_id(url: str) -> str | None:
    match = re.search(r"/status(?:es)?/(\d+)", url)
    return match.group(1) if match else None


def _target_count(actor_input: Mapping[str, Any]) -> int:
    return sum(
        len(actor_input.get(field, []))
        for field in _FOLLOWER_TARGET_FIELDS
        if isinstance(actor_input.get(field), list)
    )


def _validate_follower_request(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise XquikConfigError(f"audienceRequests[{index}] must be an object")

    unknown = set(raw) - _FOLLOWER_ALLOWED_FIELDS
    if unknown:
        names = ", ".join(sorted(unknown))
        raise XquikConfigError(f"audienceRequests[{index}] has unsupported fields: {names}")

    actor_input = dict(raw)
    target_count = _target_count(actor_input)
    if target_count == 0:
        raise XquikConfigError(
            f"audienceRequests[{index}] needs a public handle, user, list, or community target"
        )

    relation = actor_input.get("relation")
    relations = actor_input.get("relations")
    if relation is None and relations is None:
        raise XquikConfigError(f"audienceRequests[{index}] needs relation or relations")
    if relation is not None and relation not in _FOLLOWER_RELATIONS:
        raise XquikConfigError(f"audienceRequests[{index}].relation is unsupported")
    if relations is not None:
        if not isinstance(relations, list) or not relations:
            raise XquikConfigError(f"audienceRequests[{index}].relations must be non-empty")
        if any(item not in _FOLLOWER_RELATIONS for item in relations):
            raise XquikConfigError(f"audienceRequests[{index}].relations is unsupported")

    actor_input["maxItems"] = _positive_int(
        actor_input.get("maxItems"),
        f"audienceRequests[{index}].maxItems",
    )
    if target_count > 1:
        actor_input["maxItemsPerTarget"] = _positive_int(
            actor_input.get("maxItemsPerTarget"),
            f"audienceRequests[{index}].maxItemsPerTarget",
        )
    elif "maxItemsPerTarget" in actor_input:
        actor_input["maxItemsPerTarget"] = _positive_int(
            actor_input["maxItemsPerTarget"],
            f"audienceRequests[{index}].maxItemsPerTarget",
        )

    actor_input.setdefault("outputMode", "compact")
    actor_input.setdefault("includeTargetMetadata", True)
    actor_input.setdefault("dedupeMode", "none")
    return actor_input


def build_xquik_plan(
    post_urls: Sequence[str],
    raw_config: Any,
) -> dict[str, Any]:
    """Return exact Actor inputs and their maximum aggregate charge."""
    if raw_config is None:
        return {
            "enabled": False,
            "usesTweetScraper": False,
            "runs": [],
            "maximumAggregateChargeUsd": 0,
        }
    if not isinstance(raw_config, Mapping):
        raise XquikConfigError("xquik must be an object")
    unknown_config = set(raw_config) - _CONFIG_FIELDS
    if unknown_config:
        names = ", ".join(sorted(unknown_config))
        raise XquikConfigError(f"xquik has unsupported fields: {names}")

    use_tweet_scraper = raw_config.get("useTweetScraper", False)
    if not isinstance(use_tweet_scraper, bool):
        raise XquikConfigError("xquik.useTweetScraper must be true or false")

    audience_requests = raw_config.get("audienceRequests", [])
    if not isinstance(audience_requests, list):
        raise XquikConfigError("xquik.audienceRequests must be an array")

    runs: list[dict[str, Any]] = []
    if use_tweet_scraper:
        tweet_ids = []
        for url in post_urls:
            if "twitter.com/" not in url and "x.com/" not in url:
                continue
            tweet_id = _tweet_id(url)
            if tweet_id is None:
                raise XquikConfigError(f"X post URL has no status ID: {url}")
            tweet_ids.append(tweet_id)
        if not tweet_ids:
            raise XquikConfigError("xquik.useTweetScraper needs at least one X post URL")

        runs.append(
            {
                "kind": "tweets",
                "actorId": TWEET_ACTOR_ID,
                "actorUrl": TWEET_ACTOR_URL,
                "input": {
                    "mode": "tweets",
                    "tweetIds": tweet_ids,
                    "maxItems": len(tweet_ids),
                    "outputVariant": "rich",
                    "fieldStyle": "camelCase",
                    "outputPreset": "nested",
                },
            }
        )

    for index, raw_request in enumerate(audience_requests):
        runs.append(
            {
                "kind": "audience",
                "requestIndex": index,
                "actorId": FOLLOWER_ACTOR_ID,
                "actorUrl": FOLLOWER_ACTOR_URL,
                "input": _validate_follower_request(raw_request, index),
            }
        )

    if not runs:
        return {
            "enabled": False,
            "usesTweetScraper": False,
            "runs": [],
            "maximumAggregateChargeUsd": 0,
        }

    per_run_cap = _positive_number(
        raw_config.get("maxTotalChargeUsdPerRun"),
        "xquik.maxTotalChargeUsdPerRun",
    )
    return {
        "enabled": True,
        "usesTweetScraper": use_tweet_scraper,
        "maxTotalChargeUsdPerRun": per_run_cap,
        "maximumAggregateChargeUsd": round(per_run_cap * len(runs), 6),
        "runs": runs,
    }


def find_tweet_result(items: Sequence[Mapping[str, Any]], url: str) -> Mapping[str, Any] | None:
    """Find one returned tweet without assigning records by array position."""
    wanted_id = _tweet_id(url)
    if wanted_id is None:
        return None

    for item in items:
        for field in ("id", "idStr", "tweetId", "restId", "rest_id"):
            value = item.get(field)
            if value is not None and str(value) == wanted_id:
                return item
        for field in ("url", "tweetUrl", "twitterUrl"):
            value = item.get(field)
            if isinstance(value, str) and _tweet_id(value) == wanted_id:
                return item
    return None


def _numeric_field(item: Mapping[str, Any], *fields: str) -> int | float:
    for field in fields:
        value = item.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
    return 0


def normalize_tweet_result(item: Mapping[str, Any]) -> dict[str, Any]:
    """Map the current nested Xquik tweet schema to the pipeline post shape."""
    author = item.get("author")
    if isinstance(author, Mapping):
        author_handle = next(
            (
                value
                for field in ("username", "handle", "screenName", "screen_name")
                if isinstance((value := author.get(field)), str) and value
            ),
            "unknown",
        )
    elif isinstance(author, str) and author:
        author_handle = author
    else:
        author_handle = next(
            (
                value
                for field in ("authorUsername", "username")
                if isinstance((value := item.get(field)), str) and value
            ),
            "unknown",
        )

    text = item.get("text")
    return {
        "text": text if isinstance(text, str) else "",
        "author": author_handle,
        "likes": _numeric_field(item, "likeCount", "likesCount", "likes"),
        "comments": _numeric_field(
            item,
            "replyCount",
            "commentsCount",
            "comments",
        ),
        "shares": _numeric_field(
            item,
            "retweetCount",
            "sharesCount",
            "shares",
        ),
        "views": _numeric_field(item, "viewCount", "viewsCount", "views"),
    }


def _request_json(response: Any, action: str) -> dict[str, Any]:
    if not response.ok:
        raise RuntimeError(f"Apify {action} failed with status {response.status_code}")
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError(f"Apify {action} returned an invalid response")
    return payload


def _download_dataset(
    dataset_id: str,
    max_items: int,
    headers: Mapping[str, str],
    http_client: Any,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0

    while len(items) < max_items:
        page_limit = min(1000, max_items - len(items))
        items_response = http_client.get(
            f"https://api.apify.com/v2/datasets/{dataset_id}/items",
            params={
                "format": "json",
                "limit": page_limit,
                "offset": offset,
            },
            headers=headers,
            timeout=30,
        )
        page = items_response.json() if items_response.ok else None
        if not isinstance(page, list):
            raise RuntimeError(
                f"Apify dataset download failed with status {items_response.status_code}"
            )
        if any(not isinstance(item, Mapping) for item in page):
            raise RuntimeError("Apify dataset contains a non-object item")
        items.extend(dict(item) for item in page[:page_limit])
        if len(page) < page_limit:
            break
        offset += page_limit

    return items


def _run_actor(
    token: str,
    actor_run: Mapping[str, Any],
    max_total_charge_usd: float,
    http_client: Any,
    sleep_fn: Callable[[float], None],
    poll_attempts: int,
) -> list[dict[str, Any]]:
    actor_id = actor_run["actorId"]
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "social-media-insights/xquik-actors",
    }
    start_url = f"https://api.apify.com/v2/acts/{actor_id}/runs"
    response = http_client.post(
        start_url,
        params={"maxTotalChargeUsd": max_total_charge_usd},
        json=actor_run["input"],
        headers=headers,
        timeout=30,
    )
    run_data = _request_json(response, "Actor start").get("data", {})
    run_id = run_data.get("id")
    if not run_id:
        raise RuntimeError("Apify Actor start returned no run ID")

    for _ in range(poll_attempts):
        status_response = http_client.get(
            f"https://api.apify.com/v2/actor-runs/{run_id}",
            headers=headers,
            timeout=10,
        )
        status_data = _request_json(status_response, "run status").get("data", {})
        status = status_data.get("status")
        if status == "SUCCEEDED":
            dataset_id = status_data.get("defaultDatasetId")
            if not dataset_id:
                raise RuntimeError("Apify run returned no dataset ID")
            return _download_dataset(
                dataset_id,
                int(actor_run["input"]["maxItems"]),
                headers,
                http_client,
            )
        if status in {"FAILED", "ABORTED", "TIMED-OUT"}:
            raise RuntimeError(f"Apify Actor run {run_id} ended with status {status}")
        sleep_fn(1)

    abort_response = http_client.post(
        f"https://api.apify.com/v2/actor-runs/{run_id}/abort",
        headers=headers,
        timeout=30,
    )
    if not abort_response.ok:
        raise RuntimeError(
            f"Apify Actor run {run_id} exceeded the poll limit and abort failed "
            f"with status {abort_response.status_code}; inspect it before retrying"
        )
    abort_data = _request_json(abort_response, "run abort").get("data", {})
    abort_status = abort_data.get("status")
    if abort_status == "SUCCEEDED":
        dataset_id = abort_data.get("defaultDatasetId")
        if not dataset_id:
            raise RuntimeError(f"Apify Actor run {run_id} returned no dataset ID")
        return _download_dataset(
            dataset_id,
            int(actor_run["input"]["maxItems"]),
            headers,
            http_client,
        )
    if abort_status != "ABORTED":
        raise RuntimeError(
            f"Apify Actor run {run_id} exceeded the poll limit; abort returned "
            f"{abort_status or 'an unknown status'}. Inspect it before retrying"
        )
    raise RuntimeError(
        f"Apify Actor run {run_id} was aborted after {poll_attempts} poll attempts"
    )


def run_xquik_plan(
    token: str,
    plan: Mapping[str, Any],
    *,
    http_client: Any = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    poll_attempts: int = 60,
) -> dict[str, Any]:
    """Execute an already approved plan with header-only authentication."""
    if not plan.get("enabled"):
        return {"tweets": [], "audienceProfiles": []}
    if not token:
        raise RuntimeError("APIFY_TOKEN is required for an approved Actor run")
    if http_client is None:
        import requests

        http_client = requests

    tweets: list[dict[str, Any]] = []
    audience_profiles: list[dict[str, Any]] = []
    cap = float(plan["maxTotalChargeUsdPerRun"])

    for actor_run in plan["runs"]:
        items = _run_actor(
            token,
            actor_run,
            cap,
            http_client,
            sleep_fn,
            poll_attempts,
        )
        if actor_run["kind"] == "tweets":
            tweets.extend(items)
        else:
            audience_profiles.append(
                {
                    "requestIndex": actor_run["requestIndex"],
                    "actorUrl": actor_run["actorUrl"],
                    "input": actor_run["input"],
                    "records": items,
                }
            )

    return {"tweets": tweets, "audienceProfiles": audience_profiles}
