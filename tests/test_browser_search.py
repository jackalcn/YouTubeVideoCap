"""Having a browser find the video of a page: what a look's leads become for the page's search, how the search in the
browser goes and ends, and the page downloaded from what was found, by the real yt-dlp from sites on this machine. The
browser is a program of tests/fake_chromium.py; with a real one, a test of tests/test_ui_find.py does the whole of it."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

import videocap.browser_pages as browser_pages
import videocap.browser_search as browser_search
import videocap.impersonation as impersonation
import videocap.page_streams as page_streams
import videocap.verification as verification
from conftest import needs_ffmpeg
from fake_browser import browser_fixture  # noqa: F401
from fake_pages import AGENT, asking, told, video
from offline_web import LocalSite, new_site_fixture, web_media_fixture  # noqa: F401
from offline_youtube import duration_of
from test_browser_pages import BEFORE, FED, FILE, MASTER, PAGE, PLAYER, PLAYING, embedded, pages, quick_fixture  # noqa: F401
from test_page_streams import NO_VIDEO, Progress, all_failing, download, inspect, owner_options, pair, searching
from test_stream_refresh import download as download_without_pauses, no_pause_before_a_retry  # noqa: F401
from test_verification import fake_browser, passed, profiles_left
from videocap.browser_pages import Sight
from videocap.browser_search import SearchUnavailable, start_search, streams_of
from videocap.downloader import (
    BROWSER_STREAM_LOST,
    BROWSER_STREAM_NOTE,
    DOWNLOADED_AS_THE_BROWSER,
    DOWNLOADED_BY_THE_RULES,
    empty_outcome,
    page_without_a_video,
    run_download,
)
from videocap.errors import HTTP_403, REFERER_WHERE_NONE_IS_SENT, STREAM_EXPIRED, failure_kind, humanize_human_check, humanize_ytdlp_error
from videocap.options import LoginSource, build_base_options
from videocap.page_streams import (
    ASKED_AS_THE_BROWSER,
    BROWSER_FOUND_BUT_FAILED,
    BROWSER_STREAM_DETAIL,
    FOUND_LIMIT,
    FRAME,
    PLAIN,
    STREAM,
    FoundStreams,
    PageStream,
    found_by_browser,
)
from videocap.verification import Browser, BrowserRequest, DevToolsError, SiteCookie


NewSite = Callable[[], LocalSite]
CHROME = Browser("Chrome", Path("chrome"))
# How a player asked whose page tells browsers to name no Referer, and which says a key of its own as well.
SAID = {
    "Accept": "*/*", "Accept-Language": "zh-TW,zh;q=0.9", "Origin": "https://player.example", "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors",
    "User-Agent": AGENT, "sec-ch-ua": '"Chromium";v="157"', "X-Key": "key-of-the-viewer",
}  # fmt: skip
COOKIE = SiteCookie("seen", "cookie-of-the-viewer", "127.0.0.1")
AS_THE_PLAYER = BrowserRequest(tuple(SAID.items()), (COOKIE,))


def sight_of(*tellings: dict[str, Any]) -> Sight:
    sight = Sight()
    for document in pages(*tellings):
        sight.add(document)
    return sight


# What was found, for the search of the page


def test_what_a_player_asked_for_is_a_stream_of_the_page_that_holds_the_player() -> None:
    sight = sight_of(told(PAGE, title="A film"), embedded(PLAYER, video(FED, 7200), asked=[MASTER]))
    assert streams_of(sight, PAGE) == [
        PageStream(PAGE, MASTER, "A film", referer=PLAYER, kind=STREAM, frame=PLAYER),
        PageStream(PAGE, PLAYER, "A film", referer="https://site.example/", kind=FRAME, frame=PLAYER),
    ]
    # What the page's own player asked for is the page's.
    assert streams_of(sight_of(told(PAGE, video(FILE, 90), title="A clip")), PAGE) == [PageStream(PAGE, FILE, "A clip", referer=PAGE, kind=STREAM)]
    # And an embedded player of YouTube is a link to it, with nothing of the page.
    youtube = "https://www.youtube.com/embed/abc123def45"
    assert streams_of(sight_of(told(PAGE), embedded(youtube, video("blob:https://www.youtube.com/1", 600))), PAGE) == [PageStream(PAGE, youtube, kind=PLAIN, frame=youtube)]
    assert streams_of(Sight(), PAGE) == []


def test_what_was_found_is_kept_by_the_page_and_for_the_last_pages_only() -> None:
    found = FoundStreams()
    found.add(PAGE + "#player", [PageStream(PAGE, MASTER)])
    assert found.of(PAGE) == (PageStream(PAGE, MASTER, by_browser=True),) and found.of(PAGE + "#top") == found.of(PAGE)
    assert found.of("https://site.example/watch/2") == ()
    # What is found there later takes its place, and its page is among the last again.
    for number in range(FOUND_LIMIT - 1):
        found.add(f"https://other.example/{number}", [PageStream(PAGE, FILE)])
    found.add(PAGE, [PageStream(PAGE, FILE)])
    found.add("https://other.example/last", [PageStream(PAGE, FILE)])
    assert [stream.address for stream in found.of(PAGE)] == [FILE] and found.of("https://other.example/0") == () and found.of("https://other.example/1")
    found.clear()
    assert found.of(PAGE) == ()


def test_what_a_browser_found_is_tried_before_anything_that_the_page_says(monkeypatch: pytest.MonkeyPatch) -> None:
    found_by_browser.add(PAGE, [PageStream(PAGE, MASTER, "Seen in the browser", referer=PLAYER, frame=PLAYER), PageStream(PAGE, PLAYER, kind=FRAME, frame=PLAYER)])
    page = '<title>A film</title><meta property="og:image" content="/cover.jpg"><iframe src="https://frame.example/e/1"></iframe>'
    search, _ = searching(monkeypatch, {PAGE: page})
    handed = all_failing(search)
    assert [stream.address for stream in handed] == [MASTER, PLAYER, "https://frame.example/e/1"]
    # Named by the page, as anything that a search of it finds.
    assert (handed[0].title, handed[0].thumbnail, handed[0].referer) == ("A film", "https://site.example/cover.jpg", PLAYER)
    assert handed[0].source() == BROWSER_STREAM_DETAIL and "cdn.example" in handed[0].name() and "瀏覽器" in handed[1].source()
    # Even one that gives the app no text to read, whose title the browser saw.
    search, _ = searching(monkeypatch, {})
    assert [(stream.address, stream.title) for stream in all_failing(search)] == [(MASTER, "Seen in the browser"), (PLAYER, "")]


def test_what_a_browser_found_inside_this_network_is_not_followed_from_a_page_outside(monkeypatch: pytest.MonkeyPatch) -> None:
    inside = [PageStream(PAGE, "http://192.168.1.1/live.m3u8"), PageStream(PAGE, "http://localhost:8000/a.mp4"), PageStream(PAGE, MASTER)]
    found_by_browser.add(PAGE, inside)
    assert [stream.address for stream in all_failing(searching(monkeypatch, {PAGE: "<p>nothing</p>"})[0])] == [MASTER]
    # A page of this network's own may lead where it likes.
    at_home = "http://192.168.1.5/watch"
    found_by_browser.add(at_home, inside)
    assert len(all_failing(searching(monkeypatch, {at_home: "<p>nothing</p>"}, at_home)[0])) == 3


def test_a_stream_that_a_browser_found_is_found_again_only_where_a_browser_did(monkeypatch: pytest.MonkeyPatch) -> None:
    old, new = f"{MASTER}?token=one", f"{MASTER}?token=two"
    found_by_browser.add(PAGE, [PageStream(PAGE, old, "A film")])
    search, asked = searching(monkeypatch, {PAGE: f"<title>A film</title><script>'{new}'</script>"})
    candidate = next(search.candidates())
    asked.clear()
    # No reading of the page leads to it, so none is made.
    assert search.refreshed(candidate) is None and asked == []
    found_by_browser.add(PAGE, [PageStream(PAGE, FILE), PageStream(PAGE, new)])
    fresh = search.refreshed(candidate)
    assert fresh is not None and (fresh.address, fresh.title, fresh.by_browser) == (new, "A film", True)


def test_that_what_a_browser_found_was_refused_is_told_before_what_the_rest_of_the_page_said(monkeypatch: pytest.MonkeyPatch) -> None:
    refused = humanize_ytdlp_error("ERROR: [generic] master: Unable to download m3u8 information: HTTP Error 403: Forbidden", MASTER)
    found_by_browser.add(PAGE, [PageStream(PAGE, MASTER, referer=PLAYER, frame=PLAYER), PageStream(PAGE, PLAYER, kind=FRAME, frame=PLAYER)])
    search, _ = searching(monkeypatch, {PAGE: "<title>A film</title>"})
    for candidate in search.candidates():
        # The page around the player asks the app for a person, which would not help with the stream.
        search.failed(candidate, refused if candidate.kind == STREAM else humanize_human_check("", PLAYER, "player.example"), PLAYER)
    failure = search.failure(NO_VIDEO)
    assert failure.error.startswith(BROWSER_FOUND_BUT_FAILED.format(host="cdn.example", how="") + refused) and failure_kind(failure.error) == HTTP_403


# How it was asked for


def test_a_stream_comes_with_how_the_browser_asked_for_it() -> None:
    sight = sight_of(told(PAGE, title="A film"), embedded(PLAYER, video(FED, 7200), asked=[MASTER]))
    sight.requests = {MASTER: AS_THE_PLAYER, PLAYER: AS_THE_PLAYER}
    stream, frame = streams_of(sight, PAGE)
    assert stream.request is AS_THE_PLAYER and stream.headers() == SAID
    # A page that is read is asked for as any page is, by the usual rules.
    assert frame.request is None and frame.headers() == {"Referer": "https://site.example/"}
    # So is a stream when it is not known how the browser did.
    sight.requests = {}
    assert streams_of(sight, PAGE)[0].headers() == {"Referer": "https://player.example/", "Origin": "https://player.example"}
    # YouTube's own servers get nothing of a browser's, whatever page plays from them.
    served = "https://manifest.googlevideo.com/api/manifest/hls_variant/index.m3u8"
    sight = sight_of(told(PAGE, video(FED, 7200), asked=[served]))
    sight.requests = {served: AS_THE_PLAYER}
    assert [(stream.address, stream.request) for stream in streams_of(sight, PAGE)] == [(served, None)]


def test_a_run_for_it_is_told_what_the_browser_said_and_the_cookies_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = PageStream(PAGE, MASTER, referer=PLAYER, request=AS_THE_PLAYER)

    def options(address: str = MASTER, other_sites: bool = True, impersonate: bool = False, request: Optional[BrowserRequest] = AS_THE_PLAYER) -> dict[str, Any]:
        return build_base_options(impersonation.Silent(), 3, LoginSource(), None, True, other_sites, impersonate, page_streams.replace(stream, address=address, request=request))

    assert options()["http_headers"] == SAID and options()[impersonation.COOKIES_OPTION] == (COOKIE,)
    assert impersonation.COOKIES_OPTION not in options(request=BrowserRequest(tuple(SAID.items())))
    # A visitor's run is told of neither, nor is one for a link to YouTube.
    for told_nothing in (options(other_sites=False), options("https://www.youtube.com/watch?v=abc123def45")):
        assert "http_headers" not in told_nothing and impersonation.COOKIES_OPTION not in told_nothing
    # One that passes for a browser passes for one like that which found it.
    monkeypatch.setattr(impersonation, "ready", lambda: True)
    monkeypatch.setattr(impersonation, "browser_like", lambda major: f"like {major}")
    assert options(impersonate=True)["impersonate"] == "like 157" and options(impersonate=True, request=None)["impersonate"] == impersonation.any_browser()


def test_its_cookies_go_to_their_own_site_and_to_no_other() -> None:
    import yt_dlp

    opts = {"quiet": True, "logger": impersonation.Silent(), impersonation.COOKIES_OPTION: (COOKIE,)}
    with impersonation.youtube_dl(yt_dlp.YoutubeDL, opts, "https://127.0.0.1/master.m3u8", True) as ydl:
        assert ydl.cookiejar.get_cookie_header("https://127.0.0.1/a.ts") == "seen=cookie-of-the-viewer"
        assert ydl.cookiejar.get_cookie_header("https://cdn.example/a.ts") is None and impersonation.COOKIES_OPTION not in ydl.params
    # What was handed in is as it was; and neither a visitor's run nor YouTube gets them.
    assert opts[impersonation.COOKIES_OPTION] == (COOKIE,)
    for url, other_sites in (("https://127.0.0.1/master.m3u8", False), ("https://www.youtube.com/watch?v=abc123def45", True)):
        with impersonation.youtube_dl(yt_dlp.YoutubeDL, opts, url, other_sites) as ydl:
            assert list(ydl.cookiejar) == [] and impersonation.COOKIES_OPTION not in ydl.params


@needs_ffmpeg
@pytest.mark.parametrize("locked", [False, True], ids=["open", "with a key"])
def test_a_stream_is_downloaded_just_as_the_player_asked_for_it(new_site: NewSite, tmp_path: Path, locked: bool) -> None:
    site = new_site()
    stream = site.add_stream("as-first-asked/hls", locked=locked)
    site.first_said = {name.lower(): value for name, value in SAID.items()}
    url = site.write_page("watch.html", "Built by a script", "<p>player</p>")
    # By the usual rules it is refused.
    found_by_browser.add(url, [PageStream(url, stream, referer="https://player.example/e/1")])
    assert failure_kind(inspect(url, tmp_path)["error"]) == HTTP_403

    found_by_browser.add(url, [PageStream(url, stream, referer="https://player.example/e/1", request=AS_THE_PLAYER)])
    assert inspect(url, tmp_path)["error"] == ""
    lines: list[str] = []
    outcome = run_download(url, owner_options(url, tmp_path, write_infojson=True), Progress(), on_log=lines.append)
    assert outcome["errors"] == [] and duration_of(Path(outcome["items"][0]["path"])) == pytest.approx(2, abs=0.5) and DOWNLOADED_AS_THE_BROWSER in outcome["notes"][0]
    segments = site.segments("as-first-asked/hls")
    assert bool(site.asked_for("as-first-asked/hls/segments.key")) is locked
    assert segments and all(headers.get("cookie") == "seen=cookie-of-the-viewer" for segment in segments for headers in site.headers_for(segment))
    # The keys among what was said are in nothing that is kept or shown; the rest is, as yt-dlp keeps it.
    [info] = tmp_path.glob("*.info.json")
    written = info.read_text(encoding="utf-8")
    kept = written + json.dumps([outcome["notes"], outcome["errors"], lines], default=str, ensure_ascii=False)
    assert "of-the-viewer" not in kept and AGENT in written and any("瀏覽器找到的串流" in line for line in lines)


def test_a_referer_of_the_owners_is_named_when_the_player_sent_none(new_site: NewSite, tmp_path: Path) -> None:
    site = new_site()
    stream = site.add_playlist("as-first-asked/index.m3u8")
    site.first_said = {name.lower(): value for name, value in SAID.items()}
    url = site.write_page("watch.html", "Built by a script", "<p>player</p>")
    found_by_browser.add(url, [PageStream(url, stream, request=AS_THE_PLAYER)])
    assert inspect(url, tmp_path)["error"] == ""
    # The owner has the last word, and is told what may have come of it.
    error = inspect(url, tmp_path, ytdlp_extra_args="--referer https://site.example/")["error"]
    assert failure_kind(error) == HTTP_403 and REFERER_WHERE_NONE_IS_SENT.format(owner="https://site.example/") in error
    assert dict(site.referers_for("as-first-asked/index.m3u8")).get("https://site.example/") == SAID["Origin"]


# The page, downloaded


@needs_ffmpeg
def test_a_page_downloads_from_what_a_browser_found_there(new_site: NewSite, tmp_path: Path) -> None:
    player_site, stream_site = pair(new_site)
    page_site = new_site()
    stream = stream_site.add_stream("referred/hls")
    # Nothing in the page's text says where the video is, or that there is one.
    url = page_site.write_page("watch.html", "Built by a script", '<div class="player"></div><script src="/player.js"></script>')
    assert inspect(url, tmp_path)["error"] and download(url, tmp_path)["items"] == []

    embed = player_site.url("e/1")
    found_by_browser.add(url, [PageStream(url, stream, "A title of the browser's", referer=embed, frame=embed)])
    report = inspect(url, tmp_path)
    assert report["error"] == "" and report["url"] == url and report["title"] == "Built by a script" and report["details"][0] == BROWSER_STREAM_DETAIL
    outcome = download(url, tmp_path)
    assert outcome["errors"] == []
    item = outcome["items"][0]
    saved = Path(item["path"])
    assert saved.stem.startswith("Built by a script") and duration_of(saved) == pytest.approx(2, abs=0.5)
    assert item["webpage_url"] == url and item["video_id"] == report["video_id"]
    assert outcome["notes"][0] == BROWSER_STREAM_NOTE.format(source=BROWSER_STREAM_DETAIL, how=DOWNLOADED_BY_THE_RULES.format(referer="127.0.0.1"), host="127.0.0.1")
    # Asked for as the player asked for it: by the page that holds the player, and not by the one around that.
    segments = stream_site.segments("referred/hls")
    assert segments and all(set(stream_site.referers_for(segment)) == {(player_site.base + "/", player_site.base)} for segment in segments)


def test_what_a_browser_found_and_the_app_cannot_read_is_told_so(new_site: NewSite, tmp_path: Path) -> None:
    site = new_site()
    url = site.write_page("watch.html", "Built by a script", "<p>player</p>")
    # With a word on how it was asked for, when that is how the browser did.
    for request, how in ((None, ""), (AS_THE_PLAYER, ASKED_AS_THE_BROWSER)):
        found_by_browser.add(url, [PageStream(url, site.url("forbidden/index.m3u8"), request=request)])
        for error in (inspect(url, tmp_path)["error"], download(url, tmp_path)["errors"][0]):
            assert error.startswith(BROWSER_FOUND_BUT_FAILED.format(host="127.0.0.1", how=how)) and failure_kind(error) == HTTP_403


def test_a_page_that_refuses_the_app_is_downloaded_from_what_a_browser_found(new_site: NewSite, tmp_path: Path) -> None:
    site = new_site()
    stream = site.add_playlist("hls/index.m3u8")
    url = site.url("forbidden/watch.html")
    assert failure_kind(inspect(url, tmp_path)["error"]) == HTTP_403
    found_by_browser.add(url, [PageStream(url, stream, "Seen in the browser")])
    report = inspect(url, tmp_path)
    assert report["error"] == "" and report["title"] == "Seen in the browser" and report["url"] == url
    # Nor does a download end with the page's refusal, which is no word on a page where a browser found nothing.
    outcome = {**empty_outcome(), "errors": [inspect(site.url("forbidden/other.html"), tmp_path)["error"]]}
    assert page_without_a_video(url, owner_options(url, tmp_path), outcome) and not page_without_a_video(site.url("forbidden/other.html"), owner_options(url, tmp_path), outcome)


@needs_ffmpeg
def test_a_stream_whose_address_ran_out_goes_on_once_a_browser_found_it_again(new_site: NewSite, tmp_path: Path) -> None:
    site = new_site()
    stream = site.add_long_stream("tokened/hls", 6)
    url = site.write_page("watch.html", "Signed for a while", "<p>player</p>")
    site.token_uses = (3, 100)
    found_by_browser.add(url, [PageStream(url, f"{stream}?token={site.hand_out_token()}")])
    outcome = download_without_pauses(url, tmp_path)
    error = outcome["errors"][0]
    assert outcome["items"] == [] and failure_kind(error) == STREAM_EXPIRED and error.endswith(BROWSER_STREAM_LOST)
    found_by_browser.add(url, [PageStream(url, f"{stream}?token={site.hand_out_token()}")])
    before = len(site.requests)
    outcome = download_without_pauses(url, tmp_path)
    assert outcome["errors"] == [] and duration_of(Path(outcome["items"][0]["path"])) == pytest.approx(6, abs=0.7)
    # From where it had stopped, and not from the start.
    fragments = {request.split("?")[0] for request in site.requests[before:] if ".ts" in request}
    assert 0 < len(fragments) < 6


# The search in the browser


@pytest.fixture(name="ready")
def ready_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_search, "_current", None)
    monkeypatch.setattr(browser_search, "find_browser", lambda: CHROME)
    monkeypatch.setattr(browser_search, "no_browser_reason", lambda: "")
    monkeypatch.setattr(browser_search, "unavailable_reason", lambda: "")


def looked(monkeypatch: pytest.MonkeyPatch, sight: Sight, window: bool = True, during: Optional[Callable[[Any], None]] = None) -> tuple[browser_search.SearchStatus, dict[str, Any]]:
    """How a search ends whose look saw this, and how the look was asked for."""
    asked: dict[str, Any] = {}

    def look(url: str, browser: Browser, passed: Any, proxy: str, should_stop: Callable[[], bool], say: Any, window: bool) -> Sight:
        asked.update(url=url, browser=browser, passed=passed, proxy=proxy, should_stop=should_stop, say=say, window=window)
        if during:
            during(asked)
        return sight

    monkeypatch.setattr(browser_search, "look", look)
    search = start_search(PAGE, window, "socks5h://someone:secret@proxy.example:1080")
    search.join(10)
    return search.status(), asked


@pytest.mark.parametrize("window", [True, False])
def test_a_search_that_finds_the_video_hands_it_to_every_later_search_of_the_page(monkeypatch: pytest.MonkeyPatch, ready: None, window: bool) -> None:
    status, asked = looked(monkeypatch, sight_of(told(PAGE, title="A film"), embedded(PLAYER, video(FED, 7042), asked=[MASTER])), window)
    assert (status.state, status.url, status.window, status.active) == (browser_search.FOUND, PAGE, window, False) and "1:57:22" in status.message
    assert [stream.address for stream in found_by_browser.of(PAGE)] == [MASTER, PLAYER]
    # Through the proxy that the app's own requests go through, without its login; and with what a check that was passed gave.
    assert (asked["url"], asked["browser"], asked["window"], asked["proxy"], asked["passed"]) == (PAGE, CHROME, window, "socks5://proxy.example:1080", None)
    # Only in a window is there anybody to be told what goes on.
    assert (asked["say"] is not None) is window


def test_a_browser_that_looks_for_the_video_has_what_a_check_that_was_passed_gave(monkeypatch: pytest.MonkeyPatch, ready: None) -> None:
    session = passed("site.example")
    verification.verified_sites.add(session)
    _, asked = looked(monkeypatch, sight_of(told(PAGE)))
    assert asked["passed"] is session


@pytest.mark.parametrize(
    ("window", "sight", "state", "said"),
    [
        (True, sight_of(told(PAGE)), browser_search.NOTHING, browser_search.NOTHING_IN_WINDOW),
        (False, sight_of(told(PAGE)), browser_search.NOTHING, browser_search.NOTHING_HIDDEN),
        (True, sight_of(told(PAGE, checked=True)), browser_search.REFUSED, browser_search.REFUSED_IN_WINDOW.format(host="site.example")),
        (False, sight_of(told(PAGE, checked=True)), browser_search.REFUSED, browser_search.REFUSED_HIDDEN.format(host="site.example")),
    ],
)
def test_a_search_that_finds_nothing_says_what_to_do_next(monkeypatch: pytest.MonkeyPatch, ready: None, window: bool, sight: Sight, state: str, said: str) -> None:
    status, _ = looked(monkeypatch, sight, window)
    assert (status.state, status.message) == (state, said) and found_by_browser.of(PAGE) == ()


def test_a_player_that_was_refused_what_it_plays_is_told_as_a_check(monkeypatch: pytest.MonkeyPatch, ready: None) -> None:
    sight = sight_of(told(PAGE))
    sight.refused["https://api.site.example/play?key=secret"] = 1
    status, _ = looked(monkeypatch, sight, window=False)
    assert status.message == browser_search.REFUSED_HIDDEN.format(host="api.site.example")


def test_whoever_is_at_the_window_reads_in_the_app_what_goes_on_there(monkeypatch: pytest.MonkeyPatch, ready: None) -> None:
    said: list[str] = []

    def during(asked: dict[str, Any]) -> None:
        for line in ("  回到原本的網頁了，請再按一次播放。", f"{browser_pages.FOUND_SO_FAR}https://cdn.example/a?…"):
            asked["say"](line)
            search = browser_search.current_search()
            assert search is not None and search.status().active
            said.append(search.status().message)

    looked(monkeypatch, sight_of(told(PAGE)), during=during)
    assert said == ["回到原本的網頁了，請再按一次播放。", browser_search.SEEN_MESSAGE]


def test_a_search_that_is_canceled_finds_nothing(monkeypatch: pytest.MonkeyPatch, ready: None) -> None:
    def during(asked: dict[str, Any]) -> None:
        assert not asked["should_stop"]()
        browser_search.current_search().cancel()  # type: ignore[union-attr]
        assert asked["should_stop"]()

    status, _ = looked(monkeypatch, sight_of(told(PAGE, video(FILE, 900))), during=during)
    assert (status.state, status.message) == (browser_search.CANCELED, browser_search.CANCELED_MESSAGE) and found_by_browser.of(PAGE) == ()


@pytest.mark.parametrize("error", [DevToolsError("網頁打不開（net::ERR_NAME_NOT_RESOLVED）"), RuntimeError("odd")])
def test_a_search_whose_browser_fails_says_so(monkeypatch: pytest.MonkeyPatch, ready: None, error: Exception) -> None:
    def during(asked: dict[str, Any]) -> None:
        raise error

    status, _ = looked(monkeypatch, Sight(), during=during)
    assert status.state == browser_search.FAILED and str(error) in status.message


def test_one_search_runs_at_a_time(monkeypatch: pytest.MonkeyPatch, ready: None) -> None:
    def look(*arguments: Any, **options: Any) -> Sight:
        while not arguments[4]():
            time.sleep(0.01)
        return Sight()

    monkeypatch.setattr(browser_search, "look", look)
    search = start_search(PAGE, True)
    # The same page asks again: it is the same search, in whichever way it was asked for.
    assert start_search(PAGE, False) is search
    with pytest.raises(SearchUnavailable, match="另一個網頁"):
        start_search("https://other.example/watch", True)
    # One that runs is not forgotten.
    browser_search.forget_search()
    assert browser_search.current_search() is search
    search.cancel()
    search.join(10)
    browser_search.forget_search()
    assert browser_search.current_search() is None
    another = start_search("https://other.example/watch", True)
    assert another.number != search.number
    another.cancel()
    another.join(10)


def test_no_search_is_started_where_no_browser_can_be_opened(monkeypatch: pytest.MonkeyPatch, ready: None) -> None:
    monkeypatch.setattr(browser_search, "BrowserSearch", lambda *arguments: pytest.fail("started"))
    for address in ("https://www.youtube.com/watch?v=abc123def45", "https://www.netflix.com/watch/1"):
        with pytest.raises(SearchUnavailable, match="不用瀏覽器找"):
            start_search(address, True)
    # A window takes a desktop, which a browser without one does not.
    monkeypatch.setattr(browser_search, "unavailable_reason", lambda: verification.NO_DESKTOP_MESSAGE)
    with pytest.raises(SearchUnavailable, match="沒有桌面畫面"):
        start_search(PAGE, True)
    monkeypatch.setattr(browser_search, "no_browser_reason", lambda: verification.ADMINISTRATOR_MESSAGE)
    with pytest.raises(SearchUnavailable, match="系統管理員"):
        start_search(PAGE, False)
    assert browser_search.current_search() is None


def test_the_whole_of_a_search_with_a_program_for_a_browser(quick: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_search, "_current", None)
    playing = {**PLAYING, "tells": asking(MASTER, PLAYER, SAID)}
    for window, steps in ((False, [BEFORE, playing]), (True, [{**BEFORE, "lasts": 0.5}, playing])):
        page_streams.found_by_browser.clear()
        fake_browser(tmp_path, monkeypatch, steps=steps)
        search = start_search(PAGE, window)
        search.join(30)
        assert search.status().state == browser_search.FOUND, search.status().message
        stream, frame = found_by_browser.of(PAGE)
        assert (stream.address, frame.address) == (MASTER, PLAYER) and stream.headers() == SAID and frame.request is None and profiles_left() == []


def test_a_length_that_is_not_known_is_said_not_to_be(monkeypatch: pytest.MonkeyPatch, ready: None) -> None:
    assert "長度不明" in looked(monkeypatch, sight_of(told(PAGE, asked=[MASTER])))[0].message
    assert "直播" in looked(monkeypatch, sight_of(told(PAGE, video(FED, -1), asked=[MASTER])))[0].message


def test_a_page_with_nothing_found_is_searched_as_it_always_was(monkeypatch: pytest.MonkeyPatch) -> None:
    search, asked = searching(monkeypatch, {PAGE: "<p>nothing</p>"})
    assert all_failing(search, NO_VIDEO) == [] and asked == [PAGE]
