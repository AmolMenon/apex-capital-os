"""Official, free API connectors (third-party public data) and company-authorised
owned-channel connectors. Response formats follow each provider's documentation and
are exercised against synthetic mock servers only; none has been run live.

Every connector reports limitations it hits during a run (ctx.gap) so coverage
reports never imply completeness that was not achieved.
"""
from __future__ import annotations

from urllib.parse import quote, urlsplit

from consumer_intel.connectors.base import CollectContext, Connector, PageGuard, html_to_text, parse_time
from consumer_intel.pipeline import RawItem


def _count(ctx: CollectContext, n: list) -> bool:
    n[0] += 1
    if n[0] > ctx.max_items:
        ctx.gap("max_items_reached")
        return False
    return True


# --------------------------------------------------------------------------- YouTube
class _QuotaExhausted(Exception):
    pass


class YouTubeConnector(Connector):
    """Videos of configured channels/videos, all their public comment threads, and every
    reply (fetching comments.list when a thread returns fewer replies than it has)."""
    source_id = "youtube_data_api"
    ceiling = {"posts": "yes", "comments": "yes", "replies": "yes", "history": "partial"}
    default_base = "https://www.googleapis.com/youtube/v3"

    def _get(self, ctx, path, params):
        budget = int(ctx.config.get("quota_budget_units", 2000))
        if ctx.units >= budget:
            ctx.gap("quota_budget_reached")
            raise _QuotaExhausted
        ctx.units += 1
        return ctx.fetcher.get(f"{self.base(ctx)}/{path}", params={**params, "key": ctx.secret}).json()

    def collect(self, ctx):
        n = [0]
        try:
            yield from self._collect(ctx, n)
        except _QuotaExhausted:
            return

    def _collect(self, ctx, n):
        video_ids = list(ctx.config.get("video_ids", []))
        if ctx.config.get("channel_id"):
            ch = self._get(ctx, "channels", {"part": "contentDetails", "id": ctx.config["channel_id"]})
            uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"] if ch.get("items") else None
            token, guard = None, PageGuard(ctx, ctx.config.get("max_pages", 50))
            while uploads and len(video_ids) < int(ctx.config.get("max_videos", 25)):
                page = self._get(ctx, "playlistItems", {"part": "contentDetails", "playlistId": uploads,
                                                        "maxResults": 50, **({"pageToken": token} if token else {})})
                video_ids += [i["contentDetails"]["videoId"] for i in page.get("items", [])]
                token = page.get("nextPageToken")
                if not guard.more(token):
                    break
        video_ids = video_ids[: int(ctx.config.get("max_videos", 25))]
        for i in range(0, len(video_ids), 50):
            vids = self._get(ctx, "videos", {"part": "snippet,statistics", "id": ",".join(video_ids[i:i + 50])})
            for v in vids.get("items", []):
                if not _count(ctx, n):
                    return
                st = v.get("statistics", {})
                yield RawItem("youtube", "post", external_id=f"yt:video:{v['id']}",
                              url=f"https://www.youtube.com/watch?v={v['id']}", title=v["snippet"].get("title"),
                              text=v["snippet"].get("description"), author=v["snippet"].get("channelTitle"),
                              published_at=parse_time(v["snippet"].get("publishedAt")),
                              thread_external_id=f"yt:video:{v['id']}",
                              engagement={k: int(st[k]) for k in ("viewCount", "likeCount", "commentCount") if k in st})
        for vid in video_ids:
            token, guard = None, PageGuard(ctx, ctx.config.get("max_pages", 50))
            while True:
                page = self._get(ctx, "commentThreads", {"part": "snippet,replies", "videoId": vid, "maxResults": 100,
                                                         "textFormat": "plainText",
                                                         **({"pageToken": token} if token else {})})
                for th in page.get("items", []):
                    top = th["snippet"]["topLevelComment"]
                    if not _count(ctx, n):
                        return
                    yield self._comment(top, vid, None)
                    included = (th.get("replies") or {}).get("comments", [])
                    total = int(th["snippet"].get("totalReplyCount", 0))
                    replies = included
                    if total > len(included):
                        replies = list(self._all_replies(ctx, top["id"]))
                    for r in replies:
                        if not _count(ctx, n):
                            return
                        yield self._comment(r, vid, top["id"])
                token = page.get("nextPageToken")
                if not guard.more(token):
                    break

    def _all_replies(self, ctx, parent_id):
        token, guard = None, PageGuard(ctx, ctx.config.get("max_pages", 50))
        while True:
            page = self._get(ctx, "comments", {"part": "snippet", "parentId": parent_id, "maxResults": 100,
                                               "textFormat": "plainText", **({"pageToken": token} if token else {})})
            yield from page.get("items", [])
            token = page.get("nextPageToken")
            if not guard.more(token):
                return

    @staticmethod
    def _comment(c, video_id, parent_id):
        s = c["snippet"]
        return RawItem("youtube", "reply" if parent_id else "comment", external_id=f"yt:comment:{c['id']}",
                       url=f"https://www.youtube.com/watch?v={video_id}&lc={c['id']}",
                       text=s.get("textOriginal") or s.get("textDisplay"), author=s.get("authorDisplayName"),
                       published_at=parse_time(s.get("publishedAt")),
                       parent_external_id=f"yt:comment:{parent_id}" if parent_id else f"yt:video:{video_id}",
                       thread_external_id=f"yt:video:{video_id}", engagement={"likes": int(s.get("likeCount", 0))})


# --------------------------------------------------------------------------- Reddit
class RedditConnector(Connector):
    """Search/subreddit listings and full comment trees via the OAuth API. 'more'
    placeholders (collapsed replies) are reported as a coverage gap, not followed."""
    source_id = "reddit_data_api"
    ceiling = {"posts": "yes", "comments": "partial", "replies": "partial", "history": "partial"}
    default_base = "https://oauth.reddit.com"
    token_url = "https://www.reddit.com/api/v1/access_token"

    def collect(self, ctx):
        client_id, _, client_secret = (ctx.secret or ":").partition(":")
        tok = ctx.fetcher.post_form(ctx.config.get("token_url", self.token_url), {"grant_type": "client_credentials"},
                                    basic=(client_id, client_secret)).json()["access_token"]
        n, seen_posts = [0], set()
        listings = [("search", {"q": ctx.config["query"], "sort": "new", "limit": 100, "type": "link"})] \
            if ctx.config.get("query") else []
        listings += [(f"r/{s}/new", {"limit": 100}) for s in ctx.config.get("subreddits", [])]
        for path, params in listings:
            after, pages, seen = None, 0, set()
            while pages < int(ctx.config.get("max_pages", 5)):
                data = ctx.fetcher.get(f"{self.base(ctx)}/{path}", params={**params, **({"after": after} if after else {})},
                                       bearer=tok).json()["data"]
                pages += 1
                for child in data.get("children", []):
                    p = child["data"]
                    if p["name"] in seen_posts:          # same post in several listings/pages
                        continue
                    seen_posts.add(p["name"])
                    if not _count(ctx, n):
                        return
                    yield RawItem("reddit", "post", external_id=f"reddit:{p['name']}",
                                  url="https://www.reddit.com" + p.get("permalink", ""), title=p.get("title"),
                                  text=p.get("selftext"), author=p.get("author"),
                                  published_at=parse_time(p.get("created_utc") and int(p["created_utc"])),
                                  thread_external_id=f"reddit:{p['name']}",
                                  engagement={"score": p.get("score", 0), "num_comments": p.get("num_comments", 0)})
                    yield from self._comments(ctx, tok, p, n)
                after = data.get("after")
                if not after:
                    break
                if after in seen:
                    ctx.gap("pagination_loop_detected")
                    after = None
                    break
                seen.add(after)
            if after:
                ctx.gap("listing_truncated")

    def _comments(self, ctx, tok, post, n):
        tree = ctx.fetcher.get(f"{self.base(ctx)}/comments/{post['id']}", params={"limit": 500, "depth": 10},
                               bearer=tok).json()
        stack = [(c, post["name"]) for c in tree[1]["data"]["children"]] if len(tree) > 1 else []
        while stack:
            node, parent = stack.pop(0)
            if node.get("kind") == "more":
                ctx.gap("collapsed_replies_not_fetched", len(node["data"].get("children", [])))
                continue
            c = node["data"]
            if not _count(ctx, n):
                return
            yield RawItem("reddit", "comment" if parent == post["name"] else "reply",
                          external_id=f"reddit:{c['name']}", url="https://www.reddit.com" + c.get("permalink", ""),
                          text=c.get("body"), author=c.get("author"),
                          published_at=parse_time(c.get("created_utc") and int(c["created_utc"])),
                          parent_external_id=f"reddit:{parent}", thread_external_id=f"reddit:{post['name']}",
                          engagement={"score": c.get("score", 0)})
            replies = c.get("replies")
            if isinstance(replies, dict):
                stack.extend((r, c["name"]) for r in replies["data"]["children"])


# --------------------------------------------------------------------------- Bluesky
class BlueskyConnector(Connector):
    source_id = "bluesky_public_api"
    ceiling = {"posts": "yes", "comments": "partial", "replies": "partial", "history": "partial"}
    default_base = "https://public.api.bsky.app"

    def collect(self, ctx):
        n = [0]
        for q in ctx.config.get("queries", []):
            cursor, pages, guard = None, 0, PageGuard(ctx, ctx.config.get("max_pages", 5))
            while pages < int(ctx.config.get("max_pages", 5)):
                data = ctx.fetcher.get(f"{self.base(ctx)}/xrpc/app.bsky.feed.searchPosts",
                                       params={"q": q, "limit": 100, **({"cursor": cursor} if cursor else {})}).json()
                pages += 1
                for p in data.get("posts", []):
                    if not _count(ctx, n):
                        return
                    yield self._item(p, None, p["uri"])
                    if p.get("replyCount"):
                        thread = ctx.fetcher.get(f"{self.base(ctx)}/xrpc/app.bsky.feed.getPostThread",
                                                 params={"uri": p["uri"], "depth": 10}).json()
                        stack = [(r, p["uri"]) for r in thread.get("thread", {}).get("replies", [])]
                        while stack:
                            node, parent = stack.pop(0)
                            if "post" not in node:
                                ctx.gap("blocked_or_missing_reply")
                                continue
                            if not _count(ctx, n):
                                return
                            yield self._item(node["post"], parent, p["uri"])
                            stack.extend((r, node["post"]["uri"]) for r in node.get("replies", []))
                cursor = data.get("cursor")
                if not guard.more(cursor):
                    break

    @staticmethod
    def _item(p, parent, root):
        handle = p.get("author", {}).get("handle", "")
        rkey = p["uri"].rsplit("/", 1)[-1]
        return RawItem("bluesky", "post" if parent is None else ("comment" if parent == root else "reply"),
                       external_id=f"bsky:{p['uri']}", url=f"https://bsky.app/profile/{handle}/post/{rkey}",
                       text=p.get("record", {}).get("text"), author=handle,
                       published_at=parse_time(p.get("record", {}).get("createdAt")),
                       parent_external_id=f"bsky:{parent}" if parent else None, thread_external_id=f"bsky:{root}",
                       engagement={k: p.get(k, 0) for k in ("likeCount", "replyCount", "repostCount")})


# --------------------------------------------------------------------------- Mastodon
class MastodonConnector(Connector):
    source_id = "mastodon_api"
    ceiling = {"posts": "partial", "comments": "partial", "replies": "partial", "history": "partial"}

    def base(self, ctx):
        return ctx.config["instance"].rstrip("/")

    def collect(self, ctx):
        n = [0]
        for tag in ctx.config.get("hashtags", []):
            statuses = ctx.fetcher.get(f"{self.base(ctx)}/api/v1/timelines/tag/{quote(tag.lstrip('#'))}",
                                       params={"limit": 40}).json()
            for s in statuses:
                if not _count(ctx, n):
                    return
                yield self._item(s, None, s["id"])
                if s.get("replies_count"):
                    ctxd = ctx.fetcher.get(f"{self.base(ctx)}/api/v1/statuses/{s['id']}/context").json()
                    for d in ctxd.get("descendants", []):
                        if not _count(ctx, n):
                            return
                        yield self._item(d, d.get("in_reply_to_id"), s["id"])

    def _item(self, s, parent, root):
        host = urlsplit(s.get("url") or "").netloc
        return RawItem("mastodon", "post" if parent is None else ("comment" if parent == root else "reply"),
                       external_id=f"mastodon:{host}:{s['id']}", url=s.get("url"), text=html_to_text(s.get("content")),
                       author=(s.get("account") or {}).get("acct"), published_at=parse_time(s.get("created_at")),
                       parent_external_id=f"mastodon:{host}:{parent}" if parent else None,
                       thread_external_id=f"mastodon:{host}:{root}",
                       engagement={"favourites": s.get("favourites_count", 0), "replies": s.get("replies_count", 0)})


# --------------------------------------------------------------------------- Hacker News
class HackerNewsConnector(Connector):
    source_id = "hackernews_api"
    ceiling = {"posts": "yes", "comments": "partial", "replies": "partial", "history": "partial"}
    default_base = "https://hn.algolia.com"

    def collect(self, ctx):
        n = [0]
        for q in ctx.config.get("queries", []):
            page, pages = 0, int(ctx.config.get("max_pages", 5))
            while page < pages:
                data = ctx.fetcher.get(f"{self.base(ctx)}/api/v1/search_by_date",
                                       params={"query": q, "tags": "(story,comment)", "hitsPerPage": 100,
                                               "page": page}).json()
                for h in data.get("hits", []):
                    if not _count(ctx, n):
                        return
                    tags = h.get("_tags", [])
                    is_story = "story" in tags
                    parent, story = h.get("parent_id"), h.get("story_id")
                    yield RawItem(
                        "hackernews", "post" if is_story else ("comment" if parent == story else "reply"),
                        external_id=f"hn:{h['objectID']}", url=f"https://news.ycombinator.com/item?id={h['objectID']}",
                        title=h.get("title") or h.get("story_title"),
                        text=html_to_text(h.get("comment_text") or h.get("story_text")), author=h.get("author"),
                        published_at=parse_time(h.get("created_at")),
                        parent_external_id=f"hn:{parent}" if parent else None,
                        thread_external_id=f"hn:{story or h['objectID']}",
                        engagement={"points": h.get("points") or 0, "num_comments": h.get("num_comments") or 0})
                page += 1
                if page >= int(data.get("nbPages", 0)):
                    break


# --------------------------------------------------------------------------- Apple App Store reviews
class AppleReviewsConnector(Connector):
    source_id = "apple_app_store_reviews"
    ceiling = {"posts": "no", "comments": "yes", "replies": "no", "history": "partial"}
    default_base = "https://itunes.apple.com"

    def collect(self, ctx):
        n = [0]
        for country in ctx.config.get("countries", ["in"]):
            for page in range(1, int(ctx.config.get("max_pages", 10)) + 1):
                feed = ctx.fetcher.get(f"{self.base(ctx)}/{country}/rss/customerreviews/page={page}/"
                                       f"id={ctx.config['app_id']}/sortby=mostrecent/json").json().get("feed", {})
                entries = feed.get("entry", [])
                if isinstance(entries, dict):
                    entries = [entries]
                reviews = [e for e in entries if "im:rating" in e]
                if not reviews:
                    break
                for e in reviews:
                    if not _count(ctx, n):
                        return
                    yield RawItem("app_store", "review", external_id=f"appstore:{e['id']['label']}",
                                  title=e.get("title", {}).get("label"), text=e.get("content", {}).get("label"),
                                  author=e.get("author", {}).get("name", {}).get("label"),
                                  published_at=parse_time(e.get("updated", {}).get("label")),
                                  engagement={"rating": int(e["im:rating"]["label"])})
            ctx.gap("recent_reviews_only")


# --------------------------------------------------------------------------- company-authorised (owned)
class MetaGraphOwnedConnector(Connector):
    """The company's OWN Instagram media and Facebook page posts, with comments and
    replies, using a token the company granted. Third-party content is out of scope."""
    source_id = "meta_graph_owned"
    ceiling = {"posts": "yes", "comments": "yes", "replies": "yes", "history": "partial"}
    default_base = "https://graph.facebook.com/v21.0"

    def _pages(self, ctx, url, params):
        guard = PageGuard(ctx, ctx.config.get("max_pages", 50))
        while url:
            data = ctx.fetcher.get(url, params=params, bearer=ctx.secret).json()
            yield from data.get("data", [])
            url, params = (data.get("paging") or {}).get("next"), None
            if not guard.more(url):
                return

    def collect(self, ctx):
        n = [0]
        b = self.base(ctx)
        ig, fb = ctx.config.get("instagram_user_id"), ctx.config.get("facebook_page_id")
        sources = []
        if ig:
            sources.append(("instagram", f"{b}/{ig}/media", {"fields": "id,caption,timestamp,permalink,like_count,"
                                                                       "comments_count", "limit": 50}))
        if fb:
            sources.append(("facebook", f"{b}/{fb}/posts", {"fields": "id,message,created_time,permalink_url",
                                                            "limit": 50}))
        for platform, url, params in sources:
            for m in self._pages(ctx, url, params):
                if not _count(ctx, n):
                    return
                yield RawItem(platform, "post", external_id=f"{platform}:{m['id']}",
                              url=m.get("permalink") or m.get("permalink_url"),
                              text=m.get("caption") or m.get("message"),
                              published_at=parse_time(m.get("timestamp") or m.get("created_time")),
                              thread_external_id=f"{platform}:{m['id']}",
                              engagement={k: m[k] for k in ("like_count", "comments_count") if k in m})
                fields = ("id,text,timestamp,username,like_count,replies{id,text,timestamp,username,like_count}"
                          if platform == "instagram" else
                          "id,message,created_time,from,comments{id,message,created_time,from}")
                for c in self._pages(ctx, f"{b}/{m['id']}/comments", {"fields": fields, "limit": 50}):
                    if not _count(ctx, n):
                        return
                    yield self._comment(platform, c, m["id"], m["id"])
                    for r in (c.get("replies") or c.get("comments") or {}).get("data", []):
                        if not _count(ctx, n):
                            return
                        yield self._comment(platform, r, c["id"], m["id"])

    @staticmethod
    def _comment(platform, c, parent, root):
        author = c.get("username") or (c.get("from") or {}).get("name")
        return RawItem(platform, "comment" if parent == root else "reply", external_id=f"{platform}:{c['id']}",
                       text=c.get("text") or c.get("message"), author=author,
                       published_at=parse_time(c.get("timestamp") or c.get("created_time")),
                       parent_external_id=f"{platform}:{parent}", thread_external_id=f"{platform}:{root}",
                       engagement={"likes": c.get("like_count", 0)})


class GoogleBusinessProfileOwnedConnector(Connector):
    source_id = "google_business_profile_owned"
    ceiling = {"posts": "no", "comments": "yes", "replies": "yes", "history": "partial"}
    default_base = "https://mybusiness.googleapis.com/v4"

    def collect(self, ctx):
        n = [0]
        for loc in ctx.config.get("locations", []):      # "accounts/{a}/locations/{l}"
            token, guard = None, PageGuard(ctx, ctx.config.get("max_pages", 50))
            while True:
                data = ctx.fetcher.get(f"{self.base(ctx)}/{loc}/reviews",
                                       params={"pageSize": 50, **({"pageToken": token} if token else {})},
                                       bearer=ctx.secret).json()
                for r in data.get("reviews", []):
                    if not _count(ctx, n):
                        return
                    rid = f"gbp:{r['reviewId']}"
                    yield RawItem("google_reviews", "review", external_id=rid, text=r.get("comment"),
                                  author=(r.get("reviewer") or {}).get("displayName"),
                                  published_at=parse_time(r.get("createTime")), thread_external_id=rid,
                                  engagement={"star_rating": r.get("starRating")})
                    reply = r.get("reviewReply")
                    if reply:
                        yield RawItem("google_reviews", "reply", external_id=f"{rid}:owner_reply",
                                      text=reply.get("comment"), author="__owner__",
                                      published_at=parse_time(reply.get("updateTime")), parent_external_id=rid,
                                      thread_external_id=rid)
                token = data.get("nextPageToken")
                if not guard.more(token):
                    break


class GooglePlayOwnedConnector(Connector):
    source_id = "google_play_developer_owned"
    ceiling = {"posts": "no", "comments": "yes", "replies": "yes", "history": "partial"}
    default_base = "https://androidpublisher.googleapis.com/androidpublisher/v3"

    def collect(self, ctx):
        n = [0]
        pkg = ctx.config["package_name"]
        token, guard = None, PageGuard(ctx, ctx.config.get("max_pages", 50))
        while True:
            data = ctx.fetcher.get(f"{self.base(ctx)}/applications/{pkg}/reviews",
                                   params={"maxResults": 100, **({"token": token} if token else {})},
                                   bearer=ctx.secret).json()
            for r in data.get("reviews", []):
                rid = f"play:{r['reviewId']}"
                for c in r.get("comments", []):
                    if not _count(ctx, n):
                        return
                    if "userComment" in c:
                        u = c["userComment"]
                        yield RawItem("google_play", "review", external_id=rid, text=u.get("text"),
                                      author=r.get("authorName"),
                                      published_at=parse_time((u.get("lastModified") or {}).get("seconds")),
                                      thread_external_id=rid, engagement={"star_rating": u.get("starRating")})
                    elif "developerComment" in c:
                        d = c["developerComment"]
                        yield RawItem("google_play", "reply", external_id=f"{rid}:developer_reply", text=d.get("text"),
                                      author="__owner__",
                                      published_at=parse_time((d.get("lastModified") or {}).get("seconds")),
                                      parent_external_id=rid, thread_external_id=rid)
            token = (data.get("tokenPagination") or {}).get("nextPageToken")
            if not guard.more(token):
                break
        ctx.gap("recent_reviews_only")
