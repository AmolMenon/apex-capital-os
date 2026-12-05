"""source_id -> connector. Sources without an automated connector (social_searcher,
f5bot) are manual/email only: the runner refuses to schedule them."""
from __future__ import annotations

from consumer_intel.connectors.base import Connector
from consumer_intel.connectors.feeds import FeedConnector, GoogleAlertsFeedConnector, TalkwalkerAlertsFeedConnector
from consumer_intel.connectors.official import (AppleReviewsConnector, BlueskyConnector,
                                                GoogleBusinessProfileOwnedConnector, GooglePlayOwnedConnector,
                                                HackerNewsConnector, MastodonConnector, MetaGraphOwnedConnector,
                                                RedditConnector, YouTubeConnector)
from consumer_intel.apify.connector import ApifyActorConnector
from consumer_intel.web.crawl import AllowlistedWebConnector

_ALL = (YouTubeConnector, RedditConnector, BlueskyConnector, MastodonConnector, HackerNewsConnector,
        AppleReviewsConnector, MetaGraphOwnedConnector, GoogleBusinessProfileOwnedConnector,
        GooglePlayOwnedConnector, FeedConnector, GoogleAlertsFeedConnector, TalkwalkerAlertsFeedConnector,
        AllowlistedWebConnector, ApifyActorConnector)
CONNECTORS: dict[str, type[Connector]] = {c.source_id: c for c in _ALL}


def connector_for(source_id: str) -> Connector:
    if source_id not in CONNECTORS:
        raise KeyError(f"no automated connector for {source_id!r}")
    return CONNECTORS[source_id]()
