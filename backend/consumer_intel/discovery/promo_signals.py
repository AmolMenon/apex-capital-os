"""Promotional-pattern signals for social evidence (Reddit first).

What this module does: it looks across a set of collected posts and comments for patterns that, in brand
diligence, are worth a human look before the evidence is relied on:

  * near_identical_text      two items whose wording is (almost) the same
  * repeated_phrasing        two items that share a distinctive run of four or more words
  * same_account_multiple    one account wrote several of the items
  * close_posting_times      one account posted in different threads within a short window
  * low_account_karma        the account's karma is below a threshold (only when the source reports it)

What it never does: it never decides that an account is paid, fake, a bot or affiliated with the brand.
Ordinary users cross-post questions, enthusiasts answer several threads, and new accounts are often real
people. The output is a list of observed patterns with the evidence behind each, plus an attention level
(none | note | review) that only says how much reviewer attention the item deserves. The words used for
signals and levels are fixed below and are checked by tests not to contain verdict terms.

Records carry an `author_key` (a pseudonym), never the handle; the thresholds are module constants so a
reviewer can see exactly what triggered a signal.
"""
from __future__ import annotations

import difflib
import itertools
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Optional

NEAR_IDENTICAL_RATIO = 0.90        # difflib ratio of the normalised token streams
PHRASE_WORDS = 4                   # shared run length for repeated_phrasing
PHRASE_MIN_DISTINCTIVE = 2         # words in that run that are neither stopwords nor generic
CLOSE_POSTING_SECONDS = 15 * 60    # same account, different threads, within this window
LOW_KARMA_THRESHOLD = 100          # only applied when the source reports karma

SIGNALS = ("near_identical_text", "repeated_phrasing", "same_account_multiple", "close_posting_times",
           "low_account_karma")
ATTENTION_LEVELS = ("none", "note", "review")
DISCLAIMER = ("These are observed patterns for human review. They are not a finding that any account is "
              "paid, fake, automated or connected to the brand.")

_STOP = set("""a an the and or but if of to in on at for with is are was were be been being it its it's this
that these those i i'd i'm i've me my you you're your yours they they're them their we our he she his her so as
by from not no don't doesn't do does did can can't just have has had there here what which who whom will would
could should about into over all any some more most than then also very too only one two get got out up""".split())
# Words that recur in ordinary consumer questions and product talk; a shared run made of these is not
# distinctive (e.g. "has anyone tried any", "good products available in").
_GENERIC = set("""anyone tried try trying used use using buy bought good great best products product please suggest
recommend need want looking know like really much many thing things people someone something brand brands
india available online order ordered""".split())

ACCOUNT_SIGNALS = ("same_account_multiple", "close_posting_times", "low_account_karma")
TEXT_SIGNALS = ("near_identical_text", "repeated_phrasing")


@dataclass
class SignalRecord:
    key: str                               # stable id within the collection (e.g. reddit:<id>)
    item_type: str                         # post | comment
    text: str
    title: Optional[str] = None
    author_key: Optional[str] = None       # pseudonym; None when the source has no author
    published_at: Optional[datetime] = None
    thread_key: Optional[str] = None       # Reddit thread id, so replies in one thread are not "different threads"
    community: Optional[str] = None
    author_karma: Optional[int] = None


@dataclass
class Signal:
    signal: str
    detail: dict
    related: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"signal": self.signal, "detail": self.detail, "related": sorted(self.related)}


def _tokens(r: SignalRecord) -> list[str]:
    return re.findall(r"[a-z0-9']+", f"{r.title or ''} {r.text or ''}".lower())


def _runs(tokens: list[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)}


def _distinctive(run: tuple[str, ...]) -> bool:
    return sum(w not in _STOP and w not in _GENERIC for w in run) >= PHRASE_MIN_DISTINCTIVE


def _merge_runs(runs: set[tuple[str, ...]], tokens: list[str]) -> list[str]:
    """Collapse overlapping shared runs into the longest phrases, in reading order of the first item."""
    if not runs:
        return []
    n = len(next(iter(runs)))
    starts = sorted(i for i in range(len(tokens) - n + 1) if tuple(tokens[i:i + n]) in runs)
    out, cur_s, cur_e = [], None, None
    for s in starts:
        if cur_s is not None and s <= cur_e:
            cur_e = s + n
        else:
            if cur_s is not None:
                out.append(" ".join(tokens[cur_s:cur_e]))
            cur_s, cur_e = s, s + n
    out.append(" ".join(tokens[cur_s:cur_e]))
    return out


def text_signals(records: list[SignalRecord]) -> list[Signal]:
    out = []
    toks = {r.key: _tokens(r) for r in records}
    for a, b in itertools.combinations(records, 2):
        ta, tb = toks[a.key], toks[b.key]
        if not ta or not tb:
            continue
        ratio = difflib.SequenceMatcher(None, ta, tb, autojunk=False).ratio()
        if ratio >= NEAR_IDENTICAL_RATIO:
            out.append(Signal("near_identical_text", {"similarity": round(ratio, 3),
                                                      "same_account": bool(a.author_key and a.author_key == b.author_key),
                                                      "different_threads": a.thread_key != b.thread_key},
                              [a.key, b.key]))
            continue
        shared = {g for g in _runs(ta, PHRASE_WORDS) & _runs(tb, PHRASE_WORDS) if _distinctive(g)}
        if shared:
            out.append(Signal("repeated_phrasing", {"phrases": _merge_runs(shared, ta),
                                                    "same_account": bool(a.author_key and a.author_key == b.author_key)},
                              [a.key, b.key]))
    return out


def account_signals(records: list[SignalRecord]) -> list[Signal]:
    out = []
    by_author: dict[str, list[SignalRecord]] = {}
    for r in records:
        if r.author_key:
            by_author.setdefault(r.author_key, []).append(r)
    for ak, rs in by_author.items():
        keys = [r.key for r in rs]
        if len(rs) >= 2:
            out.append(Signal("same_account_multiple", {
                "author_key": ak, "items": len(rs), "threads": len({r.thread_key for r in rs if r.thread_key}),
                "communities": sorted({r.community for r in rs if r.community})}, keys))
        dated = sorted((r for r in rs if r.published_at), key=lambda r: r.published_at)
        for x, y in itertools.combinations(dated, 2):
            if x.thread_key and x.thread_key == y.thread_key:
                continue                      # a back-and-forth in one thread is ordinary conversation
            gap = abs((y.published_at - x.published_at).total_seconds())
            if gap <= CLOSE_POSTING_SECONDS:
                out.append(Signal("close_posting_times", {
                    "author_key": ak, "seconds_apart": round(gap, 1),
                    "communities": sorted({c for c in (x.community, y.community) if c})}, [x.key, y.key]))
        karmas = [r.author_karma for r in rs if isinstance(r.author_karma, int)]
        if karmas and min(karmas) < LOW_KARMA_THRESHOLD:
            out.append(Signal("low_account_karma", {"author_key": ak, "karma": min(karmas),
                                                    "threshold": LOW_KARMA_THRESHOLD}, keys))
    return out


def assess(records: Iterable[SignalRecord], *, promotional_content: Optional[set[str]] = None) -> dict:
    """Signals per record and an attention level.

    `promotional_content` is the set of record keys whose own text recommends the brand or reports
    first-hand use (from evidence_categories). Attention is:
      review  the item itself pushes the brand AND it is backed by a pattern: an account-level signal, or
              wording shared with an item from a different account
      note    any other signal (e.g. someone cross-posting the same question, or a fan with several posts
              that do not push the brand)
      none    no signal
    """
    records = list(records)
    promotional_content = promotional_content or set()
    signals = text_signals(records) + account_signals(records)
    per: dict[str, list[dict]] = {r.key: [] for r in records}
    for s in signals:
        for k in s.related:
            per[k].append(s.as_dict())
    result = {}
    for r in records:
        names = {s["signal"] for s in per[r.key]}
        cross_account_text = any(s["signal"] in TEXT_SIGNALS and not s["detail"].get("same_account")
                                 for s in per[r.key])
        if r.key in promotional_content and (names & set(ACCOUNT_SIGNALS) or cross_account_text):
            level = "review"
        elif names:
            level = "note"
        else:
            level = "none"
        result[r.key] = {"attention": level, "signals": per[r.key]}
    return {"records": result, "signals": [s.as_dict() for s in signals], "disclaimer": DISCLAIMER,
            "thresholds": {"near_identical_ratio": NEAR_IDENTICAL_RATIO, "phrase_words": PHRASE_WORDS,
                           "phrase_min_distinctive": PHRASE_MIN_DISTINCTIVE,
                           "close_posting_seconds": CLOSE_POSTING_SECONDS, "low_karma_threshold": LOW_KARMA_THRESHOLD}}
