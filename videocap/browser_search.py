"""Having a browser find the video of a page, for a page whose player exists only once a browser has run it.

The owner asks for it, one page at a time, and in one of two ways. In a window of its own, where they press play
themselves: the app only watches, and says what it sees. Or without a window, where the app presses play for them, which
some sites refuse, since the browser says of itself that a program runs it. Both are a look of videocap.browser_pages.

What was found is handed to every later search of that page (see page_streams.found_by_browser): the page's link is
then inspected and downloaded as any other, from the stream that its own player asked for, and with what the browser
said as it asked: some sites serve a stream only to who asks just so."""

from __future__ import annotations

import itertools
import threading
from dataclasses import dataclass
from typing import Optional

from videocap import impersonation
from videocap.browser_pages import FOUND_SO_FAR, LOOK_SECONDS, WINDOW_SECONDS, Sight, look, may_be_looked_at, shown_length
from videocap.page_streams import FRAME, PLAIN, STREAM, PageStream, found_by_browser
from videocap.sites import host_of, is_youtube_url
from videocap.verification import (
    Browser,
    browser_proxy,
    find_browser,
    no_browser_reason,
    unavailable_reason,
    verified_sites,
)


STARTING = "starting"
LOOKING = "looking"
FOUND = "found"
NOTHING = "nothing"
REFUSED = "refused"
CANCELED = "canceled"
FAILED = "failed"
ACTIVE_STATES = frozenset({STARTING, LOOKING})

STARTING_MESSAGE = "正在開啟瀏覽器…"
WINDOW_MESSAGE = f"瀏覽器視窗已經打開，請在裡面按下播放（最多等 {WINDOW_SECONDS / 60:.0f} 分鐘）。彈出的廣告分頁會自動關掉，找到影片後視窗也會自動關閉。"
HIDDEN_MESSAGE = f"正在用瀏覽器打開網頁、按下播放（不開視窗，最多約 {LOOK_SECONDS:.0f} 秒）…"
SEEN_MESSAGE = "看到影片了，正在確認…"
FOUND_MESSAGE = "用瀏覽器找到影片了（{length}）。"
NOTHING_IN_WINDOW = "沒有看到影片。請再開一次視窗，按下播放，等影片真的開始播放。"
NOTHING_HIDDEN = "自動嘗試沒有找到影片，請改用「開視窗，自己按播放」。"
REFUSED_IN_WINDOW = "{host} 要求真人驗證，沒有放行，所以沒有影片可以下載。"
REFUSED_HIDDEN = "{host} 要求真人驗證，自動嘗試過不了。請改用「開視窗，自己按播放」，需要驗證時由你自己通過。"
CANCELED_MESSAGE = "已取消。"
FAILED_MESSAGE = "沒有順利用瀏覽器打開這個網頁：{error}"
NOT_FOR_A_BROWSER = "這個網址不用瀏覽器找：YouTube 由 App 直接下載，影片有加密（DRM）的服務不能下載。"
BUSY_MESSAGE = "正在用瀏覽器找另一個網頁的影片，請等它結束或先取消。"


class SearchUnavailable(Exception):
    """No browser can look for it now; the message says why."""


def streams_of(sight: Sight, page_url: str) -> list[PageStream]:
    """What a look at this page found, as candidates of the page's search, the likeliest first."""
    own = next(iter(sight.documents.values()), None)
    title = own.title if own else ""
    streams = []
    for lead in sight.leads():
        holder = sight.documents.get(lead.document)
        if is_youtube_url(lead.address):
            streams.append(PageStream(page_url, lead.address, kind=PLAIN, frame=lead.address))
        elif lead.is_page:
            streams.append(PageStream(page_url, lead.address, title, referer=lead.document, kind=FRAME, frame=lead.address))
        else:
            # YouTube's own servers get nothing of a browser's, whatever page plays from them.
            request = None if impersonation.goes_to_youtube(lead.address) else sight.requests.get(lead.address)
            frame = lead.document if holder and holder.embedded else ""
            streams.append(PageStream(page_url, lead.address, title, referer=lead.document, kind=STREAM, frame=frame, request=request))
    return streams


@dataclass(frozen=True)
class SearchStatus:
    """How a search goes, at one moment. `number` tells it from any other."""

    number: int
    url: str
    window: bool
    state: str
    message: str

    @property
    def active(self) -> bool:
        return self.state in ACTIVE_STATES


_numbers = itertools.count(1)


class BrowserSearch:
    """One look at one page for its video, on a thread of its own, which ends in FOUND, NOTHING, REFUSED (by a check for
    a person), CANCELED or FAILED, with the browser closed."""

    def __init__(self, url: str, browser: Browser, window: bool, proxy: str = "") -> None:
        self.number = next(_numbers)
        self.url = url
        self.browser = browser
        self.window = window
        self.proxy = browser_proxy(proxy)
        self._lock = threading.Lock()
        self._state, self._message = STARTING, STARTING_MESSAGE
        self._canceled = threading.Event()
        self._thread = threading.Thread(target=self._run, name="videocap-browser-search", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def join(self, timeout: Optional[float] = None) -> None:
        self._thread.join(timeout)

    def cancel(self) -> None:
        self._canceled.set()

    def status(self) -> SearchStatus:
        with self._lock:
            return SearchStatus(self.number, self.url, self.window, self._state, self._message)

    def _set(self, state: str, message: str) -> None:
        with self._lock:
            self._state, self._message = state, message

    def _hear(self, line: str) -> None:
        """What the look says as it goes, which in a window is for whoever is at it: where they are led, and why."""
        self._set(LOOKING, SEEN_MESSAGE if line.startswith(FOUND_SO_FAR) else line.strip())

    def _run(self) -> None:
        self._set(LOOKING, WINDOW_MESSAGE if self.window else HIDDEN_MESSAGE)
        try:
            sight = look(self.url, self.browser, verified_sites.session_for(self.url), self.proxy, self._canceled.is_set, self._hear if self.window else None, window=self.window)
        except Exception as error:
            self._set(FAILED, FAILED_MESSAGE.format(error=error))
            return
        streams, refused = streams_of(sight, self.url), sight.check() or sight.refusal()
        if self._canceled.is_set():
            self._set(CANCELED, CANCELED_MESSAGE)
        elif streams:
            found_by_browser.add(self.url, streams)
            self._set(FOUND, FOUND_MESSAGE.format(length=shown_length(sight.leads()[0].seconds)))
        elif refused:
            self._set(REFUSED, (REFUSED_IN_WINDOW if self.window else REFUSED_HIDDEN).format(host=host_of(refused)))
        else:
            self._set(NOTHING, NOTHING_IN_WINDOW if self.window else NOTHING_HIDDEN)


_current_lock = threading.Lock()
_current: Optional[BrowserSearch] = None


def current_search() -> Optional[BrowserSearch]:
    """The search that runs, or else the one that last did, for the page to say how it ended."""
    return _current


def start_search(url: str, window: bool, proxy: str = "") -> BrowserSearch:
    """Has a browser look for the video of this page, going through the proxy that the app's own requests go through, if
    it has one. Raises SearchUnavailable, with the reason, when none can now."""
    global _current
    if not may_be_looked_at(url):
        raise SearchUnavailable(NOT_FOR_A_BROWSER)
    reason = unavailable_reason() if window else no_browser_reason()
    if reason:
        raise SearchUnavailable(reason)
    browser = find_browser()
    assert browser is not None
    with _current_lock:
        if _current is not None and _current.status().active:
            if _current.url == url:
                return _current
            raise SearchUnavailable(BUSY_MESSAGE)
        _current = BrowserSearch(url, browser, window, proxy)
        _current.start()
        return _current


def forget_search() -> None:
    """Drops the memory of the last search that ended, once the page has made use of it."""
    global _current
    with _current_lock:
        if _current is not None and not _current.status().active:
            _current = None
