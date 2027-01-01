"""Pages whose player exists only once a browser has run them.

Nothing in the text of such a page says where its video is. A script puts the player together after the page has
loaded, often only when its play button is pressed, so no reading of the text finds it (see videocap.page_streams).
What finds it is what a visitor does: open the page in a browser, press play, and let the player ask for its video.

The browser is the one that videocap.verification opens for a site's check, in a profile of its own that is new each
time and removed after, but without a window. Every so often it is asked, over the same debugging connection, what is in
the page at that moment and in every page that it embeds: each video, how long it is and where it comes from, and the
playlists that were asked for. leads() then says what of all that is worth trying, the likeliest first, among the
advertisements and previews that such pages are full of. How the browser asked for each is kept as well, for the app to
ask in the same way: some sites serve a stream only to who asks for it just as their own player does.

A press of play is often taken by an advertisement first, which opens in a tab of its own and leaves the player as it
was. So such tabs are closed, and play is pressed again while nothing plays, a few times at most.

A site's check for a person is not passed here, nor pressed at: a page that shows one ends the look, and its owner can
pass it in a window (see videocap.verification). A site may also leave the page alone and put its check in the place of
what the player asks for once play is pressed, where nobody sees it: the player stays empty then. The browser tells of
such an answer, which ends the look as well. Nothing that a page has the browser download is kept.

Run by itself, as python -m videocap.browser_pages ADDRESS, it says what a look at that page shows. With --detail it
says also what was pressed and what the page was made of, to tell why no player came; with --window the browser has a
window, and play is pressed in it by whoever runs the command, for a page that a press from here brings no player of."""

from __future__ import annotations

import contextlib
import json
import math
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, NamedTuple, Optional
from urllib.parse import urldefrag, urlsplit

from videocap.sites import has_own_extractor, host_of, link_kind
from videocap.tooling import format_duration
from videocap.verification import (
    PROFILE_DIR_PREFIX,
    Browser,
    BrowserRequest,
    DevTools,
    DevToolsError,
    NoAnswer,
    SiteCookie,
    VerifiedSession,
    browser_proxy,
    close_browser,
    cookie_told,
    ended_soon,
    find_browser,
    free_port,
    launch,
    no_browser_reason,
    read_endpoint,
    remove_stale_profiles,
    unavailable_reason,
)


# How long one look may take, how often the browser is asked what is there, and how long it has to answer.
LOOK_SECONDS = 40.0
POLL_SECONDS = 0.5
ANSWER_SECONDS = 4.0
# The same for a page that is embedded, and for a press. What is not busy answers at once; an embedded page that does
# not is let be for a while, since a few advertisements whose scripts never end would take up all the time there is.
BRIEF_ANSWER_SECONDS = 1.0
BUSY_SECONDS = 6.0
# How long a page's server has to begin its answer, and how long the page may load before it is taken as it is: what
# holds one up is most often the server of an advertisement.
OPEN_SECONDS = 20.0
LOAD_SECONDS = 8.0
# How long after the page has loaded play is pressed, and then after each press that started nothing; and how often.
PRESS_AFTER_SECONDS = 1.0
PRESS_AGAIN_SECONDS = 2.5
PRESS_LIMIT = 6
# Once the page's video shows, what follows it is waited for: a stream's own playlist comes before those of its qualities.
SETTLE_SECONDS = 2.0
# When this many looks in a row showed nothing new, and found nothing to press, nothing more is waited for. They are
# counted, and not timed, since a machine that is busy with something else takes longer over each.
QUIET_LIMIT = 16
# How often a page that a press led away to another site is gone back to.
RETURN_LIMIT = 2
# How many pages are asked at a time.
DOCUMENT_LIMIT = 40
# A video this long is no advertisement and no preview. A shorter one may be what the page is for, and is tried last.
LONG_SECONDS = 60.0
# The room that a page gives its own player, and seldom an advertisement: those are 300 pixels wide, or low.
PLAYER_WIDTH, PLAYER_HEIGHT = 400, 220
LEAD_LIMIT = 3
# How long a window is left open for whoever presses play in it; how often they are led to a check that a site puts in
# the place of what its player asks for; and how often the site may ask there again before it is taken to accept nobody.
WINDOW_SECONDS = 180.0
GUIDE_LIMIT = 2
CHECK_LIMIT = 4
# How long a page has to ask for its stream once more, when it was not seen how its player did; and of how many requests
# it is remembered what went out before it is known what they were for.
ASK_SECONDS = 2.0
UNKNOWN_LIMIT = 200
# The site of Cloudflare's check itself, which is a page within the page that asks for a person. It is for them alone.
CHECK_HOST = "challenges.cloudflare.com"

EMPTY_PAGE = "about:blank"
# How the line begins that says what a look has found until then.
FOUND_SO_FAR = "  目前找到："
# On the browser's command line, over what launch tells it. A page that asks for the camera, or to send notifications,
# is refused without a word, and what is played is not heard.
HIDDEN_ARGUMENTS = (
    "--headless=new",
    "--window-size=1280,900",
    "--mute-audio",
    "--deny-permission-prompts",
    "--autoplay-policy=no-user-gesture-required",
    "--disable-background-networking",
    "--disable-component-update",
)
# The same for a browser that has a window. It is a person who uses it, and so it is one like any other of theirs.
WINDOW_ARGUMENTS = ("--window-size=1280,900",)
# What a browser calls itself when it runs without a window, and with one.
HIDDEN_NAME, WINDOW_NAME = "HeadlessChrome/", "Chrome/"

# A stream's playlist by its address, whose own name may be hidden in a query, or by the type it was answered with, which
# is all that tells one that a site gave another name. What is served from under a playlist's name is no playlist.
PLAYLIST_PATH_RE = re.compile(r"\.(?:m3u8|mpd)$", re.I)
PLAYLIST_ANYWHERE_RE = re.compile(r"\.(?:m3u8|mpd)(?![a-z0-9])", re.I)
SEGMENT_PATH_RE = re.compile(r"\.(?:ts|m4s|mp4|m4a|aac|vtt|key|jpe?g|png|webp|gif)$", re.I)
PLAYLIST_TYPE_RE = re.compile(r"mpegurl|dash\+xml", re.I)
# How a page asks for what may be its video, in the browser's words. A playlist is one however it is asked for.
VIDEO_REQUESTS = ("XHR", "Fetch", "Media")
# What is of one request alone, or of the connection that it goes over, among what a browser says as it asks. So is what
# begins as in OWN_BEGINNINGS: the last of them Kaspersky's antivirus has a page say to it, and takes out on the way.
OWN_HEADERS = frozenset(
    ("host", "connection", "content-length", "content-type", "accept-encoding", "cookie", "range", "cache-control", "pragma", "priority")
)
OWN_BEGINNINGS = (":", "if-", "x-kl-")

# Asked in a world of its own beside the page's scripts, which shares the page with them and none of what they changed.
# The first words tell the scripts apart to whoever reads the connection, as tests/fake_pages.py does.
VIDEOS_SCRIPT = r"""
  const videos = [];
  const search = root => {
    for (const element of root.querySelectorAll("*")) {
      if (element.localName === "video") videos.push(element);
      if (element.shadowRoot) search(element.shadowRoot);
    }
  };
  search(document);
"""
LOOK_SCRIPT = "/* look */ (() => {" + VIDEOS_SCRIPT + r"""
  const address = text => /^(?:https?|blob):/i.test(text) && text.length < 8192 ? text : "";
  // Only the first 250 requests are remembered otherwise, which a page full of advertisements soon comes to.
  performance.setResourceTimingBufferSize(5000);
  const asked = performance.getEntriesByType("resource").map(entry => [address(entry.name), entry.contentType || ""]);
  return JSON.stringify({
    address: location.href,
    title: document.title.slice(0, 300),
    embedded: window !== top,
    embedder: window === top ? "" : address(document.referrer),
    loaded: document.readyState !== "loading",
    width: innerWidth,
    height: innerHeight,
    checked: [...document.scripts].some(script => !script.src && script.text.includes("_cf_chl_opt")),
    videos: videos.slice(0, 40).map(video => {
      const box = video.getBoundingClientRect();
      return {
        source: address(video.currentSrc || video.src),
        seconds: video.duration === Infinity ? -1 : video.duration || 0,
        width: box.width,
        height: box.height,
        playing: !video.paused && !video.ended,
        looped: video.loop,
        muted: video.muted,
      };
    }),
    asked: asked.filter(([name, type]) => name && /m3u8|\.mpd|mpegurl|dash\+xml/i.test(name + " " + type)).slice(0, 60),
  });
})()"""
# What a press may be aimed at, for AIM_SCRIPT to choose and DESCRIBE_SCRIPT to tell of: the play button of the biggest
# player there is, or else the middle of that player. The button is one that says so in its name or its label, in the
# middle of a box with the size and the shape of a player: the page's other videos have play buttons too, on smaller
# pictures.
STAGE_SCRIPT = VIDEOS_SCRIPT + r"""
  const boxOf = element => {
    const box = element.getBoundingClientRect(), style = getComputedStyle(element);
    return box.width > 0 && box.height > 0 && style.visibility !== "hidden" && style.display !== "none" ? box : null;
  };
  const isStage = box => Boolean(box) && box.width >= 300 && box.height >= 168 && box.height <= innerHeight * 1.2
    && box.width / box.height > 0.5 && box.width / box.height < 3.2;
  const middle = box => [box.x + box.width / 2, box.y + box.height / 2];
  const saysPlay = element => /\bplay(?:back)?\b|播放|再生/i.test(
    [element.id, element.getAttribute("class"), element.getAttribute("aria-label"), element.getAttribute("title")]
      .join(" ").replace(/([a-z])([A-Z])/g, "$1 $2").replace(/[-_]+/g, " "));
  let best = null;
  const offer = (element, stage, worth) => {
    const box = boxOf(stage);
    if (isStage(box) && (!best || box.width * box.height * worth > best.score)) best = {element, stage, score: box.width * box.height * worth};
  };
  const buttons = "button,[class*=play i],[id*=play i],[aria-label*=play i],[title*=play i],[aria-label*='播放'],[title*='播放'],[aria-label*='再生']";
  for (const element of document.querySelectorAll(buttons)) {
    const box = boxOf(element);
    if (!box || !saysPlay(element)) continue;
    let stage = element;
    while (stage && !isStage(boxOf(stage))) stage = stage.parentElement;
    if (!stage) continue;
    const [x, y] = middle(box), [stageX, stageY] = middle(boxOf(stage)), room = boxOf(stage);
    if (Math.abs(x - stageX) < room.width / 4 && Math.abs(y - stageY) < room.height / 4) offer(element, stage, 1.2);
  }
  for (const element of document.querySelectorAll("video,iframe,object,embed"))
    if (!(element.localName === "video" && element.loop && element.muted)) offer(element, element, 1.1);
  for (const element of document.querySelectorAll("[class*=player i],[id*=player i],[class*=video i],[id*=video i],[class*=embed i],[id*=embed i]"))
    offer(element, element, 0.5);
  // What an element is, in a few words: what it is called, and how big.
  const label = element => {
    const box = element.getBoundingClientRect(), classes = [...(element.classList || [])].slice(0, 3).map(name => "." + name).join("");
    return (element.localName + (typeof element.id === "string" && element.id ? "#" + element.id : "") + classes + " " + Math.round(box.width) + "×" + Math.round(box.height)).slice(0, 120);
  };
"""
# Where to press. Told with it is whether a video plays there already, or how big the embedded page there is, which only
# the browser can look into; and what is there, and what is hit there, which is what covers it if that is another.
AIM_SCRIPT = "/* aim */ (() => {" + STAGE_SCRIPT + r"""
  if (!best) return "null";
  best.stage.scrollIntoView({block: "center", inline: "center", behavior: "instant"});
  const [x, y] = middle(best.element.getBoundingClientRect());
  const isThere = element => {
    const box = element.getBoundingClientRect();
    return box.left <= x && x <= box.right && box.top <= y && y <= box.bottom;
  };
  const playing = videos.some(video => !video.paused && !video.ended && !(video.loop && video.muted) && isThere(video));
  const frame = [...document.querySelectorAll("iframe")].find(isThere);
  const hit = document.elementFromPoint(x, y);
  return JSON.stringify({x, y, playing, frame: frame ? [frame.clientWidth, frame.clientHeight] : null, target: label(best.element), hit: hit ? label(hit) : ""});
})()"""
# What is at the place where the player should be, what else has the name of one, what covers the page, and what the page
# has asked for: for whoever wants to know why no player came.
DESCRIBE_SCRIPT = "/* describe */ (() => {" + STAGE_SCRIPT + r"""
  const isShown = element => {
    const style = getComputedStyle(element), box = element.getBoundingClientRect();
    return style.display !== "none" && style.visibility !== "hidden" && Number(style.opacity) > 0 && box.width > 0 && box.height > 0;
  };
  const textOf = element => (element.innerText || "").trim().replace(/\s+/g, " ").slice(0, 30);
  const stage = [], inStage = new Set();
  const add = (element, depth) => {
    if (stage.length >= 24 || depth > 3) return;
    inStage.add(element);
    stage.push({depth, what: label(element), shown: isShown(element), text: textOf(element)});
    for (const child of element.children) add(child, depth + 1);
  };
  if (best) add(best.stage, 0);
  const isPlayer = element => /^(?:iframe|video)$/.test(element.localName) || /(?<!dis)play/i.test(element.id + " " + element.getAttribute("class"));
  const others = [...document.querySelectorAll("iframe,video,[class*=play i],[id*=play i]")]
    .filter(element => !inStage.has(element) && isPlayer(element)).slice(0, 12).map(element => ({what: label(element), shown: isShown(element)}));
  const covers = [];
  for (const element of document.querySelectorAll("body *")) {
    if (covers.length >= 8) break;
    const style = getComputedStyle(element);
    if (style.position !== "fixed" && !(style.position === "absolute" && Number(style.zIndex) >= 1)) continue;
    const box = element.getBoundingClientRect();
    if (box.width * box.height >= innerWidth * innerHeight / 5 && isShown(element))
      covers.push({what: label(element), position: style.position, z: style.zIndex, text: textOf(element)});
  }
  const early = new Set(["fetch", "xmlhttprequest", "iframe", "video", "other"]);
  const named = entry => {
    try {
      const url = new URL(entry.name);
      if (!/^https?:$/.test(url.protocol)) return "";
      const path = url.pathname.length > 90 ? url.pathname.slice(0, 90) + "…" : url.pathname;
      return entry.initiatorType + " " + url.host + path + (entry.responseStatus >= 400 ? " → " + entry.responseStatus : "");
    } catch (error) { return ""; }
  };
  const asked = performance.getEntriesByType("resource");
  const requests = [...new Set([
    ...asked.filter(entry => early.has(entry.initiatorType)), ...asked.filter(entry => entry.initiatorType === "script"),
  ].map(named).filter(Boolean))].slice(0, 40);
  return JSON.stringify({width: innerWidth, height: innerHeight, webdriver: navigator.webdriver, stage, others, covers, requests});
})()"""

# Has the page that a player is in ask for its stream, as the player does. The answer is let go of as it begins: what is
# wanted is what the browser says as it asks, which it tells in full only of what it does ask for, and not of what it has
# kept from before. It is told the page's address, the stream's, and how to ask.
ASK_SCRIPT = "/* ask */ (([page, address, mode]) => {" + r"""
  if (location.href.split("#")[0] !== page) return "false";
  const enough = new AbortController();
  fetch(address, {mode, cache: "no-store", signal: enough.signal}).catch(() => {}).finally(() => enough.abort());
  setTimeout(() => enough.abort(), 5000);
  return "true";
})("""


@dataclass(frozen=True)
class Video:
    """A <video> in a page. `source` begins with blob: when a script feeds it a stream. `seconds` is 0 while nothing is
    known of its length, and endless for one that is live."""

    source: str
    seconds: float = 0.0
    width: float = 0.0
    height: float = 0.0
    playing: bool = False
    looped: bool = False
    muted: bool = False


@dataclass(frozen=True)
class Document:
    """A page that the browser had open, or one that it embedded. `embedder` is the page around it, as far as the
    browser told it: often no more than that page's site. `playlists` are in the order they were asked for."""

    address: str
    title: str = ""
    embedded: bool = False
    embedder: str = ""
    loaded: bool = True
    width: float = 0.0
    height: float = 0.0
    # Whether it is a site's check for a person in place of the page.
    checked: bool = False
    videos: tuple[Video, ...] = ()
    playlists: tuple[str, ...] = ()


@dataclass(frozen=True)
class Lead:
    """Something that a look showed to be worth trying: the address of a stream or a file that a player asked for, or,
    with `is_page`, of an embedded page that holds a player, to be read as any page. `document` is the page that a
    browser names as the Referer of a request for it. `seconds` is how long the video is, 0 when that is not known.
    `certain` says that it is as long and as big as the video that a page is for, so nothing better is waited for, and
    not that it is a page of a site that yt-dlp does not know, whose stream may show yet."""

    address: str
    document: str
    is_page: bool = False
    seconds: float = 0.0
    certain: bool = False


def is_web_address(address: str) -> bool:
    try:
        parts = urlsplit(address)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def same_site(one: str, other: str) -> bool:
    """Whether two addresses are of one site, as those of www. and play. under one name are. It goes by how the names
    look: what a site is named ends in two parts, or in three under a country's own .com.tw or .co.uk."""

    def name(address: str) -> list[str]:
        parts = host_of(address).split(".")
        return parts[-3:] if len(parts[-1]) == 2 and len(parts[-2:][0]) <= 3 else parts[-2:]

    return name(one) == name(other)


def is_playlist(address: str, content_type: str = "") -> bool:
    if not is_web_address(address):
        return False
    path = urlsplit(address).path
    if PLAYLIST_TYPE_RE.search(content_type) or PLAYLIST_PATH_RE.search(path):
        return True
    return bool(PLAYLIST_ANYWHERE_RE.search(address)) and not SEGMENT_PATH_RE.search(path)


# What a page is made of


def number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else 0.0


def read_document(told: Any, around: str = "") -> Optional[Document]:
    """What LOOK_SCRIPT told of one page. An embedded page without an address of its own, which a script wrote, counts
    as part of the one `around` it, whose address its requests name. None for a page that is neither, as an empty one."""
    if not isinstance(told, dict):
        return None
    address = str(told.get("address") or "")
    written = not is_web_address(address)
    if written and not around:
        return None
    videos = tuple(
        Video(
            str(video.get("source") or ""),
            math.inf if number(video.get("seconds")) < 0 else number(video.get("seconds")),
            number(video.get("width")),
            number(video.get("height")),
            *(bool(video.get(name)) for name in ("playing", "looped", "muted")),
        )
        for video in told.get("videos") or []
    )
    playlists = tuple(dict.fromkeys(name for name, kind in told.get("asked") or [] if is_playlist(name, kind)))
    width, height = number(told.get("width")), number(told.get("height"))
    if written:
        return Document(around, width=width, height=height, videos=videos, playlists=playlists)
    return Document(
        urldefrag(address).url,
        str(told.get("title") or ""),
        bool(told.get("embedded")),
        str(told.get("embedder") or ""),
        bool(told.get("loaded")),
        width,
        height,
        bool(told.get("checked")),
        videos,
        playlists,
    )


def joined(before: Document, now: Document) -> Document:
    """One page as two looks at it show it. What was there before is kept, since an advertisement's video gives its
    place to the page's own; of a video that was there both times, the length once known is, and its biggest size. One
    that had no source yet is not kept: it is the same one that has a source now, or it came to nothing."""
    videos = {video.source: video for video in before.videos if video.source}
    for video in now.videos:
        known = videos.get(video.source, video)
        # Longer is truer: a length is unknown at first, and that of a stream may grow as its playlist is read.
        seconds, width, height = (max(getattr(known, name), getattr(video, name)) for name in ("seconds", "width", "height"))
        videos[video.source] = replace(video, seconds=seconds, width=width, height=height, playing=known.playing or video.playing)
    return replace(
        now,
        title=now.title or before.title,
        embedded=before.embedded or now.embedded,
        embedder=now.embedder or before.embedder,
        width=max(before.width, now.width),
        height=max(before.height, now.height),
        checked=now.checked,
        videos=tuple(videos.values()),
        playlists=tuple(dict.fromkeys([*before.playlists, *now.playlists])),
    )


class Sight:
    """What one look at a page showed, gathered over the whole of it."""

    def __init__(self) -> None:
        self.documents: dict[str, Document] = {}
        self.presses = 0
        # What was answered with a check for a person, by its address, and how often play had been pressed by then.
        self.refused: dict[str, int] = {}
        # How the browser asked for the streams and the files among the leads, by their addresses, as far as it told.
        self.requests: dict[str, BrowserRequest] = {}

    def add(self, document: Document) -> None:
        before = self.documents.get(document.address)
        self.documents[document.address] = joined(before, document) if before else document

    def leads(self) -> list[Lead]:
        return leads(self.documents.values())

    def size(self) -> int:
        """How much there is of it, which grows with whatever is new."""
        return self.presses + sum(1 + document.loaded + len(document.videos) + len(document.playlists) for document in self.documents.values())

    def check(self) -> str:
        """The address of the page, or of the player it embeds, that asked for a person in its own place, or ""."""
        return next((document.address for document in self.documents.values() if document.checked and not is_small(document)), "")

    def refusal(self, pressed: bool = False) -> str:
        """The address of what the page, or a player that it embeds, asked its own site for and was answered with a check
        for a person, or "". With `pressed`, only what was asked for since play was pressed, which is the player's."""
        own = [document.address for document in self.documents.values() if not (document.embedded and is_small(document))]
        return next((address for address, presses in self.refused.items() if (presses or not pressed) and any(same_site(address, one) for one in own)), "")


# What of it is worth trying


def is_small(shown: Video | Document) -> bool:
    """Whether it has less room than a page gives its own player. Of what has no size, nothing is known."""
    return 0 < shown.width < PLAYER_WIDTH or 0 < shown.height < PLAYER_HEIGHT


def is_long(video: Video) -> bool:
    return LONG_SECONDS <= video.seconds < math.inf


def in_passing(video: Video, small_frame: bool = False) -> bool:
    """Whether a video is only there beside what the page is for: a preview or a moving background, short and played
    over and over without a sound; or an advertisement in less room than a player has, whether it is short, or live, or
    of a length that is not known, as that of a banner's is which nobody waits to see the end of. `small_frame` says
    that the page it is in is such a corner too, whatever room the video itself was seen to have."""
    if is_long(video):
        return False
    if is_small(video) or small_frame:
        return True
    return bool(video.seconds) and video.looped and video.muted and video.seconds < LONG_SECONDS


LONG, UNKNOWN, DOUBTFUL, SHORT = range(4)


def rank_of(video: Video) -> int:
    """A long video first, then one whose length is not known. Then a live one, or one in little room, which are more
    often advertisements than what a page is for; and a short one last."""
    if is_long(video):
        return DOUBTFUL if is_small(video) else LONG
    return UNKNOWN if not video.seconds else DOUBTFUL if video.seconds == math.inf else SHORT


# Of two that are as likely, which comes first.
KNOWN_PAGE, STREAM, FILE, PAGE = range(4)


def leads(documents: Iterable[Document]) -> list[Lead]:
    """What is worth trying of the pages that a look showed, the likeliest first, and no more than LEAD_LIMIT.

    The longest video comes first, by its stream or its file: that is what its player really asked for. The page that
    holds it comes after, unless yt-dlp has an extractor written for that page's site, which knows more than a playlist
    tells. A playlist that a page asked for after its first is most often that of one quality of the same stream, and
    comes last of all."""
    ranked: list[tuple[tuple[bool, int, int, float], Lead]] = []

    def offer(address: str, document: Document, main: Optional[Video], rank: int, order: int, later: bool = False) -> None:
        seconds, is_page = main.seconds if main else 0.0, order in (KNOWN_PAGE, PAGE)
        lead = Lead(address, document.embedder if is_page else document.address, is_page, seconds, rank == LONG and order != PAGE)
        ranked.append(((later, rank, order, -seconds), lead))

    for document in documents:
        small_frame = document.embedded and is_small(document)
        players = sorted((video for video in document.videos if not in_passing(video, small_frame)), key=lambda video: (rank_of(video), -video.seconds))
        if small_frame and document.videos and not players:
            # An advertisement's own page, and so its stream too.
            continue
        main = players[0] if players else None
        rank = rank_of(main) if main else UNKNOWN
        if small_frame:
            rank = max(rank, DOUBTFUL)
        # A video whose source is a playlist names the stream's own; one that a script feeds has none to name.
        streams = dict.fromkeys([*(video.source for video in players if is_playlist(video.source)), *document.playlists])
        for index, address in enumerate(streams):
            # What is short beside a stream may be an advertisement that plays before it, and says nothing of its length.
            offer(address, document, main, UNKNOWN if rank == SHORT else rank, STREAM, later=index > 0)
        for video in players:
            if is_web_address(video.source) and video.source not in streams:
                offer(video.source, document, video, rank_of(video), FILE)
        known = document.width >= PLAYER_WIDTH / 2 and has_own_extractor(document.address)
        if document.embedded and (known or streams or players):
            offer(document.address, document, main, rank, KNOWN_PAGE if known else PAGE)
    found: dict[str, Lead] = {}
    for _, lead in sorted(ranked, key=lambda pair: pair[0]):
        found.setdefault(lead.address, lead)
    return list(found.values())[:LEAD_LIMIT]


# How the browser asked for it


class Asked(NamedTuple):
    """What the browser tells of a request as a page makes it: not all of what then goes out, which it tells apart."""

    address: str
    document: str
    headers: dict[str, Any]


def request_told(asked: Asked, went_out: Optional[dict[str, Any]]) -> BrowserRequest:
    """A request, by what the browser told of it: all of what went out, or else what the page had it say, with what it adds
    to that itself. A header that it tells of as empty, as the Referer is of a page that names none, is not sent."""
    said = dict((went_out or {}).get("headers") or {"Accept": "*/*", **asked.headers})
    page, target = urlsplit(asked.document), urlsplit(asked.address)
    if not went_out and page.netloc and (page.scheme, page.netloc) != (target.scheme, target.netloc):
        said["Origin"] = f"{page.scheme}://{page.netloc}"
    headers = tuple((name, str(value)) for name, value in said.items() if value and name.lower() not in OWN_HEADERS and not name.lower().startswith(OWN_BEGINNINGS))
    # Those that it kept back, as another site's, are told of too.
    cookies = tuple(cookie_told(each["cookie"]) for each in (went_out or {}).get("associatedCookies") or [] if not each.get("blockedReasons"))
    return BrowserRequest(headers, cookies)


# The browser


class OpenPage:
    """The one page that a browser is used for, asked over the browser's debugging connection."""

    def __init__(self, devtools: DevTools) -> None:
        self.devtools = devtools
        devtools.heard = []
        pages = [str(info["targetId"]) for info in self.targets() if info.get("type") == "page"]
        # A browser that is asked before it has opened its own page is told to open one.
        self.target = pages[0] if pages else str(devtools.call("Target.createTarget", {"url": EMPTY_PAGE})["targetId"])
        # The debugging session of each page that was asked something, by the browser's name for the page.
        self.sessions: dict[str, str] = {}
        # Until when each embedded page that did not answer is let be.
        self.busy: dict[str, float] = {}
        # Where play was pressed last, and what was there.
        self.aimed: dict[str, Any] = {}
        # What the browser told of errors in the page.
        self.errors: list[dict[str, Any]] = []
        # The requests for what may be a video, by the browser's number for each, and what went out for each number, which
        # it may tell first. One that is sent on to another address is told of once more under its number.
        self.asked: dict[str, list[Asked]] = {}
        self.went_out: dict[str, list[dict[str, Any]]] = {}
        # A page may start a download by itself, and so may the advertisement that takes a press of play.
        devtools.call("Browser.setDownloadBehavior", {"behavior": "deny"})
        # The browser takes an answer to a page's dialog only from who asked to be told of what goes on in the page.
        devtools.call("Page.enable", {}, self.session(self.target))
        # From the start: a page may clear its console, which is where the browser keeps its errors.
        devtools.call("Log.enable", {}, self.session(self.target))

    def targets(self) -> list[dict[str, Any]]:
        return list(self.devtools.call("Target.getTargets").get("targetInfos", []))

    def address(self) -> str:
        """Where the page is. The browser itself says so, and so of a page too that it could not open, or whose scripts
        leave it no time to answer."""
        return next((str(info.get("url") or "") for info in self.targets() if info.get("targetId") == self.target), "")

    def session(self, target: str) -> str:
        if target not in self.sessions:
            self.sessions[target] = str(self.devtools.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"])
            # From then on the browser tells what the page asks for, and how that is answered: see hear. The page itself is
            # asked this as the browser starts, when a machine that is busy with something else takes its time.
            self.devtools.call("Network.enable", {}, self.sessions[target], OPEN_SECONDS if target == self.target else BRIEF_ANSWER_SECONDS)
        return self.sessions[target]

    def open(self, url: str, passed: Optional[VerifiedSession] = None) -> None:
        if passed:
            self.devtools.call("Storage.setCookies", {"cookies": [cookie_told_to_a_browser(cookie) for cookie in passed.live_cookies()]})
        answer = self.devtools.call("Page.navigate", {"url": url}, self.session(self.target), OPEN_SECONDS)
        if answer.get("errorText"):
            raise DevToolsError(f"網頁打不開（{answer['errorText']}）")

    def answer_dialog(self) -> bool:
        """Says yes to a dialog of the page, if it has one open, which holds the page until somebody does: to having read
        it, to being of age, to leaving. Returns whether there was one."""
        try:
            self.devtools.call("Page.handleJavaScriptDialog", {"accept": True}, self.session(self.target))
        except DevToolsError:
            return False
        return True

    def close_others(self) -> list[str]:
        """Closes what a press opened beside the page, and brings the page back: one behind another is not pressed.
        Returns the addresses of what it closed."""
        others = [info for info in self.targets() if info.get("type") == "page" and info.get("targetId") != self.target]
        for info in others:
            with contextlib.suppress(DevToolsError):
                self.devtools.call("Target.closeTarget", {"targetId": str(info["targetId"])})
        if others:
            self.devtools.call("Page.bringToFront", {}, self.session(self.target))
        return [str(info.get("url") or "") for info in others]

    def hear(self) -> tuple[list[str], list[bool]]:
        """Goes through what the browser has told of its own accord since the last time: returns the addresses that were
        answered with a check for a person in place of what the page asked for; and how the page itself was answered,
        each time that it was: with a check, which is there for everybody to see, or not. The errors it told of are kept
        for troubles."""
        heard, self.devtools.heard = self.devtools.heard or [], []
        refused: list[str] = []
        checks: list[bool] = []
        for event in heard:
            given, method = event.get("params") or {}, event.get("method")
            if method == "Network.requestWillBeSent":
                self.note_request(given)
                continue
            if method == "Network.requestWillBeSentExtraInfo":
                self.went_out.setdefault(str(given.get("requestId")), []).append(given)
                continue
            if method != "Network.responseReceived":
                self.errors.append(event)
                continue
            checked = is_check(given["response"].get("headers") or {})
            if given.get("type") == "Document" and given.get("frameId") == self.target:
                checks.append(checked)
            elif checked:
                refused.append(str(given["response"].get("url") or ""))
        self.errors = [event for event in self.errors if event.get("method") in ERROR_EVENTS][-ERROR_LIMIT:]
        for number in [number for number in self.went_out if number not in self.asked][:-UNKNOWN_LIMIT]:
            del self.went_out[number]
        return refused, checks

    def note_request(self, given: dict[str, Any]) -> None:
        """Remembers a request for what may be a video. One by which the browser first asks whether the page may ask is no
        such request, though it is for the same address."""
        request, number = given.get("request") or {}, str(given.get("requestId"))
        address = str(request.get("url") or "")
        if number in self.asked or (request.get("method") == "GET" and (given.get("type") in VIDEO_REQUESTS or is_playlist(address))):
            self.asked.setdefault(number, []).append(Asked(address, str(given.get("documentURL") or ""), request.get("headers") or {}))

    def request_for(self, address: str, partly: bool = False) -> Optional[BrowserRequest]:
        """How the browser asked for this address, the last time that it told of, or None. Of what it answers by itself,
        from what it has kept or by a script of the site's, it tells only `partly`: what the page had it say."""
        wanted = urldefrag(address).url
        for number, askings in reversed(self.asked.items()):
            went_out = self.went_out.get(number, [])
            for index, asked in enumerate(askings):
                if asked.address == wanted and (partly or index < len(went_out)):
                    return request_told(asked, went_out[index] if index < len(went_out) else None)
        return None

    def learn_requests(self, sight: Sight) -> None:
        """Has the page of each player whose request for its stream was not seen ask for it once more. The browser tells of
        an embedded page's requests only since it was first asked about that page, and one of another site may have asked
        for its stream by then."""
        for lead in sight.leads():
            if lead.is_page or self.request_for(lead.address):
                continue
            holder = sight.documents.get(lead.document)
            # What a <video> itself asks for is asked for in another way than what a script does.
            of_a_video = holder is not None and any(video.source == lead.address for video in holder.videos)
            script = ASK_SCRIPT + json.dumps([lead.document, lead.address, "no-cors" if of_a_video else "cors"]) + ")"
            for target in [self.target, *self.embedded()]:
                # One that did not answer just now holds no player that plays.
                if self.busy.get(target, 0.0) > time.monotonic():
                    continue
                with contextlib.suppress(DevToolsError, KeyError, TypeError, ValueError):
                    if any(self.ask(target, script)):
                        break
            until = time.monotonic() + ASK_SECONDS
            while self.request_for(lead.address) is None and time.monotonic() < until:
                time.sleep(POLL_SECONDS / 5)
                self.targets()
                self.hear()

    def ask(self, target: str, script: str) -> Iterator[Any]:
        """What the script tells in each page of this target, the target's own page first. An embedded page of another
        site is a target of its own to the browser, and one of the same site is not."""
        session, limit = self.session(target), ANSWER_SECONDS if target == self.target else BRIEF_ANSWER_SECONDS
        waiting = [self.devtools.call("Page.getFrameTree", {}, session, limit)["frameTree"]]
        while waiting:
            tree = waiting.pop(0)
            waiting += tree.get("childFrames") or []
            world = self.devtools.call("Page.createIsolatedWorld", {"frameId": tree["frame"]["id"], "worldName": "videocap"}, session, limit)
            asked = {"expression": script, "contextId": world["executionContextId"], "returnByValue": True}
            answer = self.devtools.call("Runtime.evaluate", asked, session, limit)
            yield json.loads(answer["result"].get("value") or "null")

    def embedded(self) -> list[str]:
        """The embedded pages of other sites, without that of a check, which is for a person alone."""
        return [str(info["targetId"]) for info in self.targets() if info.get("type") == "iframe" and host_of(str(info.get("url") or "")) != CHECK_HOST]

    def documents(self, until: float = math.inf) -> list[Document]:
        """The page as it is now, and then what it embeds. Empty when the page itself could not be asked, as between
        two pages. An embedded page that goes away while it is asked, or whose scripts leave it no time to answer, is
        passed over, and so are those that `until` leaves no time for."""
        found: list[Document] = []
        for target in [self.target, *self.embedded()]:
            if not self.busy.get(target, 0.0) <= time.monotonic() < until:
                continue
            around = ""
            try:
                for told in self.ask(target, LOOK_SCRIPT):
                    document = read_document(told, around)
                    if document:
                        around = around or document.address
                        found.append(document)
                    if len(found) >= DOCUMENT_LIMIT:
                        return found
            except NoAnswer:
                if target != self.target:
                    self.busy[target] = time.monotonic() + BUSY_SECONDS
            except (DevToolsError, KeyError, TypeError, ValueError):
                # It went elsewhere just then. The browser may take it for another page now, to be attached to anew; not
                # so the page itself, whose session is also the one that answers its dialogs.
                if target != self.target:
                    self.sessions.pop(target, None)
            if not found:
                return []
        return found

    def press_play(self, embedded: Iterable[Document]) -> bool:
        """Presses where the page has its play button, with the mouse and not by a script, which a browser would not
        take for a visitor's press. Returns whether it did: there may be nothing to press, and where a video plays
        already, in the page itself or in one that is `embedded` in it, another press would only stop it. It is a press
        too when the page does not say that it had it, as one that opens a dialog does not, or has much to do then."""
        aim = next(self.ask(self.target, AIM_SCRIPT), None)
        if not aim or aim["playing"] or (aim["frame"] and plays_in_a_frame(embedded, *aim["frame"])):
            return False
        self.aimed = aim
        for kind, held in (("mouseMoved", "none"), ("mousePressed", "left"), ("mouseReleased", "left")):
            event = {"type": kind, "x": aim["x"], "y": aim["y"], "button": held, "clickCount": int(held != "none")}
            with contextlib.suppress(NoAnswer):
                self.devtools.call("Input.dispatchMouseEvent", event, self.session(self.target), BRIEF_ANSWER_SECONDS)
        return True

    def describe(self) -> list[str]:
        """What the page is made of where its player should be, what covers it, and what it has asked for, as lines to
        read: for whoever wants to know why no player came."""
        return told_of_page(next(self.ask(self.target, DESCRIBE_SCRIPT), None))

    def troubles(self) -> list[str]:
        """What went wrong in the page until now, as lines to read. What its scripts did wrong the browser has kept
        account of, and tells as it is asked to begin telling: not before, since a page can notice that it was asked."""
        self.devtools.call("Runtime.enable", {}, self.session(self.target))
        self.hear()
        return told_of_troubles(self.errors)


# What a browser tells of errors in a page, and how much of that is kept.
ERROR_EVENTS = ("Runtime.exceptionThrown", "Runtime.consoleAPICalled", "Log.entryAdded")
ERROR_LIMIT = 200


def is_check(headers: dict[str, Any]) -> bool:
    """Whether an answer is Cloudflare's check for a person, and not what was asked for, by what it says of itself."""
    return any(name.lower() == "cf-mitigated" and "challenge" in str(value).lower() for name, value in headers.items())


def plays_in_a_frame(embedded: Iterable[Document], width: float, height: float) -> bool:
    """Whether a video plays in the embedded page that is this big. The size is what tells which one it is to the page
    around it: its address may be another by now than the one it was embedded by."""
    return any(
        abs(document.width - width) < 2 and abs(document.height - height) < 2
        and any(video.playing and not (video.looped and video.muted) for video in document.videos)
        for document in embedded
    )


def cookie_told_to_a_browser(cookie: SiteCookie) -> dict[str, Any]:
    """A cookie as the browser is given it. One for its own host alone is given by an address and no domain, which would
    make it one for the subdomains too."""
    told: dict[str, Any] = {"name": cookie.name, "value": cookie.value, "path": cookie.path or "/", "secure": cookie.secure, "httpOnly": cookie.http_only}
    if cookie.expires is not None:
        told["expires"] = cookie.expires
    if cookie.domain.startswith("."):
        told["domain"] = cookie.domain
    else:
        told["url"] = f"{'https' if cookie.secure else 'http'}://{cookie.domain}{told['path']}"
    return told


def printable(value: Any) -> str:
    """Text that a page gave, for the terminal of whoever reads it: without what a terminal would take for a command.
    Nothing, where it gave none."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", "" if value is None else str(value)).strip()


def told_of_page(told: Any) -> list[str]:
    """What DESCRIBE_SCRIPT told, as lines to read. Nothing when it told nothing."""
    if not isinstance(told, dict):
        return []
    covers = [cover for cover in told.get("covers") or [] if isinstance(cover, dict)]
    stage, others = ([row for row in told.get(name) or [] if isinstance(row, dict)] for name in ("stage", "others"))
    requests = [printable(name) for name in told.get("requests") or []]
    lines = [f"瀏覽器的畫面 {number(told.get('width')):.0f}×{number(told.get('height')):.0f}，navigator.webdriver：{'true' if told.get('webdriver') else 'false'}"]
    lines.append("蓋在網頁上的東西（固定或浮在上面，佔畫面五分之一以上）：" + ("" if covers else "沒有"))
    for cover in covers:
        lines.append(f"  {printable(cover.get('what'))}，{printable(cover.get('position'))}，z-index {printable(cover.get('z'))}，文字「{printable(cover.get('text'))}」")
    lines.append("選來按的播放器，裡面有：" + ("" if stage else "找不到像播放器的東西"))
    for row in stage:
        text = printable(row.get("text"))
        lines.append("  " * (1 + min(int(number(row.get("depth"))), 4)) + printable(row.get("what")) + ("" if row.get("shown") else "（看不到）") + (f"，文字「{text}」" if text else ""))
    lines.append("沒有選的，名稱像播放器的東西和內嵌網頁：" + ("" if others else "沒有"))
    lines += [f"  {printable(row.get('what'))}" + ("" if row.get("shown") else "（看不到）") for row in others]
    lines.append("網頁要過的東西（只列路徑，沒有圖片和樣式表）：" + ("" if requests else "沒有"))
    lines += [f"  {name}" for name in requests]
    return lines


def happened(event: dict[str, Any]) -> float:
    """When it was, by what the browser told of it."""
    given = event.get("params") or {}
    return number(given.get("timestamp") or (given.get("entry") or {}).get("timestamp"))


def told_of_troubles(heard: Iterable[dict[str, Any]]) -> list[str]:
    """The errors among what a browser told, as lines to read: those of the page's scripts, and what it asked for and was
    refused. The last of them, which are those that followed a press, each once."""
    lines: list[str] = []
    for event in sorted(heard, key=happened):
        kind, params = event.get("method"), event.get("params") or {}
        what: Any = None
        where = ""
        if kind == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            what, where = (details.get("exception") or {}).get("description") or details.get("text"), str(details.get("url") or "")
        elif kind == "Runtime.consoleAPICalled" and params.get("type") == "error":
            what = " ".join(printable(argument.get("value") or argument.get("description")) for argument in params.get("args") or [])
        elif kind == "Log.entryAdded" and (params.get("entry") or {}).get("level") == "error":
            what, where = params["entry"].get("text"), str(params["entry"].get("url") or "")
        # The first line of it, for what follows is where in the script it was; and no key of an address that it names.
        text = re.sub(r"\?[^\s'\"<>()]+", "?…", printable((str(what or "").strip().splitlines() or [""])[0]))[:200]
        if text:
            lines.append(f"  {text}" + (f"（{shown_address(where)}）" if where else ""))
    return list(dict.fromkeys(lines))[-15:] or ["  沒有"]


def pressed(count: int, aim: dict[str, Any]) -> str:
    return (
        f"  第 {count} 次按下播放：位置 ({number(aim.get('x')):.0f}, {number(aim.get('y')):.0f})，"
        f"選中 {printable(aim.get('target')) or '（不明）'}，那一點上是 {printable(aim.get('hit')) or '（不明）'}"
    )


@contextlib.contextmanager
def opened_browser(browser: Browser, agent: str = "", proxy: str = "", window: bool = False) -> Iterator[tuple[subprocess.Popen[Any], DevTools]]:
    """The browser at an empty page of a new profile, for as long as the block runs: without a window, or with one."""
    profile = Path(tempfile.mkdtemp(prefix=PROFILE_DIR_PREFIX))
    process: Optional[subprocess.Popen[Any]] = None
    devtools: Optional[DevTools] = None
    try:
        arguments = [*(WINDOW_ARGUMENTS if window else HIDDEN_ARGUMENTS), *([f"--user-agent={agent}"] if agent else [])]
        # What presses play by itself is a program, and the browser may say so; a person at a window is none.
        port = free_port() if window else 0
        process = launch(browser, EMPTY_PAGE, profile, browser_proxy(proxy), arguments, port)
        devtools = DevTools(read_endpoint(profile, process, port=port), ANSWER_SECONDS)
        yield process, devtools
    finally:
        close_browser(process, devtools, profile)


_agents: dict[tuple[str, float], str] = {}
# One look at a time: each has a browser of its own, and two players at once are more than some machines can show.
_looking = threading.Lock()


def window_agent(browser: Browser) -> str:
    """The User-Agent that this browser sends when it has a window. Without one it names itself otherwise, and only its
    command line changes that for all it asks for, those of embedded pages included. So it is asked once how it names
    itself, and again after it was updated."""
    try:
        key = (str(browser.path), browser.path.stat().st_mtime)
    except OSError:
        key = (str(browser.path), 0.0)
    if key not in _agents:
        with opened_browser(browser) as (_, devtools):
            _agents[key] = str(devtools.call("Browser.getVersion").get("userAgent", "")).replace(HIDDEN_NAME, WINDOW_NAME)
    return _agents[key]


def may_be_looked_at(url: str) -> bool:
    """Not YouTube, which the app has other ways with, nor a service whose every video is encrypted. Asking this also
    has yt-dlp's list of sites loaded, which takes a moment, before a browser opens and its time runs."""
    return link_kind(url) not in ("youtube", "protected")


def never() -> bool:
    return False


def look(
    url: str,
    browser: Browser,
    passed: Optional[VerifiedSession] = None,
    proxy: str = "",
    should_stop: Callable[[], bool] = never,
    say: Optional[Callable[[str], None]] = None,
    detail: bool = False,
    window: bool = False,
) -> Sight:
    """Opens the page in the browser, presses play, and returns what showed: once the page's own video did, or when the
    time is up, the job was stopped, or the page turned out to be a site's check for a person. `passed` is what a
    browser was given by a site whose check its owner passed, which this one then has too. `say` is told what goes on,
    for whoever wants to know why a look came to what it did, and with `detail` also what the page was made of before the
    first press and at the end. With a `window` the browser has one, and whoever is at it presses play.

    Raises DevToolsError when the browser does not start or goes away, which a window may do at its owner's wish, and
    when it cannot open the page, and ValueError for an address that is not to be opened: see may_be_looked_at."""
    from websockets.exceptions import WebSocketException

    if not is_web_address(url) or not may_be_looked_at(url):
        raise ValueError("not a page to look at in a browser")
    sight = Sight()
    while not _looking.acquire(timeout=POLL_SECONDS):
        if should_stop():
            return sight
    try:
        remove_stale_profiles()
        if should_stop():
            return sight
        agent = "" if window else passed.user_agent if passed and passed.user_agent else window_agent(browser)
        with opened_browser(browser, agent, proxy, window) as (process, devtools):
            page = OpenPage(devtools)
            page.open(url, passed)
            try:
                watch(page, sight, process, should_stop, say, detail, window)
                if not should_stop():
                    # What was found is worth having without it.
                    with contextlib.suppress(DevToolsError):
                        page.learn_requests(sight)
                if say and detail:
                    snapshot(say, "最後，網頁的樣子", page.describe)
                    snapshot(say, "網頁自己的錯誤訊息", page.troubles)
            except (DevToolsError, WebSocketException, OSError):
                # A window is closed by whoever has it, whenever they like, and what was seen till then is the look.
                if not (window and ended_soon(process)):
                    raise
            streams = [lead.address for lead in sight.leads() if not lead.is_page]
            told = {address: page.request_for(address) or page.request_for(address, partly=True) for address in streams}
            sight.requests = {address: request for address, request in told.items() if request}
    except (WebSocketException, OSError) as error:
        raise DevToolsError(f"瀏覽器沒有開起來，或中途關閉了（{error}）") from error
    finally:
        _looking.release()
    return sight


def watch(
    page: OpenPage,
    sight: Sight,
    process: subprocess.Popen[Any],
    should_stop: Callable[[], bool],
    say: Optional[Callable[[str], None]] = None,
    detail: bool = False,
    window: bool = False,
) -> None:
    """Looks at the page again and again, and presses play when that is called for, until there is nothing to wait for.
    In a `window` play is pressed by whoever is at it, and not here, nor is a dialog answered: what is waited for is a
    person, who may take minutes, and a window that is closed ends the look. It is for them too to pass a check that the
    site puts in the place of what its player asks for: they are led to it, and back. For the others, see look."""
    opened = time.monotonic()
    ends = opened + (WINDOW_SECONDS if window else LOOK_SECONDS)
    home = ""
    listed: list[str] = []
    returns = size = quiet = guided = 0
    press_at = certain_since = refused_since = math.inf
    told_first = False
    while time.monotonic() < ends and not should_stop():
        if process.poll() is not None:
            if window:
                return
            raise DevToolsError("瀏覽器中途關閉了")
        if not window and page.answer_dialog() and say:
            say("  網頁跳出了一個對話框，已經按了確定。")
        closed = page.close_others()
        if closed and say:
            say(f"  關掉了 {len(closed)} 個彈出的分頁：" + "、".join(shown_address(each) for each in closed))
        # What a page that was closed had embedded is still listed for a moment, and is no part of this one.
        documents = [] if closed else page.documents(ends)
        address = page.address()
        if documents and not same_site(documents[0].address, address):
            # The page is between two others, and what was asked is the one that it leaves.
            documents = []
        if not sight.presses:
            # Wherever the page goes by itself is the page that was asked for.
            home = address
        if not same_site(address, home):
            # An advertisement took the page's own place, and nothing in it is the page's.
            if returns == RETURN_LIMIT:
                return
            returns += 1
            if say:
                say(f"  網頁被帶到別處（{shown_address(address)}），回到原本的網頁。")
            with contextlib.suppress(DevToolsError):
                page.open(home)
            opened, press_at, documents = time.monotonic(), math.inf, []
        for document in documents:
            sight.add(document)
        if say:
            found = [lead.address for lead in sight.leads()]
            if found and found != listed:
                say(FOUND_SO_FAR + "；".join(shown_address(each) for each in found))
            listed = found
        for refused in page.hear()[0]:
            sight.refused.setdefault(refused, sight.presses)
        if sight.check() and not window:
            return
        if window and sight.refusal() and not sight.leads() and guided <= GUIDE_LIMIT:
            guided += 1
            if guided > GUIDE_LIMIT:
                if say:
                    say("  通過驗證之後，播放還是被拒絕。")
                continue
            if say:
                say(f"  網站在播放時要求真人驗證（{shown_address(sight.refusal())}）。視窗會帶你到驗證頁，請自己通過，之後會自動回到原本的網頁。")
            endless = led_to_a_check(page, sight.refusal(), process, should_stop)
            with contextlib.suppress(DevToolsError):
                page.open(home)
            if say:
                say("  網站一直重複要求驗證，沒有放行，所以回到原本的網頁，不再帶你過去。" if endless else "  回到原本的網頁了，請再按一次播放。")
            if endless:
                guided = GUIDE_LIMIT + 1
            else:
                sight.refused.clear()
            ends = time.monotonic() + WINDOW_SECONDS
            continue
        now = time.monotonic()
        ready = bool(documents) and (documents[0].loaded or now - opened >= LOAD_SECONDS)
        quiet = quiet + ready if sight.size() == size else 0
        size = sight.size()
        if any(lead.certain for lead in sight.leads()):
            certain_since = min(certain_since, now)
            if now - certain_since >= SETTLE_SECONDS:
                return
        elif sight.refusal(pressed=True) and not sight.leads():
            # A player that was refused what it plays stays empty, however often play is pressed.
            refused_since = min(refused_since, now)
            if now - refused_since >= SETTLE_SECONDS:
                return
        elif quiet >= QUIET_LIMIT and not window:
            return
        elif ready and not window and press_at == math.inf:
            press_at = now + PRESS_AFTER_SECONDS
        elif ready and now >= press_at and sight.presses < PRESS_LIMIT:
            # It may go elsewhere just then, or be too busy to say where its play button is.
            with contextlib.suppress(DevToolsError):
                if say and detail and not told_first:
                    told_first = True
                    snapshot(say, "按第一下之前，網頁的樣子", page.describe)
                if page.press_play(documents[1:]):
                    sight.presses += 1
                    if say:
                        say(pressed(sight.presses, page.aimed))
            press_at = now + PRESS_AGAIN_SECONDS
        time.sleep(POLL_SECONDS)


def led_to_a_check(page: OpenPage, address: str, process: subprocess.Popen[Any], should_stop: Callable[[], bool]) -> bool:
    """Opens this address, where the site shows its check for a person, for whoever is at the window to pass it. Returns
    once the site answers with something else, which is how one that is passed ends, or when they give up; and whether it
    was the site that would not have it end."""
    asked = 0
    page.hear()
    with contextlib.suppress(DevToolsError):
        page.open(address)
        until = time.monotonic() + WINDOW_SECONDS
        while time.monotonic() < until and process.poll() is None and not should_stop():
            page.targets()
            checks = page.hear()[1]
            asked += checks.count(True)
            if False in checks or asked > CHECK_LIMIT:
                return asked > CHECK_LIMIT
            time.sleep(POLL_SECONDS)
    return False


def snapshot(say: Callable[[str], None], title: str, tell: Callable[[], list[str]]) -> None:
    """Has a part of the account of a look told, as far as the page can be asked for it."""
    say(f"── {title} ──")
    try:
        lines = tell()
    except Exception:
        # The account of a look is no reason to lose the look.
        lines = []
    for line in lines or ["（網頁這時沒有回答）"]:
        say(line)


# Run by itself


OPTIONS = ("--detail", "--window")
USAGE = (
    "用法：python -m videocap.browser_pages 網頁的網址（http:// 或 https:// 開頭，前後加上雙引號） [--detail] [--window]\n"
    "  --detail  多說明每一次按在哪裡，按之前和結束時網頁的樣子，以及網頁自己的錯誤訊息\n"
    "  --window  開一個真的視窗，由你自己按下播放；這裡不按，只看，彈出的廣告分頁會自動關掉。\n"
    "            網站在播放時要求真人驗證的話，會帶你到驗證頁，由你自己通過"
)


def shown_address(address: str) -> str:
    """An address without what follows its path, which is often the key that lets whoever has it to the stream."""
    try:
        parts = urlsplit(address)
    except ValueError:
        return "（網址看不懂）"
    if not parts.netloc:
        return printable(address.partition("?")[0].partition("#")[0]) or "（沒有網址）"
    return printable(f"{parts.scheme}://{parts.netloc}{parts.path}") + ("?…" if parts.query else "")


def shown_length(seconds: float) -> str:
    return "長度不明" if not seconds else "直播" if seconds == math.inf else format_duration(seconds)


def described(sight: Sight, window: bool = False) -> str:
    """What a look showed, for whoever asked for it to read, and to hand on when the video is not in it."""
    check, found = sight.check(), sight.leads()
    lines = [] if window else [f"按了 {sight.presses} 次播放。"]
    if check:
        lines.append(f"{host_of(check)} 要求真人驗證，所以看到這裡就停了，沒有再按。")
    elif sight.refusal() and not found:
        lines.append(f"{host_of(sight.refusal())} 在播放時要求真人驗證，所以播放器是空的。（{shown_address(sight.refusal())}）")
    lines.append("找到這些，最可能的在前面：" if found else "沒有找到影片。")
    lines += [f"  {'內嵌網頁' if lead.is_page else '串流或檔案'}（{shown_length(lead.seconds)}）{shown_address(lead.address)}" for lead in found]
    lines.append("看過的網頁：")
    for document in sight.documents.values():
        videos = "、".join(shown_length(video.seconds) for video in document.videos) or "無"
        lines.append(f"  {document.width:.0f}×{document.height:.0f}，影片：{videos}，串流清單：{len(document.playlists)} 個　{shown_address(document.address)}")
    return "\n".join(lines)


def main(arguments: Sequence[str]) -> int:
    options = [argument for argument in arguments if argument.startswith("--")]
    addresses = [argument for argument in arguments if not argument.startswith("--")]
    if len(addresses) != 1 or not is_web_address(addresses[0]) or any(option not in OPTIONS for option in options):
        print(USAGE)
        return 2
    address, window, detail = addresses[0], "--window" in options, "--detail" in options
    if not may_be_looked_at(address):
        print("這個網址不用瀏覽器看：YouTube 由 App 直接下載，影片有加密（DRM）的服務不能下載。")
        return 1
    reason = unavailable_reason() if window else no_browser_reason()
    if reason:
        print(reason)
        return 1
    browser = find_browser()
    assert browser is not None
    if window:
        print(f"用{browser.name}開一個視窗（最多等 {WINDOW_SECONDS / 60:.0f} 分鐘，不會下載任何東西）：請在視窗裡自己按下播放，彈出的廣告分頁會自動關掉。找到影片後視窗會自動關閉；影片開始播放了還沒關閉時，請自己關掉…", flush=True)
    else:
        print(f"用{browser.name}打開網頁、按下播放（不開視窗，最多等 {LOOK_SECONDS:.0f} 秒，不會下載任何東西）…", flush=True)
    options_for_look: dict[str, Any] = {"say": lambda line: print(line, flush=True), "detail": detail, "window": window} if window or detail else {}
    try:
        sight = look(address, browser, **options_for_look)
    except DevToolsError as error:
        print(f"沒有順利打開這個網頁：{error}")
        return 1
    print(described(sight, window))
    if sight.refusal() and not (window or sight.leads() or sight.check()):
        print("請改用 --window：會開一個真的視窗，由你自己按播放。網站要求驗證時會帶你到驗證頁，也由你自己通過。")
    elif not (options or sight.leads() or sight.check()):
        print("想知道為什麼沒有找到，請加上 --detail 再執行一次；也可以加上 --window，開一個真的視窗，自己按播放。")
    return 0 if sight.leads() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
