"""The two buttons under a page in which only a browser finds the video, how the search goes, and what is done by itself
once it has found one. The searches here are stand-ins, but for the tests marked `browser`, which go the whole way with
a real one: from a page that says nothing of its video to the file."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Optional

import pytest
from streamlit.testing.v1 import AppTest

import videocap.browser_pages as browser_pages
import videocap.browser_search as browser_search
import videocap.ui.common as common
import videocap.ui.find as find
import videocap.ui.page_download as page_download
import videocap.verification as verification
from conftest import needs_ffmpeg
from offline_web import LocalSite, new_site_fixture, web_media_fixture  # noqa: F401
from offline_youtube import duration_of
from test_browser_pages import STYLE, real_browser_fixture  # noqa: F401
from test_page_streams import NO_VIDEO, download, inspect
from test_ui_verification import PAGE, WANTS_A_PERSON, button, download_page, failed_job, isolated_app, labels, report, run_page, run_results, texts  # noqa: F401
from test_verification import profiles_left
from videocap.errors import humanize_ytdlp_error
from videocap.page_streams import NOTHING_TO_TRY, PageStream, found_by_browser
from videocap.settings import SETTING_KEY_PREFIX
from videocap.ui import context
from videocap.ui.find import CANCEL_LABEL, EXPLANATION, HIDDEN_LABEL, STARTED_KEY, WINDOW_LABEL, may_need_a_browser
from videocap.ui.verify import AWAY_FROM_THE_MACHINE, OPEN_LABEL


NewSite = Callable[[], LocalSite]
NOTHING = f"{NO_VIDEO}\n\n{NOTHING_TO_TRY}"
BOTH = {WINDOW_LABEL, HIDDEN_LABEL}


@pytest.fixture(autouse=True)
def a_browser_is_there(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    if "browser" not in request.keywords:
        monkeypatch.setattr(find, "no_browser_reason", lambda: "")


class StandInSearch:
    """What the page needs of a search: how it is doing, and being told to stop."""

    def __init__(self, url: str = PAGE, state: str = browser_search.LOOKING, message: str = "請在視窗裡按下播放。", window: bool = True, number: int = 7) -> None:
        self.url, self.state, self.message, self.window, self.number = url, state, message, window, number
        self.canceled = 0

    def status(self) -> browser_search.SearchStatus:
        return browser_search.SearchStatus(self.number, self.url, self.window, self.state, self.message)

    def cancel(self) -> None:
        self.canceled += 1


def started(monkeypatch: pytest.MonkeyPatch, search: Optional[StandInSearch] = None) -> list[tuple[str, bool, str]]:
    """Makes the page's buttons start this search instead of a real one. Returns what each asks for."""
    asked: list[tuple[str, bool, str]] = []
    opened = search or StandInSearch()

    def start_search(url: str, window: bool, proxy: str = "") -> Any:
        asked.append((url, window, proxy))
        monkeypatch.setattr(browser_search, "_current", opened)
        return opened

    monkeypatch.setattr(browser_search, "start_search", start_search)
    return asked


@pytest.mark.parametrize(
    ("url", "message", "expected"),
    [
        (PAGE, NOTHING, True),
        (PAGE, humanize_ytdlp_error("ERROR: unable to download webpage: HTTP Error 403: Forbidden", PAGE), True),
        # A check for a person has its own window, and a link that is no page has none to look at.
        (PAGE, WANTS_A_PERSON, False),
        ("https://cdn.example/live.m3u8", NOTHING, False),
        ("https://www.youtube.com/watch?v=abc123def45", NOTHING, False),
        ("https://vimeo.com/76979871", NOTHING, False),
        (PAGE, "這部影片是私人影片。", False),
    ],
)
def test_a_browser_is_offered_where_it_may_know_better(url: str, message: str, expected: bool) -> None:
    assert may_need_a_browser(url, message) is expected


def test_a_browser_is_offered_again_where_one_found_the_video_before() -> None:
    gone = humanize_ytdlp_error("ERROR: unable to download video data: HTTP Error 404: Not Found", PAGE)
    assert not may_need_a_browser(PAGE, gone)
    found_by_browser.add(PAGE, [PageStream(PAGE, "https://cdn.example/a.m3u8?token=old")])
    # Its address is good for a while only, however the site answers for it after that.
    assert may_need_a_browser(PAGE, gone)


@pytest.mark.parametrize(("label", "window"), [(WINDOW_LABEL, True), (HIDDEN_LABEL, False)])
def test_a_page_with_no_video_in_its_text_has_a_button_for_each_way(monkeypatch: pytest.MonkeyPatch, label: str, window: bool) -> None:
    asked = started(monkeypatch)
    # The settings the person has set are not replaced by the saved ones.
    app = run_page("download", settings_loaded=True, keep_url_input=PAGE, last_reports=[report(NOTHING)], **{f"{SETTING_KEY_PREFIX}proxy": " http://127.0.0.1:7890 "})
    assert BOTH <= set(labels(app)) and EXPLANATION in texts(app.caption) and OPEN_LABEL not in labels(app)
    button(app, label).click().run()
    assert not app.exception, app.exception
    assert asked == [(PAGE, window, "http://127.0.0.1:7890")]
    # It goes on: the page says so, and offers to stop it.
    assert "請在視窗裡按下播放。" in texts(app.info) and CANCEL_LABEL in labels(app) and not BOTH & set(labels(app))


def test_a_search_that_goes_on_can_be_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    search = StandInSearch()
    monkeypatch.setattr(browser_search, "_current", search)
    app = download_page(report(NOTHING))
    button(app, CANCEL_LABEL).click().run()
    assert not app.exception, app.exception
    assert search.canceled == 1


def test_a_search_for_another_page_is_said_to_go_on_and_none_is_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_search, "_current", StandInSearch("https://other.example/watch"))
    app = download_page(report(NOTHING))
    assert "other.example" in texts(app.caption) and not BOTH & set(labels(app)) and CANCEL_LABEL not in labels(app)


def test_a_search_that_ended_without_the_video_says_how_and_both_ways_are_there_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_search, "_current", StandInSearch(state=browser_search.NOTHING, message=browser_search.NOTHING_HIDDEN))
    app = download_page(report(NOTHING))
    assert browser_search.NOTHING_HIDDEN in texts(app.warning) and BOTH <= set(labels(app))
    # Of another page's it says nothing here.
    monkeypatch.setattr(browser_search, "_current", StandInSearch("https://other.example/watch", state=browser_search.NOTHING, message=browser_search.NOTHING_HIDDEN))
    app = download_page(report(NOTHING))
    assert browser_search.NOTHING_HIDDEN not in texts(app.warning) and BOTH <= set(labels(app))


def test_a_link_whose_video_was_found_is_inspected_again_by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    inspected: list[list[str]] = []
    better = {"url": PAGE, "error": "", "title": "Found in the browser", "video_id": "master-1", "is_playlist": False, "site": "site.example（一般網頁）"}
    monkeypatch.setattr(page_download, "inspected", lambda ctx, urls: inspected.append(urls) or [better])
    monkeypatch.setattr(browser_search, "_current", StandInSearch(state=browser_search.FOUND, message="用瀏覽器找到影片了（1:57:22）。"))
    other = {"url": "https://other.example/watch", "error": NOTHING}
    app = run_page("download", keep_url_input=PAGE, last_reports=[report(NOTHING), other], **{STARTED_KEY: 7})
    assert inspected == [[PAGE]]
    # Its report alone is a new one, and the search is done with.
    assert [entry.get("title", "") for entry in app.session_state["last_reports"]] == ["Found in the browser", ""]
    assert "Found in the browser" in " ".join(str(item.value) for item in app.markdown) and browser_search.current_search() is None and STARTED_KEY not in app.session_state


def test_a_download_whose_video_was_found_is_tried_again_by_itself_and_once(monkeypatch: pytest.MonkeyPatch) -> None:
    retried: list[str] = []
    monkeypatch.setattr(common, "retry_job", lambda job, ctx: retried.append(job.id))
    job = failed_job(NOTHING)
    search = StandInSearch()
    started(monkeypatch, search)
    app = run_results()
    button(app, WINDOW_LABEL).click().run()
    assert not app.exception, app.exception
    assert retried == [] and app.session_state[STARTED_KEY] == 7
    search.state, search.message = browser_search.FOUND, "用瀏覽器找到影片了（1:57:22）。"
    app.run()
    app.run()
    assert not app.exception, app.exception
    assert retried == [job.id] and BOTH <= set(labels(app))


def test_what_somebody_elses_search_found_starts_nothing_here(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(page_download, "inspected", lambda ctx, urls: pytest.fail("inspected"))
    monkeypatch.setattr(browser_search, "_current", StandInSearch(state=browser_search.FOUND, message="用瀏覽器找到影片了（1:57:22）。"))
    app = run_page("download", keep_url_input=PAGE, last_reports=[report(NOTHING)], **{STARTED_KEY: 6})
    assert "找到影片了" in texts(app.success) and BOTH <= set(labels(app))


def test_a_machine_that_cannot_open_a_browser_says_why_instead(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(find, "no_browser_reason", lambda: verification.ADMINISTRATOR_MESSAGE)
    app = download_page(report(NOTHING))
    assert verification.ADMINISTRATOR_MESSAGE in texts(app.caption) and not BOTH & set(labels(app))


def test_a_search_that_cannot_be_started_says_why_after_the_press(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(url: str, window: bool, proxy: str = "") -> Any:
        raise browser_search.SearchUnavailable(verification.NO_DESKTOP_MESSAGE)

    monkeypatch.setattr(browser_search, "start_search", refuse)
    app = download_page(report(NOTHING))
    button(app, WINDOW_LABEL).click().run()
    assert not app.exception, app.exception
    assert verification.NO_DESKTOP_MESSAGE in texts(app.warning) and STARTED_KEY not in app.session_state and find.NOTICE_KEY not in app.session_state


def test_a_viewer_away_from_the_machine_is_told_to_come_to_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(context, "is_local_request", lambda *args: False)
    app = download_page(report(NOTHING))
    assert AWAY_FROM_THE_MACHINE in texts(app.caption) and not BOTH & set(labels(app))


def visitors_script(trusted: bool) -> None:
    """The buttons by themselves: a visitor's page has no failure of another site's link to show them under."""
    from dataclasses import replace

    from videocap.ui.context import build_context, init_session_state
    from videocap.ui.find import render_browser_search

    ctx = build_context()
    init_session_state(ctx)
    render_browser_search(replace(ctx, trusted=trusted), "https://site.example/watch/1", "x", lambda: None)


def test_a_visitor_is_offered_nothing_and_told_nothing() -> None:
    def shown(trusted: bool) -> AppTest:
        app = AppTest.from_function(visitors_script, kwargs={"trusted": trusted}, default_timeout=30)
        app.run()
        assert not app.exception, app.exception
        return app

    assert labels(shown(True)) == [WINDOW_LABEL, HIDDEN_LABEL]
    app = shown(False)
    assert labels(app) == [] and texts(app.caption, app.warning, app.info, app.success) == ""


def test_a_job_that_did_not_fail_has_no_such_button() -> None:
    job = failed_job(NOTHING)
    job.state = "done"
    assert not BOTH & set(labels(run_results()))


# With a real browser


def script_built_player(page_site: LocalSite, player_site: LocalSite, stream: str, by_itself: bool) -> str:
    """A page whose player a press of play brings, on another site and with a play button of its own, whose press has it
    ask for its stream. That player's page has browsers name no Referer. `by_itself`, the page presses both, as whoever is
    at a window would."""
    start = f"""async function start() {{
      document.querySelector(".player").innerHTML = '<video style="width:800px;height:450px"></video>';
      await fetch("{stream}", {{mode: "no-cors"}});
      const video = document.querySelector("video"), source = new MediaSource();
      video.src = URL.createObjectURL(source);
      source.onsourceopen = () => {{ source.addSourceBuffer('video/mp4; codecs="avc1.42c00b"'); source.duration = 900; }};
      video.play().catch(() => {{}});
    }}"""
    pressed = "setTimeout(() => document.querySelector('.play').click(), 1000);" if by_itself else ""
    button = f'{STYLE}<div class="player"><div class="play"></div></div>'
    # It fills its frame, as a player does that is made to be embedded.
    policy = '<meta name="referrer" content="no-referrer">'
    (player_site.root / "e.html").write_text(f"<!doctype html>{policy}{button}<script>{start} document.querySelector('.play').onclick = start; {pressed}</script>", encoding="utf-8")
    embed = player_site.url("e.html")
    # Not written as an <iframe> anywhere in the page's text, where the app would find it without any browser.
    frame = f"const frame = document.createElement('iframe'); Object.assign(frame, {{src: '{embed}', width: 800, height: 450}}); document.querySelector('.player').replaceChildren(frame);"
    return page_site.write_page("watch.html", "Built by a script", f"{button}<script>document.querySelector('.play').onclick = () => {{ {frame} }}; {pressed}</script>")


def once_it_ends(app: AppTest, seconds: float = 60.0) -> AppTest:
    """The page drawn again, as its own timer has it drawn, until the search has ended and the page has made use of it."""
    until = time.monotonic() + seconds
    while browser_search.current_search() is not None and time.monotonic() < until:
        time.sleep(0.5)
        app.run()
        assert not app.exception, app.exception
    return app


@needs_ffmpeg
@pytest.mark.browser
@pytest.mark.parametrize("label", [HIDDEN_LABEL, WINDOW_LABEL])
def test_the_whole_way_from_a_page_without_a_video_to_its_file(
    new_site: NewSite, real_browser: verification.Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, label: str
) -> None:
    """Needs Chrome, Edge or Brave on this machine, which is run without a window for either button: pytest -m browser."""
    monkeypatch.setattr(browser_pages, "WINDOW_ARGUMENTS", ("--headless=new", "--window-size=1280,900"))
    monkeypatch.setattr(browser_search, "find_browser", lambda: real_browser)
    # The stream is served only to who asks for it just as the player did, that is, as the browser that it ran in.
    page_site, player_site, stream_site = new_site(), new_site(), new_site()
    url = script_built_player(page_site, player_site, stream_site.add_stream("as-first-asked/hls"), by_itself=label == WINDOW_LABEL)
    folder = tmp_path / "saved"
    app = run_page("download", settings_loaded=True, keep_url_input=url, last_reports=[{"url": url, "error": inspect(url, folder)["error"]}])
    assert BOTH <= set(labels(app))
    button(app, label).click().run()
    assert not app.exception, app.exception
    app = once_it_ends(app)
    # The page has gone on by itself, and says what it now knows of the video.
    now = app.session_state["last_reports"][0]
    assert (now["error"], now.get("title"), now["url"]) == ("", "Built by a script", url), texts(app.warning)
    outcome = download(url, folder)
    assert outcome["errors"] == [] and duration_of(Path(outcome["items"][0]["path"])) == pytest.approx(2, abs=0.5) and profiles_left() == []
