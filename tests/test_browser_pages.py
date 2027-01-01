"""Finding a page's video by opening the page in a browser and pressing play. The browser of most tests is a page of
tests/fake_pages.py, which changes as it is pressed and whose time passes at once; that of a few is the program of
tests/fake_chromium.py, to see how one is started and ended. With a real browser, the tests marked `browser` find the
video of small sites on this machine."""

from __future__ import annotations

import http.server
import json
import math
import re
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator, Optional

import pytest

import videocap.browser_pages as browser_pages
import videocap.verification as verification
from fake_pages import AGENT, AIM, FakePage, Refused, Silence, asking, told, video
from test_verification import fake_browser, profiles_left
from videocap.browser_pages import Document, Lead, OpenPage, Sight, Video, leads, look, read_document
from videocap.verification import Browser, BrowserRequest, DevToolsError, NoAnswer, SiteCookie, VerifiedSession


PAGE = "https://site.example/watch/1"
PLAYER = "https://player.example/e/1"
MASTER = "https://cdn.example/hls/master.m3u8"
LOW = "https://cdn.example/hls/low/index.m3u8"
FILE = "https://cdn.example/film.mp4"
# The address of what a script feeds a <video>, which says nothing of where that came from.
FED = "blob:https://player.example/1"
# What a browser tells an embedded page of the one around it.
AROUND = "https://site.example/"
SMALL = (300, 250)
FAR = time.time() + 365 * 24 * 3600


def embedded(address: str, *videos: dict[str, Any], **more: Any) -> dict[str, Any]:
    return told(address, *videos, **{"size": (800, 450), "embedded": True, "embedder": AROUND, **more})


AD = embedded("https://ads.example/box", video("https://ads.example/ad.mp4", 5, SMALL, playing=True, looped=True, muted=True), size=SMALL)
CAM = embedded("https://cam.example/live", video("blob:https://cam.example/1", -1, SMALL, playing=True), asked=["https://cam.example/live.m3u8"], size=SMALL)


def pages(*tellings: dict[str, Any]) -> list[Document]:
    return [document for document in map(read_document, tellings) if document]


# What a page tells of itself


@pytest.mark.parametrize(
    ("address", "content_type", "expected"),
    [
        (MASTER, "", True),
        ("https://cdn.example/a/manifest.mpd?token=1", "", True),
        # By the type it was answered with, whatever its name.
        ("https://cdn.example/secret/list.txt", "application/vnd.apple.mpegurl", True),
        ("https://cdn.example/x", "application/dash+xml; charset=utf-8", True),
        # By a name within its query, as when another server fetches it.
        ("https://site.example/get?from=https%3A%2F%2Fcdn.example%2Fmaster.m3u8", "", True),
        # What is served from under a playlist's name, or only named after one.
        ("https://cdn.example/master.m3u8/part-1.ts", "", False),
        ("https://cdn.example/poster.jpg?of=master.m3u8", "", False),
        ("https://cdn.example/master.m3u8x", "", False),
        (FILE, "video/mp4", False),
        (FED, "", False),
        ("http://[not-an-address/master.m3u8", "", False),
        ("", "", False),
    ],
)
def test_a_playlist_is_known_by_its_name_or_its_type(address: str, content_type: str, expected: bool) -> None:
    assert browser_pages.is_playlist(address, content_type) is expected


def test_a_page_is_read_as_it_told_of_itself() -> None:
    asked = [MASTER, LOW, MASTER, ["https://cdn.example/list.txt", "application/vnd.apple.mpegurl"], ["https://cdn.example/m3u8.json", ""]]
    telling = told(PAGE + "#top", video(FILE, 90.5), video(FED, -1, playing=True), asked=asked, title="A film")
    assert read_document(telling) == Document(
        address=PAGE,
        title="A film",
        width=1262,
        height=748,
        videos=(Video(FILE, 90.5, 800, 450), Video(FED, math.inf, 800, 450, playing=True)),
        playlists=(MASTER, LOW, "https://cdn.example/list.txt"),
    )
    # A length or a size that is no number is one that is not known.
    odd = read_document(told(PAGE, video(FILE, None), size=("wide", None)))  # type: ignore[arg-type]
    assert odd == Document(PAGE, videos=(Video(FILE, 0, 800, 450),))


def test_a_page_that_a_script_wrote_is_part_of_the_one_around_it() -> None:
    written = told("about:srcdoc", video(FED, 600), asked=[MASTER], size=(800, 450), embedded=True)
    assert read_document(written, PAGE) == Document(PAGE, width=800, height=450, videos=(Video(FED, 600, 800, 450),), playlists=(MASTER,))
    # With no page around it there is none to speak of: the browser's own empty one, or none that could tell anything.
    assert read_document(told("about:blank")) is None and read_document(None, PAGE) is None


def test_what_a_page_showed_before_is_kept_with_what_it_shows_now() -> None:
    sight = Sight()
    advertisement = "https://ads.example/before.mp4"
    for telling in (
        told(PAGE, video("", 0), video(advertisement, 15), loaded=False, title="Loading"),
        told(PAGE, video(FED, 0, SMALL), asked=[MASTER]),
        told(PAGE, video(FED, 7200), asked=[LOW, MASTER]),
        told(PAGE, video(FED, 0)),
    ):
        for document in pages(telling):
            sight.add(document)
    page = sight.documents[PAGE]
    # The length and the size that were known once, and nothing of the video that had no source yet.
    assert page.videos == (Video(advertisement, 15, 800, 450), Video(FED, 7200, 800, 450))
    assert page.playlists == (MASTER, LOW) and page.loaded and page.title == "Loading"


def test_a_check_in_the_place_of_a_page_is_told_from_one_in_its_corner() -> None:
    sight = Sight()
    for document in pages(told(PAGE), embedded("https://ads.example/box", checked=True, size=(300, 65))):
        sight.add(document)
    assert sight.check() == ""
    sight.add(pages(embedded(PLAYER, checked=True))[0])
    assert sight.check() == PLAYER


@pytest.mark.parametrize(
    ("one", "other", "expected"),
    [
        (PAGE, "https://www.site.example/", True),
        ("https://play.site.example/1", "https://www.site.example/", True),
        (PAGE, "https://ads.example/", False),
        ("https://www.site.com.tw/", "https://play.site.com.tw/", True),
        # Two names under a country's own .com are two sites.
        ("https://site.com.tw/", "https://ads.com.tw/", False),
        ("http://localhost:8000/", "http://localhost:9000/", True),
        ("http://127.0.0.1/", "http://localhost/", False),
    ],
)
def test_two_addresses_are_of_one_site_by_its_name(one: str, other: str, expected: bool) -> None:
    assert browser_pages.same_site(one, other) is expected


# What of it is worth trying


def test_the_pages_own_video_comes_first_and_what_surrounds_it_not_at_all() -> None:
    preview = video("https://site.example/preview.mp4", 12, playing=True, looped=True, muted=True)
    found = leads(pages(told(PAGE, preview), AD, CAM, embedded(PLAYER, video(FED, 7200), asked=[MASTER, LOW])))
    # Its stream, asked for by the page that holds the player; then that page, asked for by the one around it; and last
    # the playlist of one of the stream's qualities.
    assert found == [Lead(MASTER, PLAYER, seconds=7200, certain=True), Lead(PLAYER, AROUND, True, 7200), Lead(LOW, PLAYER, seconds=7200, certain=True)]


@pytest.mark.parametrize(
    ("shown", "small_frame", "expected"),
    [
        pytest.param(Video("a", 0, 728, 90), False, True, id="a banner of no known length"),
        pytest.param(Video("a", 0, 0, 0), True, True, id="a video that has no box yet, in a corner"),
        pytest.param(Video("a", 0, 0, 0), False, False, id="a video that has no box yet"),
        pytest.param(Video("a", 0, 800, 450), False, False, id="a video that is not known yet, where a player is"),
        pytest.param(Video("a", 900, 300, 250), True, False, id="a long one, however little room"),
        pytest.param(Video("a", 20, 800, 450), True, True, id="a short one in a corner"),
        pytest.param(Video("a", 20, 800, 450, looped=True, muted=True), False, True, id="a preview"),
        pytest.param(Video("a", 0, 800, 450, looped=True, muted=True), False, False, id="a looped one that is not known yet"),
        pytest.param(Video("a", math.inf, 800, 450, looped=True, muted=True), False, False, id="a live one, though it is looped"),
    ],
)
def test_a_video_in_passing_is_told_by_its_room_and_its_length(shown: Video, small_frame: bool, expected: bool) -> None:
    assert browser_pages.in_passing(shown, small_frame) is expected


def test_a_banner_whose_video_has_no_known_length_is_no_lead() -> None:
    """What a real page showed after six presses: its own part had no video, and only advertisements were left."""
    banner = embedded("https://ads.example/banner_728x90.html", video("https://ads.example/728x90/1.mp4", 0, (728, 90)), size=(728, 90))
    boxless = embedded("https://ads.example/banner_468x60.html", video("https://ads.example/468x60.mp4", 0, (0, 0)), size=(468, 60))
    clip = embedded("https://ads.example/banner_300x250.html", video("https://ads.example/300x250.mp4", 6, SMALL), size=SMALL)
    widget = embedded("https://ads.example/widgets/v4/Universal", size=(312, 150))
    assert leads(pages(told(PAGE, size=(1262, 804)), banner, boxless, clip, widget)) == []
    # A stream that a corner asked for goes with its video, as an advertisement's does; the page's own is not hurt by them.
    assert [lead.address for lead in leads(pages(told(PAGE, video(FILE, 90)), banner, boxless))] == [FILE]


def test_what_a_page_embeds_of_a_known_site_is_a_lead_only_where_yt_dlp_reads_that_very_address() -> None:
    """Every link of Facebook's is told for Facebook's (videocap.sites.HOST_SITES), its "find us" box and its like
    button in a page too. Neither is a video: the one it embeds with its video plugin is."""
    box = embedded("https://www.facebook.com/plugins/page.php?href=https%3A%2F%2Fwww.facebook.com%2Fsomepage&tabs=timeline&width=340&height=500", size=(340, 500))
    like = embedded("https://www.facebook.com/plugins/like.php?href=https%3A%2F%2Fsite.example%2Fwatch%2F1&width=450&layout=standard", size=(450, 35))
    assert leads(pages(told(PAGE), box, like)) == []
    clip = "https://www.facebook.com/plugins/video.php?href=https%3A%2F%2Fwww.facebook.com%2Fsomeone%2Fvideos%2F1234567890123456%2F"
    assert leads(pages(told(PAGE), box, like, embedded(clip, size=(560, 314)))) == [Lead(clip, AROUND, True)]
    # YouTube's own, as before.
    tube = "https://www.youtube.com/embed/jNQXAC9IVRw"
    assert leads(pages(told(PAGE), embedded(tube))) == [Lead(tube, AROUND, True)]


VIMEO = "https://player.vimeo.com/video/76979871"


@pytest.mark.parametrize(
    ("tellings", "expected", "certain"),
    [
        pytest.param([told(PAGE)], [], False, id="nothing"),
        pytest.param([told(PAGE, video(FILE, 90))], [FILE], True, id="a file in the page itself"),
        pytest.param([told(PAGE, video(MASTER, 90))], [MASTER], True, id="a stream that the browser plays by itself"),
        # What plays before the film is no measure of it, and is tried after it.
        pytest.param([told(PAGE, video(FILE, 15), asked=[MASTER])], [MASTER, FILE], False, id="an advertisement before the film"),
        pytest.param([embedded(PLAYER, video(FED, 7200))], [PLAYER], False, id="a player whose stream does not show"),
        # yt-dlp knows more of a site that it has an extractor for than a playlist tells.
        pytest.param([embedded(VIMEO, video(FED, 600), asked=[MASTER])], [VIMEO, MASTER], True, id="a site that yt-dlp knows"),
        pytest.param([embedded(VIMEO, size=(1, 1))], [], False, id="a site that yt-dlp knows, but only to count visits"),
        pytest.param([embedded(PLAYER, video(FED, -1), asked=[LOW]), told(PAGE, asked=[MASTER])], [MASTER, LOW, PLAYER], False, id="a live one after others"),
        pytest.param([embedded(PLAYER, video(FED, -1), asked=[LOW]), told(PAGE, video(FILE, 15), asked=[MASTER])], [MASTER, LOW, PLAYER], False, id="a live one after an advertisement before the film"),
        pytest.param([told(PAGE, video(FILE, 900, SMALL), asked=[MASTER])], [MASTER, FILE], False, id="a long one in little room"),
        pytest.param([embedded(PLAYER, video(FILE, 20))], [FILE, PLAYER], False, id="a short clip that is all there is"),
        pytest.param([told(PAGE, asked=[f"https://cdn.example/{name}.m3u8" for name in "abcde"])], [f"https://cdn.example/{name}.m3u8" for name in "abc"], False, id="no more than a few"),
    ],
)
def test_the_likeliest_is_tried_first(tellings: list[dict[str, Any]], expected: list[str], certain: bool) -> None:
    found = leads(pages(*tellings))
    assert [lead.address for lead in found] == expected
    # Only the page's own video, whole and seen where it plays, is worth waiting no longer for.
    assert any(lead.certain for lead in found) is certain


# Pressing play, and when to stop


class Clock:
    """Time that passes only as it is slept through, and a little with everything that the browser is asked."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Connection:
    """The debugging connection of a browser whose page is a FakePage."""

    def __init__(self, page: FakePage, clock: Clock) -> None:
        self.page = page
        self.clock = clock
        self.heard: Optional[list[dict[str, Any]]] = None

    def call(self, method: str, params: Optional[dict[str, Any]] = None, session: str = "", timeout: Optional[float] = None) -> dict[str, Any]:
        self.clock.sleep(0.002)
        try:
            answer = self.page.answer(method, params or {}, session)
            if self.heard is not None:
                self.heard += self.page.events
            self.page.events.clear()
            return answer
        except Silence:
            self.clock.sleep(browser_pages.ANSWER_SECONDS if timeout is None else timeout)
            raise NoAnswer(f"{method}: no answer") from None
        except Refused as error:
            raise DevToolsError(f"{method}: {error}") from None


class Watched:
    """How a look at a page went that takes these steps."""

    def __init__(
        self,
        clock: Clock,
        *steps: dict[str, Any],
        stop: Callable[[], bool] = lambda: False,
        running: Callable[[], Optional[int]] = lambda: None,
        say: Optional[Callable[[str], None]] = None,
        detail: bool = False,
        window: bool = False,
    ) -> None:
        self.page = FakePage(list(steps), clock)
        self.sight = Sight()
        opened = self.browser_page = OpenPage(Connection(self.page, clock))  # type: ignore[arg-type]
        opened.open(PAGE)
        self.began = clock.now
        try:
            browser_pages.watch(opened, self.sight, SimpleNamespace(poll=running), stop, say, detail, window)  # type: ignore[arg-type]
        finally:
            self.seconds = clock.now - self.began

    @property
    def presses(self) -> int:
        return len(self.page.pressed_at)

    @property
    def found(self) -> list[str]:
        return [lead.address for lead in self.sight.leads()]

    @property
    def opened(self) -> list[str]:
        return [params["url"] for params in self.page.asked_for("Page.navigate")]


@pytest.fixture(name="clock")
def clock_fixture(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(browser_pages, "time", clock)
    return clock


IN_FRAME = {**AIM, "frame": [800, 450]}
BEFORE = {"page": told(PAGE)}
WAITING = {"page": told(PAGE), "embedded": [embedded(PLAYER)], "aim": IN_FRAME}
PLAYING = {"page": told(PAGE), "embedded": [embedded(PLAYER, video(FED, 7200, playing=True), asked=[MASTER])], "aim": IN_FRAME}


def test_play_is_pressed_again_until_the_video_plays(clock: Clock) -> None:
    # The first press opens an advertisement in front of the page, the second brings the player, the third starts it.
    watched = Watched(clock, BEFORE, {**BEFORE, "popup": True}, WAITING, PLAYING)
    assert watched.found == [MASTER, PLAYER] and watched.presses == watched.sight.presses == 3
    # What was in front of the page took none of them, and was closed; and once the video showed there was no waiting.
    assert watched.page.lost == 0 and not watched.page.popups and watched.seconds < 12


def test_where_a_video_plays_nothing_is_pressed(clock: Clock) -> None:
    short = video(FILE, 20, playing=True)
    for step in (
        {"page": told(PAGE, short), "aim": {**AIM, "playing": True}},
        {"page": told(PAGE), "embedded": [AD, embedded(PLAYER, short)], "aim": IN_FRAME},
        # One that a script wrote is known by its size too.
        {"page": told(PAGE), "inside": [told("about:srcdoc", short, size=(800, 450), embedded=True)], "aim": IN_FRAME},
    ):
        watched = Watched(clock, step)
        assert watched.presses == 0 and watched.found[0] == FILE
    # A preview that plays by itself is no reason not to.
    moving = embedded(PLAYER, video(FILE, 20, playing=True, looped=True, muted=True))
    assert Watched(clock, {"page": told(PAGE), "embedded": [moving], "aim": IN_FRAME}).presses > 0


def test_a_check_for_a_person_is_not_pressed_at(clock: Clock) -> None:
    watched = Watched(clock, {"page": told(PAGE, checked=True)}, PLAYING)
    assert watched.sight.check() == PAGE and watched.presses == 0 and watched.found == [] and watched.seconds < 1


# What a player asks its own site for when play is pressed.
PLAY = "https://site.example/api/play/?of=1"


def test_a_player_that_is_refused_what_it_plays_is_not_pressed_again(clock: Clock) -> None:
    empty = {**WAITING, "refused": [PLAY]}
    watched = Watched(clock, BEFORE, empty)
    assert watched.sight.refusal() == PLAY and watched.found == [] and watched.presses == 1 and watched.seconds < 8
    # So it is when the player is another site's, that the page embeds.
    elsewhere = "https://api.player.example/play"
    assert Watched(clock, BEFORE, {**WAITING, "refused": [elsewhere]}).sight.refusal() == elsewhere


def test_a_check_that_keeps_no_player_from_playing_is_none_of_the_looks(clock: Clock) -> None:
    # What an advertisement is refused, or a corner of the page, is not the player's.
    beside = {**BEFORE, "embedded": [embedded("https://ads.example/box", size=SMALL)], "refused": ["https://ads.example/x", "https://count.example/y"]}
    watched = Watched(clock, BEFORE, beside, PLAYING)
    assert watched.found == [MASTER, PLAYER] and watched.sight.refusal() == ""
    # Nor is what the page asked for before play was pressed, which the player may do without.
    watched = Watched(clock, {**BEFORE, "refused": [PLAY]}, BEFORE, PLAYING)
    assert watched.found == [MASTER, PLAYER] and watched.presses == 2
    # And a player that has its video from elsewhere was not kept from it, be it a moment later.
    assert Watched(clock, BEFORE, {**PLAYING, "refused": [PLAY]}).found == [MASTER, PLAYER]
    assert Watched(clock, BEFORE, {**WAITING, "refused": [PLAY], "lasts": 1.0}, PLAYING).found == [MASTER, PLAYER]
    begun = {**WAITING, "embedded": [embedded(PLAYER, video(FED, 0, playing=True))], "refused": [PLAY], "lasts": 5.0}
    assert Watched(clock, BEFORE, begun, PLAYING).found == [MASTER, PLAYER]


@pytest.mark.parametrize(
    ("headers", "expected"),
    [({"cf-mitigated": "challenge"}, True), ({"CF-Mitigated": "Challenge"}, True), ({"cf-mitigated": "block"}, False), ({"server": "cloudflare", "x-of": "challenge"}, False), ({}, False)],
)
def test_a_check_for_a_person_is_known_by_what_it_says_of_itself(headers: dict[str, str], expected: bool) -> None:
    assert browser_pages.is_check(headers) is expected


def test_what_follows_the_video_at_once_is_waited_for(clock: Clock) -> None:
    after = {**PLAYING, "embedded": [embedded(PLAYER, video(FED, 7200, playing=True), asked=[MASTER, LOW])]}
    assert Watched(clock, {**PLAYING, "lasts": 1.0}, after).found == [MASTER, PLAYER, LOW]


def test_a_page_with_nothing_to_press_is_not_waited_for_long(clock: Clock) -> None:
    watched = Watched(clock, {"page": told(PAGE), "aim": None})
    assert watched.presses == 0 and watched.found == [] and 8 <= watched.seconds < 12


def test_a_page_that_never_plays_is_given_up(clock: Clock) -> None:
    watched = Watched(clock, BEFORE)
    assert watched.presses == browser_pages.PRESS_LIMIT and watched.found == [] and watched.seconds < browser_pages.LOOK_SECONDS
    # One that always has something new ends with the time there is.
    steps = [{"page": told(PAGE), "embedded": [embedded(f"https://ads.example/{number}", size=SMALL)], "aim": None, "lasts": 1.0} for number in range(90)]
    assert browser_pages.LOOK_SECONDS <= Watched(clock, *steps).seconds < browser_pages.LOOK_SECONDS + 1


def test_a_page_that_a_press_led_away_is_gone_back_to(clock: Clock) -> None:
    advertisement = {"page": told("https://ads.example/offer", video("https://ads.example/long.mp4", 900, playing=True))}
    watched = Watched(clock, BEFORE, advertisement, BEFORE, PLAYING)
    # Nothing of what took the page's place is the page's.
    assert watched.opened == [PAGE, PAGE] and watched.found == [MASTER, PLAYER] and watched.presses == 2
    # Nor does it have to tell anything itself, as one that is blocked by its name does not, or one that is busy.
    for silent in ({"page": told("chrome-error://chromewebdata/"), "url": "https://ads.example/offer"}, {"page": told("https://ads.example/offer", silent=True)}):
        watched = Watched(clock, BEFORE, silent, BEFORE, PLAYING)
        assert watched.opened == [PAGE, PAGE] and watched.found == [MASTER, PLAYER] and watched.seconds < 15
    # And not forever.
    watched = Watched(clock, BEFORE, advertisement, BEFORE, advertisement, BEFORE, advertisement, BEFORE, PLAYING)
    assert watched.opened == [PAGE] * (1 + browser_pages.RETURN_LIMIT) and watched.found == []


def test_what_a_page_tells_as_another_takes_its_place_counts_for_neither(clock: Clock) -> None:
    # The browser is at the page again already, and it is still the advertisement that answers.
    between = {"page": told("https://ads.example/offer", video("https://ads.example/long.mp4", 900, playing=True)), "url": PAGE, "lasts": 1.0}
    assert Watched(clock, between, BEFORE, PLAYING).found == [MASTER, PLAYER]


def test_a_page_that_goes_elsewhere_by_itself_is_followed(clock: Clock) -> None:
    moved = "https://new-name.example/watch/1"
    after = {"page": told("https://play.new-name.example/1"), "embedded": PLAYING["embedded"], "aim": IN_FRAME}
    watched = Watched(clock, {"page": told(PAGE), "lasts": 0.7}, {"page": told(moved)}, after)
    # And so is one that a press led to another part of its own site.
    assert watched.opened == [PAGE] and watched.found == [MASTER, PLAYER]


def test_a_page_held_up_as_it_loads_is_pressed_all_the_same(clock: Clock) -> None:
    watched = Watched(clock, {"page": told(PAGE, loaded=False)}, PLAYING)
    assert watched.found == [MASTER, PLAYER]
    # Not before it had its time, since the script that listens for the press may be what it waits for.
    assert watched.page.pressed_at[0] - watched.began >= browser_pages.LOAD_SECONDS


def test_embedded_pages_that_do_not_answer_take_little_of_the_time(clock: Clock) -> None:
    stuck = [embedded(f"https://ads.example/{number}", size=SMALL, silent=True) for number in range(4)]
    watched = Watched(clock, {**BEFORE, "embedded": stuck}, {**PLAYING, "embedded": [*stuck, *PLAYING["embedded"]]})
    assert watched.found == [MASTER, PLAYER] and watched.seconds < 15
    # However many there are, the look ends when its time is up.
    crowd = [embedded(f"https://ads.example/{number}", size=SMALL, silent=True) for number in range(90)]
    assert Watched(clock, {**BEFORE, "embedded": crowd}).seconds < browser_pages.LOOK_SECONDS + 5


def test_a_page_that_is_busy_for_a_while_is_asked_again(clock: Clock) -> None:
    busy = {"page": told(PAGE, silent=True), "lasts": 5.0}
    assert Watched(clock, busy, BEFORE, PLAYING).found == [MASTER, PLAYER]
    # And one that goes elsewhere in the middle of being asked, when it has come to rest.
    assert Watched(clock, {**BEFORE, "aim": "gone", "lasts": 3.0}, BEFORE, PLAYING).found == [MASTER, PLAYER]


def test_a_dialog_is_answered_and_holds_nothing_up(clock: Clock) -> None:
    watched = Watched(clock, BEFORE, {**BEFORE, "dialog": True}, PLAYING)
    # The press that opened it was one, though nothing said so.
    assert watched.found == [MASTER, PLAYER] and watched.sight.presses == watched.presses == 2 and watched.seconds < 10
    # As its visitor would: a page that asks whether they are of age is worth nothing after a no.
    assert all(params == {"accept": True} for params in watched.page.asked_for("Page.handleJavaScriptDialog"))


def test_an_embedded_page_that_the_browser_has_anew_is_asked_anew(clock: Clock) -> None:
    assert Watched(clock, BEFORE, WAITING, {**PLAYING, "replaced": True}).found == [MASTER, PLAYER]


def test_a_look_ends_when_it_is_told_to_or_the_browser_does(clock: Clock) -> None:
    asked = iter([False, False, True])
    watched = Watched(clock, BEFORE, PLAYING, stop=lambda: next(asked))
    assert watched.presses == 0 and watched.seconds < 2
    ended = iter([None, None, 1])
    with pytest.raises(DevToolsError, match="中途關閉"):
        Watched(clock, BEFORE, PLAYING, running=lambda: next(ended))


def test_nothing_is_downloaded_from_the_first_moment_on(clock: Clock) -> None:
    calls = Watched(clock, PLAYING).page.calls
    assert calls.index(("Browser.setDownloadBehavior", {"behavior": "deny"})) < calls.index(("Page.navigate", {"url": PAGE}))


# Telling why


def test_each_press_is_told_with_where_it_was_and_what_was_there(clock: Clock) -> None:
    lines: list[str] = []
    covered = {"page": told(PAGE), "aim": {**AIM, "target": "div.play-button.button 80×80", "hit": "div#gate 1262×804"}}
    Watched(clock, BEFORE, covered, PLAYING, say=lines.append)
    assert "  第 1 次按下播放：位置 (500, 300)，選中 div.play-button 80×80，那一點上是 div.play-button 80×80" in lines
    assert "  第 2 次按下播放：位置 (500, 300)，選中 div.play-button.button 80×80，那一點上是 div#gate 1262×804" in lines
    # And what the look came to, as it did.
    assert lines[-1] == f"  目前找到：{MASTER}；{PLAYER}"


def test_what_was_closed_what_was_answered_and_where_the_page_went_is_told_without_the_keys(clock: Clock) -> None:
    lines: list[str] = []
    advertisement = {"page": told("https://ads.example/offer?key=secret", video("https://ads.example/long.mp4", 900, playing=True))}
    steps = (BEFORE, {**BEFORE, "popup": "https://ads.example/pop?key=secret"}, {**BEFORE, "dialog": True}, advertisement, BEFORE, PLAYING)
    assert Watched(clock, *steps, say=lines.append).found == [MASTER, PLAYER]
    assert "  關掉了 1 個彈出的分頁：https://ads.example/pop?…" in lines
    assert "  網頁跳出了一個對話框，已經按了確定。" in lines
    assert "  網頁被帶到別處（https://ads.example/offer?…），回到原本的網頁。" in lines
    assert "secret" not in "\n".join(lines)


DESCRIBED = {
    "width": 1262,
    "height": 804,
    "webdriver": True,
    "covers": [{"what": "div#gate 1262×804", "position": "fixed", "z": "99", "text": "Are you over 18? Enter"}],
    "stage": [
        {"depth": 0, "what": "div.responsive-player 800×450", "shown": True, "text": ""},
        {"depth": 1, "what": "div.loader 0×0", "shown": False, "text": "loading video"},
        {"depth": 1, "what": "div.play-button 80×80", "shown": True, "text": ""},
    ],
    "others": [{"what": "iframe#banner 300×250", "shown": True}, {"what": "div.mobile-player 0×0", "shown": False}],
    "requests": ["fetch site.example/wp-admin/admin-ajax.php → 403", "script ads.example/a.js"],
}
DESCRIPTION = [
    "瀏覽器的畫面 1262×804，navigator.webdriver：true",
    "蓋在網頁上的東西（固定或浮在上面，佔畫面五分之一以上）：",
    "  div#gate 1262×804，fixed，z-index 99，文字「Are you over 18? Enter」",
    "選來按的播放器，裡面有：",
    "  div.responsive-player 800×450",
    "    div.loader 0×0（看不到），文字「loading video」",
    "    div.play-button 80×80",
    "沒有選的，名稱像播放器的東西和內嵌網頁：",
    "  iframe#banner 300×250",
    "  div.mobile-player 0×0（看不到）",
    "網頁要過的東西（只列路徑，沒有圖片和樣式表）：",
    "  fetch site.example/wp-admin/admin-ajax.php → 403",
    "  script ads.example/a.js",
]


def test_with_detail_the_page_is_told_of_before_the_first_press(clock: Clock) -> None:
    lines: list[str] = []
    Watched(clock, {**BEFORE, "describe": DESCRIBED}, {**BEFORE, "describe": DESCRIBED}, PLAYING, say=lines.append, detail=True)
    # And not again before the second.
    assert lines[: len(DESCRIPTION) + 1] == ["── 按第一下之前，網頁的樣子 ──", *DESCRIPTION]
    assert [line[:11] for line in lines[len(DESCRIPTION) + 1 :]] == ["  第 1 次按下播放", "  第 2 次按下播放", "  目前找到：http"[:11]]


def test_without_detail_the_page_is_not_asked_what_it_is_made_of(clock: Clock) -> None:
    lines: list[str] = []
    watched = Watched(clock, {**BEFORE, "describe": DESCRIBED}, PLAYING, say=lines.append)
    assert not any(line.startswith("──") for line in lines)
    assert not any(str(params["expression"]).startswith("/* describe */") for params in watched.page.asked_for("Runtime.evaluate"))
    # Nor is anything said where nobody listens.
    assert not any(str(params["expression"]).startswith("/* describe */") for params in Watched(clock, BEFORE, PLAYING, detail=True).page.asked_for("Runtime.evaluate"))


def test_what_cannot_be_told_of_a_page_is_no_reason_to_lose_the_look() -> None:
    def gone() -> list[str]:
        raise KeyError("frameTree")

    lines: list[str] = []
    browser_pages.snapshot(lines.append, "最後", gone)
    browser_pages.snapshot(lines.append, "最後", lambda: [])
    assert lines == ["── 最後 ──", "（網頁這時沒有回答）"] * 2


ERRORS = [
    ("Runtime.executionContextCreated", {"context": {"id": 1}}),
    ("Runtime.exceptionThrown", {"timestamp": 1.0, "exceptionDetails": {"text": "Uncaught", "url": "https://site.example/js/player.js?ver=secret", "exception": {"description": "TypeError: x is not a function\n    at decode (player.js:1:2)"}}}),
    ("Runtime.consoleAPICalled", {"timestamp": 2.0, "type": "error", "args": [{"type": "string", "value": "no stream at"}, {"type": "object", "description": "https://cdn.example/a?key=secret"}]}),
    ("Runtime.consoleAPICalled", {"type": "log", "args": [{"type": "string", "value": "hello"}]}),
    ("Log.entryAdded", {"entry": {"timestamp": 3.0, "source": "network", "level": "error", "text": "Failed to load resource: the server responded with a status of 403 ()", "url": "https://site.example/ajax?key=secret"}}),
    ("Log.entryAdded", {"entry": {"source": "violation", "level": "verbose", "text": "took long"}}),
]
TROUBLES = [
    "  TypeError: x is not a function（https://site.example/js/player.js?…）",
    "  no stream at https://cdn.example/a?…",
    "  Failed to load resource: the server responded with a status of 403 ()（https://site.example/ajax?…）",
]


def test_the_errors_of_a_page_are_told_each_once_and_without_the_keys() -> None:
    heard = [{"method": name, "params": given} for name, given in ERRORS]
    assert browser_pages.told_of_troubles([*heard, *heard, {"id": 3, "result": {}}]) == TROUBLES
    assert browser_pages.told_of_troubles([]) == ["  沒有"]
    # In the order that they were in, whichever account of the browser's was told first.
    assert browser_pages.told_of_troubles(reversed(heard)) == TROUBLES
    # No more than the last of them, and of each no more than its beginning; and one that says nothing is none.
    many = [{"method": "Runtime.exceptionThrown", "params": {"exceptionDetails": {"text": f"{number} " + "x" * 900}}} for number in range(40)]
    told_of = browser_pages.told_of_troubles([*many, {"method": "Runtime.exceptionThrown", "params": {}}])
    assert len(told_of) == 15 and told_of[-1].startswith("  39 x") and all(len(line) < 210 for line in told_of)


def test_what_a_page_made_of_itself_is_told_in_lines_a_terminal_can_take() -> None:
    assert browser_pages.told_of_page(DESCRIBED) == DESCRIPTION
    assert browser_pages.told_of_page(None) == [] and browser_pages.told_of_page("no") == []
    # A page may name its elements as it likes, and tell what makes no sense.
    odd = browser_pages.told_of_page({"width": "wide", "stage": [None, {"depth": 99, "what": "a\x1b[31m red\x07 1×1"}], "covers": ["x"], "requests": ["a\x00b"]})
    assert odd == [
        "瀏覽器的畫面 0×0，navigator.webdriver：false",
        "蓋在網頁上的東西（固定或浮在上面，佔畫面五分之一以上）：沒有",
        "選來按的播放器，裡面有：",
        "          a [31m red  1×1（看不到）",
        "沒有選的，名稱像播放器的東西和內嵌網頁：沒有",
        "網頁要過的東西（只列路徑，沒有圖片和樣式表）：",
        "  a b",
    ]
    assert browser_pages.told_of_page({})[2] == "選來按的播放器，裡面有：找不到像播放器的東西" and browser_pages.told_of_page({})[-1].endswith("：沒有")


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("https://ads.example/pop?key=secret#top", "https://ads.example/pop?…"),
        ("https://ads.example/pop", "https://ads.example/pop"),
        ("about:blank", "about:blank"),
        ("blob:https://player.example/1?x=1", "blob:https://player.example/1"),
        ("", "（沒有網址）"),
        ("http://[not-an-address/", "（網址看不懂）"),
        ("https://ads.example/\x1b[2Jpop", "https://ads.example/ [2Jpop"),
    ],
)
def test_an_address_is_told_without_its_key_and_without_what_a_terminal_would_run(address: str, expected: str) -> None:
    assert browser_pages.shown_address(address) == expected


# In a window


def test_in_a_window_play_is_left_to_whoever_is_at_it(clock: Clock) -> None:
    lines: list[str] = []
    # The person presses after a while: the page shows its player, which is then waited for no longer than before.
    watched = Watched(clock, {**BEFORE, "lasts": 25.0}, {**BEFORE, "dialog": True, "lasts": 3.0}, PLAYING, say=lines.append, window=True)
    assert watched.found == [MASTER, PLAYER] and watched.presses == 0 and watched.sight.presses == 0
    # Not a press, and not the answer to a dialog, which is theirs; and nothing is said of either.
    assert not watched.page.asked_for("Input.dispatchMouseEvent") and not watched.page.asked_for("Page.handleJavaScriptDialog")
    assert lines[-1] == f"  目前找到：{MASTER}；{PLAYER}" and not any("按下播放" in line for line in lines)


def test_in_a_window_what_is_opened_in_front_of_the_page_is_closed_all_the_same(clock: Clock) -> None:
    watched = Watched(clock, {**BEFORE, "popup": True, "lasts": 2.0}, PLAYING, window=True)
    assert watched.found == [MASTER, PLAYER] and not watched.page.popups


def test_a_window_is_waited_for_as_long_as_a_person_takes(clock: Clock) -> None:
    # A page with nothing new is no reason to stop: they may be reading it.
    quiet = Watched(clock, {"page": told(PAGE), "aim": None}, window=True)
    assert quiet.found == [] and browser_pages.WINDOW_SECONDS <= quiet.seconds < browser_pages.WINDOW_SECONDS + 5
    # Nor is it gone back from the page that they went to, which is their own doing.
    elsewhere = {"page": told("https://other-name.example/1", video("https://other-name.example/long.mp4", 900, playing=True)), "lasts": 1.0}
    gone = Watched(clock, {**BEFORE, "lasts": 3.0}, elsewhere, window=True)
    assert gone.opened == [PAGE] and gone.found == ["https://other-name.example/long.mp4"]


def test_whoever_is_at_a_window_is_led_to_the_check_that_keeps_the_player_empty(clock: Clock) -> None:
    lines: list[str] = []
    # A page within the check's page is answered as any is, which passes nobody.
    inside = embedded("https://challenges.cloudflare.com/turnstile/1", size=(300, 65))
    check, through = {"page": told(PLAY, checked=True), "embedded": [inside], "lasts": 30.0}, {"page": told(PLAY)}
    pressed = {**WAITING, "refused": [PLAY]}
    steps = ({**BEFORE, "lasts": 3.0}, pressed, check, through, {**BEFORE, "lasts": 3.0}, PLAYING)
    watched = Watched(clock, *steps, say=lines.append, window=True)
    # To the check, where the person passes it, and back to the page, where the person presses play once more.
    assert watched.opened == [PAGE, PLAY, PAGE] and watched.found == [MASTER, PLAYER] and watched.sight.refusal() == ""
    assert not watched.page.asked_for("Input.dispatchMouseEvent")
    assert lines == [
        "  網站在播放時要求真人驗證（https://site.example/api/play/?…）。視窗會帶你到驗證頁，請自己通過，之後會自動回到原本的網頁。",
        "  回到原本的網頁了，請再按一次播放。",
        f"  目前找到：{MASTER}；{PLAYER}",
    ]
    assert watched.seconds < 50
    # However long they took over it, they have as long as before to press play.
    steps = ({**BEFORE, "lasts": 3.0}, pressed, {**check, "lasts": 170.0}, through, {**BEFORE, "lasts": 60.0}, PLAYING)
    assert Watched(clock, *steps, window=True).found == [MASTER, PLAYER]


def test_nobody_is_led_away_from_a_player_that_plays(clock: Clock) -> None:
    watched = Watched(clock, {**BEFORE, "lasts": 1.0}, {**PLAYING, "refused": [PLAY]}, window=True)
    assert watched.opened == [PAGE] and watched.found == [MASTER, PLAYER]


@pytest.mark.parametrize("how", ["closed", "stopped"])
def test_a_check_is_waited_for_no_longer_than_there_is_somebody(clock: Clock, how: str) -> None:
    began = clock.now

    def over() -> bool:
        return clock.now - began > 6

    steps = ({**BEFORE, "lasts": 1.0}, {**WAITING, "refused": [PLAY]}, {"page": told(PLAY, checked=True)})
    watched = Watched(clock, *steps, window=True, stop=lambda: how == "stopped" and over(), running=lambda: 0 if how == "closed" and over() else None)
    assert watched.found == [] and watched.seconds < 12


def test_nobody_is_led_to_a_check_again_and_again(clock: Clock) -> None:
    lines: list[str] = []
    # The site refuses the player all the same, and answers its check's address with something else at once.
    pressed, through = {**WAITING, "refused": [PLAY]}, {"page": told(PLAY)}
    steps = [{**BEFORE, "lasts": 1.0}, pressed, through, {**BEFORE, "lasts": 1.0}, pressed, {**through, "refuses": "net::ERR_ABORTED"}, {**BEFORE, "lasts": 1.0}, pressed]
    watched = Watched(clock, *steps, say=lines.append, window=True)
    assert watched.opened == [PAGE, PLAY, PAGE, PLAY, PAGE] and watched.found == [] and watched.sight.refusal() == PLAY
    assert lines.count("  通過驗證之後，播放還是被拒絕。") == 1 and lines[-1] == "  通過驗證之後，播放還是被拒絕。"
    # It stays open for them all the same.
    assert watched.seconds >= browser_pages.WINDOW_SECONDS


def test_nobody_is_kept_in_a_check_that_never_ends(clock: Clock) -> None:
    lines: list[str] = []
    pressed, check = {**WAITING, "refused": [PLAY]}, {"page": told(PLAY, checked=True), "lasts": 5.0}
    again = {**check, "again": True}
    # The last time that it asks, nothing but leaving ends it.
    endless = [{**BEFORE, "lasts": 1.0}, pressed, check, again, again, again, {"page": told(PLAY, checked=True), "again": True}]
    watched = Watched(clock, *endless, BEFORE, say=lines.append, window=True)
    # Back to the page; and what was the matter is still known at the end.
    assert watched.opened == [PAGE, PLAY, PAGE] and watched.sight.refusal() == PLAY
    assert lines[1:] == ["  網站一直重複要求驗證，沒有放行，所以回到原本的網頁，不再帶你過去。"]
    # And to the check no more, though play is pressed and refused again.
    assert Watched(clock, *endless, {**BEFORE, "lasts": 1.0}, pressed, window=True).opened == [PAGE, PLAY, PAGE]
    # One that asks three times and then lets them through is not such a one.
    steps = [{**BEFORE, "lasts": 1.0}, pressed, check, again, again, {"page": told(PLAY)}, {**BEFORE, "lasts": 1.0}, PLAYING]
    assert Watched(clock, *steps, window=True).found == [MASTER, PLAYER]


def test_the_check_itself_is_left_alone(clock: Clock) -> None:
    inside = embedded("https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/turnstile/1", size=(300, 65))
    watched = Watched(clock, {**BEFORE, "embedded": [inside, embedded(PLAYER)], "lasts": 5.0}, PLAYING, window=True)
    asked = {params["targetId"] for params in watched.page.asked_for("Target.attachToTarget")}
    assert PLAYER in asked and inside["address"] not in asked


def test_a_page_that_is_a_check_itself_is_passed_in_the_window_that_shows_it(clock: Clock) -> None:
    watched = Watched(clock, {"page": told(PAGE, checked=True), "lasts": 30.0}, {**BEFORE, "lasts": 3.0}, PLAYING, window=True)
    assert watched.opened == [PAGE] and watched.found == [MASTER, PLAYER] and watched.sight.check() == ""


def test_a_window_that_is_closed_ends_the_look_and_is_no_failure(clock: Clock) -> None:
    ended = iter([None, None, 1])
    watched = Watched(clock, BEFORE, PLAYING, running=lambda: next(ended), window=True)
    assert watched.seconds < 3 and watched.presses == 0


# How the player asked for its stream


def asked_of(clock: Clock, *events: dict[str, Any]) -> OpenPage:
    """A page as the browser has it that told this as the page was opened."""
    page = OpenPage(Connection(FakePage([{**PLAYING, "tells": events}], clock), clock))  # type: ignore[arg-type]
    page.open(PAGE)
    page.hear()
    return page


def headers_told(page: OpenPage, address: str = MASTER, partly: bool = False) -> Optional[dict[str, str]]:
    request = page.request_for(address, partly)
    return None if request is None else dict(request.headers)


def test_how_a_player_asked_for_its_stream_is_known_as_it_went_out(clock: Clock) -> None:
    went_out = {
        ":authority": "cdn.example", ":method": "GET", "accept": "*/*", "accept-encoding": "gzip, br", "cookie": "seen=secret; b=2", "if-none-match": "x",
        "origin": "https://player.example", "priority": "u=1, i", "range": "bytes=0-", "user-agent": AGENT, "x-key": "of-the-player",
        "X-KL-Ajax-Request": "Ajax_Request",
    }  # fmt: skip
    cookie = {"name": "seen", "value": "secret", "domain": "cdn.example", "path": "/", "expires": -1, "httpOnly": True, "secure": True}
    cookies = [{"cookie": cookie, "blockedReasons": []}, {"cookie": {**cookie, "name": "kept-back"}, "blockedReasons": ["SameSiteLax"]}]
    asked = asking(MASTER, PLAYER, went_out, {"Referer": "", "x-key": "of-the-player"}, cookies)
    # Told in either order.
    for events in (asked, asked[::-1]):
        request = asked_of(clock, *events).request_for(MASTER + "#t=1")
        # Without what is of the one request alone, or of the connection, or for an antivirus on this machine; and the
        # cookies apart, but for what was not sent.
        assert request is not None
        assert request.headers == (("accept", "*/*"), ("origin", "https://player.example"), ("user-agent", AGENT), ("x-key", "of-the-player"))
        assert request.cookies == (SiteCookie("seen", "secret", "cdn.example", "/", None, True, True),) and request.browser_major == 157
        # Nor does printing it show a key.
        assert "secret" not in repr(request) and "of-the-player" not in repr(request)


def test_only_what_may_be_a_video_is_remembered(clock: Clock) -> None:
    said = {"User-Agent": AGENT}
    others = [
        # A browser asks a site first whether a page may ask it, and that is not the asking.
        *asking(MASTER, PLAYER, said, kind="Preflight", method="OPTIONS", number="1"),
        *asking(MASTER, PLAYER, said, method="POST", number="2"),
        *asking("https://cdn.example/cover.jpg", PLAYER, said, kind="Image", number="3"),
    ]
    page = asked_of(clock, *others)
    assert page.request_for(MASTER) is None and page.request_for(MASTER, partly=True) is None and page.asked == {}
    # What went out for them may be told before what they were for, and is not kept for ever.
    many = [event for number in range(browser_pages.UNKNOWN_LIMIT + 50) for event in asking("https://cdn.example/a.jpg", PLAYER, said, kind="Image", number=str(number))]
    assert len(asked_of(clock, *many).went_out) == browser_pages.UNKNOWN_LIMIT
    # A playlist is one however it is asked for, and a script or a <video> may ask for anything.
    page = asked_of(clock, *asking(MASTER, PLAYER, said, kind="Other"), *asking(FILE, PAGE, said, kind="Media"), *asking("https://cdn.example/list.txt", PLAYER, said, kind="Fetch"))
    assert all(headers_told(page, address) == said for address in (MASTER, FILE, "https://cdn.example/list.txt"))


def test_the_last_time_that_the_browser_told_all_of_counts(clock: Clock) -> None:
    page = asked_of(
        clock,
        *asking(MASTER, PLAYER, {"User-Agent": "the first"}, number="1"),
        *asking(MASTER, PLAYER, {"User-Agent": "the second"}, number="2"),
        *asking(MASTER, PLAYER, None, {"User-Agent": "the third"}, number="3"),
        *asking(LOW, PLAYER, {"User-Agent": "another's"}, number="4"),
    )
    assert headers_told(page) == {"User-Agent": "the second"}


def test_what_the_browser_answers_itself_is_known_by_what_the_page_had_it_say(clock: Clock) -> None:
    said = {"Referer": "", "User-Agent": AGENT, "X-Key": "of-the-player"}
    page = asked_of(clock, *asking(MASTER, PLAYER, said=said))
    assert headers_told(page) is None
    # With what it adds itself; and a Referer that it tells of as empty is one that is not sent.
    assert headers_told(page, partly=True) == {"Accept": "*/*", "User-Agent": AGENT, "X-Key": "of-the-player", "Origin": "https://player.example"}
    # To the page's own site it names no Origin.
    own = "https://player.example/list.m3u8"
    assert "Origin" not in (headers_told(asked_of(clock, *asking(own, PLAYER, said=said)), own, partly=True) or {"Origin": ""})


def test_a_request_that_is_sent_on_is_known_by_the_address_that_the_player_asked_for(clock: Clock) -> None:
    behind = "https://other.example/x"
    page = asked_of(clock, *asking(MASTER, PLAYER, {"Origin": "https://player.example"}, number="1"), *asking(behind, PLAYER, {"Origin": "null"}, kind="Other", number="1"))
    assert headers_told(page) == {"Origin": "https://player.example"} and headers_told(page, behind) == {"Origin": "null"}


def test_a_player_that_was_not_seen_to_ask_is_had_to_ask_once_more(clock: Clock) -> None:
    watched = Watched(clock, BEFORE, PLAYING)
    page = watched.browser_page
    # In the page that the player is in, and for the stream alone: the page itself is no stream.
    for _ in range(2):
        page.learn_requests(watched.sight)
        assert watched.page.asked_again == [(PLAYER, MASTER, "cors")] and headers_told(page) == {"User-Agent": AGENT}
        scripts = [params["expression"] for params in watched.page.asked_for("Runtime.evaluate") if params["expression"].startswith("/* ask */")]
        assert scripts and all(MASTER in script for script in scripts)
    # A <video> asks for its own source as no script does.
    watched = Watched(clock, {"page": told(PAGE, video(FILE, 900, playing=True))})
    watched.browser_page.learn_requests(watched.sight)
    assert watched.page.asked_again == [(PAGE, FILE, "no-cors")]
    # And one that was seen to ask is not had to.
    watched = Watched(clock, {**PLAYING, "tells": asking(MASTER, PLAYER, {"User-Agent": "the player's"})})
    watched.browser_page.learn_requests(watched.sight)
    assert watched.page.asked_again == [] and headers_told(watched.browser_page) == {"User-Agent": "the player's"}


def test_a_browser_that_does_not_tell_how_it_asks_is_not_waited_for_long(clock: Clock) -> None:
    watched = Watched(clock, {**PLAYING, "asks": None})
    began = clock.now
    watched.browser_page.learn_requests(watched.sight)
    assert browser_pages.ASK_SECONDS <= clock.now - began < browser_pages.ASK_SECONDS + 1 and headers_told(watched.browser_page) is None
    # Nor are the embedded pages whose scripts leave them no time to answer, which are most often advertisements.
    silent = [embedded(f"https://ads.example/{number}", silent=True) for number in range(4)]
    watched = Watched(clock, {**PLAYING, "embedded": [*silent, *PLAYING["embedded"]]})
    began = clock.now
    watched.browser_page.learn_requests(watched.sight)
    assert clock.now - began < browser_pages.BRIEF_ANSWER_SECONDS and headers_told(watched.browser_page) == {"User-Agent": AGENT}
    # A page that is gone by then asks for nothing.
    watched.page.steps.append({"page": told(PAGE)})
    watched.page.go_on()
    watched.page.asked_again.clear()
    watched.browser_page.learn_requests(watched.sight)
    assert watched.page.asked_again == []


def test_a_page_is_waited_for_longer_than_what_it_embeds_as_the_browser_starts(clock: Clock) -> None:
    asked: list[tuple[str, Optional[float]]] = []

    class Noting(Connection):
        def call(self, method: str, params: Optional[dict[str, Any]] = None, session: str = "", timeout: Optional[float] = None) -> dict[str, Any]:
            asked.append((method, timeout))
            return super().call(method, params, session, timeout)

    page = OpenPage(Noting(FakePage([PLAYING], clock), clock))  # type: ignore[arg-type]
    page.open(PAGE)
    page.documents()
    assert [timeout for method, timeout in asked if method == "Network.enable"] == [browser_pages.OPEN_SECONDS, browser_pages.BRIEF_ANSWER_SECONDS]


# The browser


@pytest.fixture(name="quick")
def quick_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_pages, "_agents", {})
    for name, seconds in (("POLL_SECONDS", 0.05), ("PRESS_AFTER_SECONDS", 0.1), ("PRESS_AGAIN_SECONDS", 0.2), ("SETTLE_SECONDS", 0.2)):
        monkeypatch.setattr(browser_pages, name, seconds)


def chosen_browser() -> Browser:
    browser = verification.find_browser()
    assert browser is not None
    return browser


def test_a_browser_is_opened_without_a_window_and_named_as_with_one(quick: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = tmp_path / "arguments.json"
    hidden = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/157.0.0.0 Safari/537.36"
    fake_browser(tmp_path, monkeypatch, steps=[BEFORE, {**BEFORE, "popup": True}, WAITING, PLAYING], user_agent=hidden, argv_log=str(log))
    sight = look(PAGE, chosen_browser(), proxy="socks5://someone:secret@proxy.example:1080")
    assert [lead.address for lead in sight.leads()] == [MASTER, PLAYER] and sight.presses == 3
    arguments = json.loads(log.read_text(encoding="utf-8"))
    # Told on the command line, which is what covers the pages that a page embeds too.
    assert "--headless=new" in arguments and f"--user-agent={hidden.replace('Headless', '')}" in arguments
    # It is a program that presses play here, and the browser is left to say so.
    assert "--remote-debugging-port=0" in arguments
    assert "--proxy-server=socks5://proxy.example:1080" in arguments and not any("secret" in argument for argument in arguments)
    # It starts at an empty page, for there is more to tell it before it asks the site for anything.
    assert arguments[-1] == "about:blank" and profiles_left() == []


def test_a_browser_has_the_session_of_a_check_that_was_passed(quick: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    arguments, calls = tmp_path / "arguments.json", tmp_path / "calls.jsonl"
    fake_browser(tmp_path, monkeypatch, steps=[PLAYING], argv_log=str(arguments), call_log=str(calls))
    cookies = (
        SiteCookie("cf_clearance", "good", ".site.example", "/", FAR, True, True),
        SiteCookie("site", "abc", "site.example", "/watch"),
        SiteCookie("old", "gone", "site.example", "/", 1.0),
    )
    look(PAGE, chosen_browser(), VerifiedSession("site.example", cookies, "The owner's own browser"))
    # It introduces itself as the one that passed the check, and has its cookies before it asks for the page.
    assert "--user-agent=The owner's own browser" in json.loads(arguments.read_text(encoding="utf-8"))
    given = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
    names = [name for name, _ in given]
    assert names.index("Storage.setCookies") < names.index("Page.navigate") and "Browser.getVersion" not in names
    assert given[names.index("Storage.setCookies")][1]["cookies"] == [
        {"name": "cf_clearance", "value": "good", "path": "/", "secure": True, "httpOnly": True, "expires": FAR, "domain": ".site.example"},
        # Given with a domain, it would be one for the subdomains too.
        {"name": "site", "value": "abc", "path": "/watch", "secure": False, "httpOnly": False, "url": "http://site.example/watch"},
    ]


def test_a_browser_that_does_not_open_the_page_says_so(quick: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_pages, "window_agent", lambda browser: "")
    fake_browser(tmp_path, monkeypatch, steps=[{**BEFORE, "refuses": "net::ERR_NAME_NOT_RESOLVED"}])
    with pytest.raises(DevToolsError, match="ERR_NAME_NOT_RESOLVED"):
        look(PAGE, chosen_browser())
    # Closed while the page still loads.
    fake_browser(tmp_path, monkeypatch, steps=[{"page": told(PAGE, loaded=False)}], exit_after=1.5)
    with pytest.raises(DevToolsError, match="中途關閉|一啟動就結束"):
        look(PAGE, chosen_browser())
    fake_browser(tmp_path, monkeypatch, exit_at_once=True)
    with pytest.raises(DevToolsError):
        look(PAGE, chosen_browser())
    with pytest.raises(DevToolsError):
        look(PAGE, Browser("Chrome", tmp_path / "removed.exe"))
    assert profiles_left() == []


@pytest.mark.parametrize("address", ["https://www.youtube.com/watch?v=abc123def45", "https://youtu.be/abc123def45", "https://www.netflix.com/watch/1", "file:///C:/Windows/win.ini", "--headless", ""])
def test_only_a_page_that_may_be_looked_at_is_opened(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    opened: list[Any] = []
    monkeypatch.setattr(browser_pages, "launch", lambda *args: opened.append(args))
    with pytest.raises(ValueError):
        look(address, Browser("Chrome", Path("chrome")))
    assert not opened


def test_a_look_waits_for_the_one_before_it_unless_it_is_told_to_stop(quick: None, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[Any] = []
    monkeypatch.setattr(browser_pages, "launch", lambda *args: opened.append(args))
    asked = iter([False, False, True])
    with browser_pages._looking:
        assert look(PAGE, Browser("Chrome", Path("chrome")), should_stop=lambda: next(asked)).leads() == []
    assert not opened


def test_a_look_in_detail_ends_with_what_the_page_is_made_of_and_its_errors(quick: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_browser(tmp_path, monkeypatch, steps=[{**BEFORE, "describe": DESCRIBED}, {**PLAYING, "describe": {**DESCRIBED, "covers": []}, "errors": ERRORS}])
    lines: list[str] = []
    sight = look(PAGE, chosen_browser(), say=lines.append, detail=True)
    assert [lead.address for lead in sight.leads()] == [MASTER, PLAYER]
    assert [line for line in lines if line.startswith("──")] == ["── 按第一下之前，網頁的樣子 ──", "── 最後，網頁的樣子 ──", "── 網頁自己的錯誤訊息 ──"]
    last = lines[lines.index("── 最後，網頁的樣子 ──") :]
    assert last[2] == "蓋在網頁上的東西（固定或浮在上面，佔畫面五分之一以上）：沒有" and last[-len(TROUBLES) :] == TROUBLES
    # Without it there is no more to a look than what went on.
    lines.clear()
    look(PAGE, chosen_browser(), say=lines.append)
    assert [line[:11] for line in lines] == ["  第 1 次按下播放", "  目前找到：http"[:11]]


@pytest.mark.parametrize("linger", [0, 1.0], ids=["at once", "a moment after its connection"])
def test_a_window_is_a_browser_with_a_window_that_is_not_told_how_to_introduce_itself(quick: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linger: float) -> None:
    arguments, calls = tmp_path / "arguments.json", tmp_path / "calls.jsonl"
    fake_browser(tmp_path, monkeypatch, steps=[{"page": told(PAGE, loaded=False)}], argv_log=str(arguments), call_log=str(calls), exit_after=1.5, linger=linger)
    # Closed by whoever has it, while it looks: what it saw is the look, and not a failure as that of a hidden one is.
    sight = look(PAGE, chosen_browser(), VerifiedSession("site.example", (), "The owner's own browser"), window=True)
    assert sight.leads() == [] and profiles_left() == []
    given = json.loads(arguments.read_text(encoding="utf-8"))
    # One like any other that a person uses: nothing about it is as in a hidden one, and it is told its port, without which
    # it would declare to every page that a program runs it.
    assert not set(given) & (set(browser_pages.HIDDEN_ARGUMENTS) - {"--window-size=1280,900"}) and not any(argument.startswith("--user-agent") for argument in given)
    assert "--window-size=1280,900" in given and given[-1] == "about:blank"
    port = next(argument.partition("=")[2] for argument in given if argument.startswith("--remote-debugging-port="))
    assert int(port) > 0
    # Nor is it asked how it names itself, which is what a browser without a window is for.
    assert "Browser.getVersion" not in [json.loads(line)[0] for line in calls.read_text(encoding="utf-8").splitlines()]


def test_what_a_look_found_comes_with_how_it_was_asked_for(quick: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said = {"Origin": "https://player.example", "User-Agent": AGENT}
    seen = {**PLAYING, "tells": asking(MASTER, PLAYER, said)}
    fake_browser(tmp_path, monkeypatch, steps=[BEFORE, seen])
    # For the stream, and not for the page that its player is in.
    assert look(PAGE, chosen_browser()).requests == {MASTER: BrowserRequest(tuple(said.items()))}
    # The page asks once more when it was not seen, and what the browser answers itself is known by what it was had to say.
    fake_browser(tmp_path, monkeypatch, steps=[BEFORE, PLAYING])
    assert look(PAGE, chosen_browser()).requests == {MASTER: BrowserRequest((("User-Agent", AGENT),))}
    fake_browser(tmp_path, monkeypatch, steps=[BEFORE, {**PLAYING, "asks": None}])
    assert look(PAGE, chosen_browser()).requests == {MASTER: BrowserRequest((("Accept", "*/*"), ("Origin", "https://player.example")))}
    # A look that is told to stop has it ask for nothing.
    calls = tmp_path / "calls.jsonl"
    fake_browser(tmp_path, monkeypatch, steps=[PLAYING], call_log=str(calls))
    began = time.monotonic()
    look(PAGE, chosen_browser(), should_stop=lambda: calls.exists() and "/* look */" in calls.read_text(encoding="utf-8") and time.monotonic() - began > 0)
    assert "/* ask */" not in calls.read_text(encoding="utf-8") and profiles_left() == []


def test_a_window_that_is_closed_as_soon_as_the_video_plays_was_seen_all_the_same(quick: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said = {"Origin": "https://player.example", "User-Agent": AGENT}
    # Its owner is quicker than the look, which waits for what may follow.
    monkeypatch.setattr(browser_pages, "SETTLE_SECONDS", 30.0)
    fake_browser(tmp_path, monkeypatch, steps=[{**PLAYING, "tells": asking(MASTER, PLAYER, said)}], exit_after=1.5)
    sight = look(PAGE, chosen_browser(), window=True)
    assert [lead.address for lead in sight.leads()] == [MASTER, PLAYER] and sight.requests == {MASTER: BrowserRequest(tuple(said.items()))} and profiles_left() == []


def test_a_window_that_cannot_open_the_page_or_does_not_answer_is_a_failure(quick: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_browser(tmp_path, monkeypatch, steps=[{**BEFORE, "refuses": "net::ERR_NAME_NOT_RESOLVED"}])
    with pytest.raises(DevToolsError, match="ERR_NAME_NOT_RESOLVED"):
        look(PAGE, chosen_browser(), window=True)
    fake_browser(tmp_path, monkeypatch, exit_at_once=True)
    with pytest.raises(DevToolsError):
        look(PAGE, chosen_browser(), window=True)

    def unanswered(*_: Any) -> None:
        raise NoAnswer("Target.getTargets: no answer")

    # One that is still there was not closed by whoever has it.
    fake_browser(tmp_path, monkeypatch, steps=[BEFORE])
    monkeypatch.setattr(browser_pages, "watch", unanswered)
    monkeypatch.setattr(browser_pages, "ended_soon", lambda process: False)
    with pytest.raises(NoAnswer):
        look(PAGE, chosen_browser(), window=True)
    assert profiles_left() == []


# Run by itself


def test_what_a_look_showed_is_told_without_the_keys_in_its_addresses(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    sight = Sight()
    sight.presses = 3
    for document in pages(told(PAGE), CAM, embedded(PLAYER, video(FED, 7200), video(FILE), asked=[MASTER + "?key=secret"])):
        sight.add(document)
    asked: list[Any] = []
    monkeypatch.setattr(verification, "known_browsers", lambda: [Browser("Chrome", Path("chrome"))])
    monkeypatch.setattr(browser_pages, "look", lambda *arguments: asked.append(arguments) or sight)
    assert browser_pages.main([PAGE]) == 0 and asked == [(PAGE, Browser("Chrome", Path("chrome")))]
    said = capsys.readouterr().out
    assert "用Chrome打開網頁" in said and "按了 3 次播放" in said and "secret" not in said
    assert f"  串流或檔案（2:00:00）{MASTER}?…\n  內嵌網頁（2:00:00）{PLAYER}\n" in said
    assert "  300×250，影片：直播，串流清單：1 個　https://cam.example/live\n" in said and "  800×450，影片：2:00:00、長度不明，串流清單：1 個" in said
    # A check is told of by the name of its site.
    sight = Sight()
    sight.add(pages(told(PAGE, checked=True))[0])
    assert browser_pages.main([PAGE]) == 1
    said = capsys.readouterr().out
    assert "site.example 要求真人驗證" in said and "沒有找到影片" in said


def test_the_command_can_say_more_and_can_open_a_window(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(verification, "known_browsers", lambda: [Browser("Chrome", Path("chrome"))])
    monkeypatch.setattr(browser_pages, "unavailable_reason", lambda: "")
    asked: list[Any] = []
    monkeypatch.setattr(browser_pages, "look", lambda *arguments, **options: asked.append((arguments, options)) or Sight())
    assert browser_pages.main([PAGE, "--detail"]) == 1
    (arguments, options) = asked.pop()
    assert arguments == (PAGE, Browser("Chrome", Path("chrome"))) and options["detail"] is True and options["window"] is False
    options["say"]("a line")
    said = capsys.readouterr().out
    assert "不開視窗" in said and "a line" in said
    assert browser_pages.main(["--window", PAGE]) == 1
    options = asked.pop()[1]
    assert options["window"] is True and options["detail"] is False and "自己按下播放" in capsys.readouterr().out
    # Neither is asked for: nothing is said of what goes on, and a look is made as it was.
    browser_pages.main([PAGE])
    assert asked.pop() == ((PAGE, Browser("Chrome", Path("chrome"))), {})
    # Nothing else is an option.
    capsys.readouterr()
    for arguments in ([PAGE, "--nope"], ["--window"], [PAGE, PAGE]):
        assert browser_pages.main(arguments) == 2 and "[--detail] [--window]" in capsys.readouterr().out and not asked


def test_a_window_is_not_opened_where_there_is_no_desktop(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(verification, "known_browsers", lambda: [Browser("Chrome", Path("chrome"))])
    monkeypatch.setattr(browser_pages, "unavailable_reason", lambda: verification.NO_DESKTOP_MESSAGE)
    opened: list[Any] = []
    monkeypatch.setattr(browser_pages, "look", lambda *arguments, **options: opened.append(arguments))
    assert browser_pages.main([PAGE, "--window"]) == 1 and verification.NO_DESKTOP_MESSAGE in capsys.readouterr().out and not opened
    # A browser without a window needs none.
    monkeypatch.setattr(browser_pages, "look", lambda *arguments, **options: Sight())
    assert browser_pages.main([PAGE]) == 1 and verification.NO_DESKTOP_MESSAGE not in capsys.readouterr().out


def test_a_look_that_found_nothing_says_how_to_find_out_why(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(verification, "known_browsers", lambda: [Browser("Chrome", Path("chrome"))])
    monkeypatch.setattr(browser_pages, "unavailable_reason", lambda: "")

    def said_of(telling: dict[str, Any], *options: str, so: Callable[[Sight], None] = lambda sight: None) -> str:
        sight = Sight()
        sight.presses = 6
        sight.add(pages(telling)[0])
        so(sight)
        monkeypatch.setattr(browser_pages, "look", lambda *arguments, **more: sight)
        browser_pages.main([PAGE, *options])
        return capsys.readouterr().out

    advice = "請加上 --detail 再執行一次"
    said = said_of(told(PAGE))
    assert "按了 6 次播放" in said and "沒有找到影片" in said and advice in said
    # Where the player was refused what it plays, that is why, and it takes a person to go on.
    def refused(sight: Sight) -> None:
        sight.refused[PLAY] = 1

    said = said_of(told(PAGE), so=refused)
    assert "site.example 在播放時要求真人驗證，所以播放器是空的。（https://site.example/api/play/?…）" in said and "請改用 --window" in said and advice not in said
    assert "請改用 --window" not in said_of(told(PAGE), "--window", so=refused)
    said = said_of(told(PAGE, video(FILE, 90)), so=refused)
    assert "要求真人驗證" not in said and "--window" not in said
    # Not where it did, nor where a check for a person is why, nor to who has done so.
    assert advice not in said_of(told(PAGE, video(FILE, 90))) and advice not in said_of(told(PAGE, checked=True))
    assert advice not in said_of(told(PAGE), "--detail")
    # Nor is it told how often play was pressed by somebody else.
    said = said_of(told(PAGE), "--window")
    assert advice not in said and "次播放" not in said


def test_why_there_was_no_look_is_told(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(verification, "known_browsers", lambda: [])
    assert browser_pages.main([PAGE]) == 1 and verification.NO_BROWSER_MESSAGE in capsys.readouterr().out
    monkeypatch.setattr(verification, "known_browsers", lambda: [Browser("Chrome", Path("not-there.exe"))])
    # A browser is not even started then.
    with monkeypatch.context() as run_so:
        run_so.setattr(verification, "runs_as_administrator", lambda: True)
        assert browser_pages.main([PAGE]) == 1 and capsys.readouterr().out == f"{verification.ADMINISTRATOR_MESSAGE}\n"
    monkeypatch.setattr(browser_pages, "_agents", {})
    for arguments, code, expected in (
        ([], 2, "用法"),
        (["site.example/watch/1"], 2, "用法"),
        (["https://youtu.be/abc123def45"], 1, "YouTube 由 App 直接下載"),
        ([PAGE], 1, "沒有順利打開這個網頁"),
    ):
        assert browser_pages.main(arguments) == code
        assert expected in capsys.readouterr().out


# With a real browser


class LocalPages:
    """A site on this machine, of pages given as text."""

    def __init__(self, host: str) -> None:
        pages: dict[str, tuple[str, str]] = {}
        guarded: dict[str, str] = {}
        asked: list[str] = []
        # What each request for a path said, names in lower case.
        said: dict[str, list[dict[str, str]]] = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                path = self.path.partition("?")[0]
                asked.append(path)
                said.setdefault(path, []).append({name.lower(): value for name, value in self.headers.items()})
                kind, text = pages.get(path, ("", ""))
                refused = path in guarded and "passed=yes" not in (self.headers.get("Cookie") or "")
                if refused:
                    kind, text = "text/html; charset=utf-8", guarded[path]
                self.send_response(403 if refused else 200 if kind else 404)
                if refused:
                    self.send_header("CF-Mitigated", "challenge")
                self.send_header("Content-Type", kind or "text/plain")
                self.send_header("Access-Control-Allow-Origin", "*")
                if kind == "application/octet-stream":
                    self.send_header("Content-Disposition", "attachment")
                self.send_header("Content-Length", str(len(text.encode())))
                self.end_headers()
                self.wfile.write(text.encode())

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.do_GET()

            def log_message(self, *args: object) -> None:
                pass

        self.pages, self.guarded, self.asked, self.said = pages, guarded, asked, said
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://{host}:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add(self, path: str, text: str, kind: str = "text/html; charset=utf-8") -> str:
        self.pages[path] = (kind, text)
        return self.address + path


@pytest.fixture(name="two_sites")
def two_sites_fixture() -> Iterator[tuple[LocalPages, LocalPages]]:
    """Two that a browser takes for sites of their own, and so runs apart."""
    sites = LocalPages("127.0.0.1"), LocalPages("localhost")
    yield sites
    for site in sites:
        site.server.shutdown()
        site.server.server_close()


@pytest.fixture(name="real_browser")
def real_browser_fixture(tmp_path: Path) -> Browser:
    real = verification.find_browser()
    if real is None:
        pytest.skip("no Chromium-based browser here")
    if sys.platform == "win32":
        return real
    # In a container it is run by root, whom it refuses otherwise.
    launcher = tmp_path / "browser"
    launcher.write_text(f'#!/bin/sh\nexec "{real.path}" --no-sandbox "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    return Browser(real.name, launcher)


STYLE = "<style>body{margin:0}.player{position:relative;width:800px;height:450px}.play{position:absolute;inset:0;margin:auto;width:80px;height:80px;background:red}iframe{border:0}</style>"
# A player's script: it is told where the stream is, asks for its playlist, and feeds a <video> two hours of nothing.
FEED = """
async function feed(video, playlist, seconds) {
  await fetch(playlist);
  const source = new MediaSource();
  video.src = URL.createObjectURL(source);
  source.onsourceopen = () => { source.addSourceBuffer('video/mp4; codecs="avc1.42c00b"'); source.duration = seconds; };
  video.play().catch(() => {});
}
"""


def said_of(sight: Sight, address: str) -> dict[str, str]:
    """How the browser asked for this address, by its own account."""
    return {name.lower(): value for name, value in sight.requests[address].headers}


def said_to(site: LocalPages, path: str) -> dict[str, str]:
    """What the first request for this path said, without what is of the one request alone."""
    return {name: value for name, value in site.said[path][0].items() if name not in ("host", "connection", "accept-encoding", "cookie", "range")}


@pytest.mark.browser
def test_a_real_browser_finds_the_stream_that_a_press_of_play_brings(two_sites: tuple[LocalPages, LocalPages], real_browser: Browser) -> None:
    """Needs Chrome, Edge or Brave on this machine, which is run without a window: pytest -m browser."""
    site, player = two_sites
    # Named as no playlist is, and known by its type.
    playlist = player.add("/secret/list.txt", "#EXTM3U\n", "application/vnd.apple.mpegurl")
    advertisement = player.add("/offer", "<title>Offer</title><h1>Buy</h1>")
    site.add("/setup.exe", "MZ", "application/octet-stream")
    embed = player.add(
        "/e/1",
        f"""<!doctype html>{STYLE}<div class=player><button class=play aria-label=Play></button></div><script>{FEED}
        document.querySelector("button").onclick = event => {{
          const video = document.createElement("video");
          video.style.cssText = "width:800px;height:450px";
          event.target.replaceWith(video);
          feed(video, "{playlist}", 7200);
        }};</script>""",
    )
    page = site.add(
        "/watch",
        f"""<!doctype html><title>A film</title>{STYLE}<div class=player><div class="play-button play"></div></div><script>
        let presses = 0;
        addEventListener("beforeunload", event => {{ event.preventDefault(); event.returnValue = "stay"; }});
        document.querySelector(".play").onclick = () => {{
          presses += 1;
          if (presses === 1) return alert("Hello");
          if (presses === 2) return location.assign("/setup.exe");
          if (presses === 3) return open("{advertisement}");
          document.querySelector(".player").innerHTML = '<iframe src="{embed}" width=800 height=450></iframe>';
        }};</script>""",
    )
    sight = look(page, real_browser)
    # A dialog, a download and an advertisement took a press each, and the player that the fourth brought the fifth.
    assert sight.leads() == [Lead(playlist, embed, seconds=7200, certain=True), Lead(embed, f"{site.address}/", True, 7200)]
    assert sight.presses == 5 and sight.documents[page].title == "A film" and "/offer" in player.asked and "/setup.exe" in site.asked
    # And how the player asked for it, which was once.
    assert said_of(sight, playlist) == said_to(player, "/secret/list.txt") and said_of(sight, playlist)["referer"] == embed
    assert player.asked.count("/secret/list.txt") == 1 and profiles_left() == []


@pytest.mark.browser
def test_a_real_browser_presses_the_player_and_neither_a_check_nor_a_preview(two_sites: tuple[LocalPages, LocalPages], real_browser: Browser) -> None:
    """Needs Chrome, Edge or Brave on this machine, which is run without a window: pytest -m browser."""
    site, _ = two_sites
    playlist = site.add("/master.m3u8", "#EXTM3U\n", "application/vnd.apple.mpegurl")
    # The player's video is within an element of the page's own making, and the pictures below have play buttons too.
    pictures = "".join(f"<div style='position:relative;width:320px;height:180px;float:left'><i class=play onclick=\"fetch('/wrong')\"></i>{number}</div>" for number in range(8))
    page = site.add(
        "/watch",
        f"""<!doctype html>{STYLE}<h1>A film</h1><div class=player><div class=play></div></div>{pictures}<script>{FEED}
        document.querySelector(".player .play").onclick = () => {{
          const own = document.createElement("own-player");
          const root = own.attachShadow({{mode: "open"}});
          root.innerHTML = '<video style="width:800px;height:450px"></video>';
          document.querySelector(".player").replaceChildren(own);
          feed(root.querySelector("video"), "{playlist}", 900);
        }};</script>""",
    )
    sight = look(page, real_browser)
    assert sight.leads() == [Lead(playlist, page, seconds=900, certain=True)] and sight.presses == 1 and "/wrong" not in site.asked
    check = site.add("/check", f"<title>Just a moment...</title>{STYLE}<script>window._cf_chl_opt = {{}}; onclick = () => fetch('/wrong');</script><div class=player><div class=play></div></div>")
    sight = look(check, real_browser)
    assert sight.check() == check and sight.presses == 0 and sight.leads() == [] and "/wrong" not in site.asked


@pytest.mark.browser
def test_a_real_browser_tells_how_a_player_asked_that_was_quicker_than_the_look(quick: None, two_sites: tuple[LocalPages, LocalPages], real_browser: Browser) -> None:
    """Needs Chrome, Edge or Brave on this machine, which is run without a window: pytest -m browser."""
    site, player = two_sites
    playlist = site.add("/master.m3u8", "#EXTM3U\n", "application/vnd.apple.mpegurl")
    # A page of another site, which is one of its own to the browser, and which asks for its stream as soon as it is there.
    embed = player.add(
        "/e/1",
        f"""<!doctype html><meta name="referrer" content="no-referrer">{STYLE}<video style="width:800px;height:450px"></video><script>{FEED}
        feed(document.querySelector("video"), "{playlist}", 900);</script>""",
    )
    page = site.add("/watch", f"<!doctype html>{STYLE}<iframe src='{embed}' width=800 height=450></iframe>")
    sight = look(page, real_browser)
    assert sight.leads()[0] == Lead(playlist, embed, seconds=900, certain=True)
    # Whether it was seen or had to be asked for once more, it is what the site was told by the player itself.
    said = said_of(sight, playlist)
    assert said == said_to(site, "/master.m3u8") and "referer" not in said and said["origin"] == player.address and "HeadlessChrome" not in said["user-agent"]
    assert profiles_left() == []


PAGE_WITH_A_GATE = """<!doctype html><title>A film</title><style>body{margin:0}.video-player{width:800px;height:450px}.responsive-player{position:relative;width:800px;height:450px}
.loader{display:none}.play-button{position:absolute;inset:0;margin:auto;width:80px;height:80px;background:red}
#gate{position:fixed;inset:0;z-index:99;background:#000c;color:#fff}</style>
<div class=video-player><div class=responsive-player><div class=loader>loading video</div><div class=play-button></div></div></div>
<div id=gate>Are you over 18? Enter</div><script>
document.querySelector(".play-button").onclick = () => fetch("/wrong");
document.getElementById("gate").onclick = () => fetch("/gate");
fetch("/api/embed?key=secret");
fetch("/refused?key=secret");
setTimeout(() => decode("secret"));</script><iframe name=banner width=300 height=250></iframe>"""


@pytest.mark.browser
def test_a_real_browser_tells_where_it_pressed_and_what_covers_the_player(quick: None, two_sites: tuple[LocalPages, LocalPages], real_browser: Browser) -> None:
    """Needs Chrome, Edge or Brave on this machine, which is run without a window: pytest -m browser."""
    site, _ = two_sites
    site.add("/api/embed", "{}", "application/json")
    page = site.add("/watch", PAGE_WITH_A_GATE)
    lines: list[str] = []
    sight = look(page, real_browser, say=lines.append, detail=True)
    # What covers the player took the presses, and the player had none.
    assert sight.leads() == [] and sight.presses == browser_pages.PRESS_LIMIT and site.asked.count("/gate") == sight.presses and "/wrong" not in site.asked
    # How big the page is depends on the browser.
    size = re.sub(r"^瀏覽器的畫面 (\d+×\d+)，.*", r"\1", lines[1])
    host = site.address.partition("//")[2]
    assert f"選中 div.play-button 80×80，那一點上是 div#gate {size}" in next(line for line in lines if line.startswith("  第 1 次按下播放"))
    expected = [
        f"瀏覽器的畫面 {size}，navigator.webdriver：true",
        "蓋在網頁上的東西（固定或浮在上面，佔畫面五分之一以上）：",
        f"  div#gate {size}，fixed，z-index 99，文字「Are you over 18? Enter」",
        "選來按的播放器，裡面有：",
        "  div.responsive-player 800×450",
        "    div.loader 0×0（看不到），文字「loading video」",
        "    div.play-button 80×80",
        "沒有選的，名稱像播放器的東西和內嵌網頁：",
        "  div.video-player 800×450",
        "  iframe 304×254",
        "網頁要過的東西（只列路徑，沒有圖片和樣式表）：",
    ]
    for title in ("按第一下之前，網頁的樣子", "最後，網頁的樣子"):
        begins = lines.index(f"── {title} ──") + 1
        assert lines[begins : begins + len(expected)] == expected
        # In the order that they were answered in, which is not always the same.
        assert {f"  fetch {host}/api/embed", f"  fetch {host}/refused → 404"} <= set(lines[begins + len(expected) :][:3])
    # Its own errors, from before anybody asked for them.
    errors = lines[lines.index("── 網頁自己的錯誤訊息 ──") + 1 :]
    assert any("ReferenceError: decode is not defined" in line for line in errors) and any("404" in line and f"{host}/refused?…" in line for line in errors)
    assert "secret" not in "\n".join(lines) and profiles_left() == []


@pytest.mark.browser
def test_a_real_browser_in_a_window_is_left_to_its_owner(quick: None, two_sites: tuple[LocalPages, LocalPages], real_browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    """Needs Chrome, Edge or Brave on this machine. The browser is run without a window here, as the page plays by itself
    where its owner would have pressed: pytest -m browser."""
    site, _ = two_sites
    playlist = site.add("/master.m3u8", "#EXTM3U\n", "application/vnd.apple.mpegurl")
    monkeypatch.setattr(browser_pages, "WINDOW_ARGUMENTS", ("--headless=new", "--window-size=1280,900", "--deny-permission-prompts", "--autoplay-policy=no-user-gesture-required"))
    page = site.add(
        "/watch",
        f"""<!doctype html>{STYLE}<div class=player><div class=play></div><video style="width:800px;height:450px"></video></div><script>{FEED}
        document.querySelector(".play").onclick = () => fetch("/wrong");
        setTimeout(() => feed(document.querySelector("video"), "{playlist}", 900), 1500);</script>""",
    )
    lines: list[str] = []
    sight = look(page, real_browser, say=lines.append, window=True)
    assert sight.leads() == [Lead(playlist, page, seconds=900, certain=True)] and sight.presses == 0 and "/wrong" not in site.asked
    assert lines == [f"  目前找到：{site.address}/master.m3u8"] and profiles_left() == []


@pytest.mark.browser
def test_a_real_browser_is_led_to_the_check_in_the_place_of_what_the_player_asks_for(
    quick: None, two_sites: tuple[LocalPages, LocalPages], real_browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Needs Chrome, Edge or Brave on this machine. The browser is run without a window here, and the site's pages do by
    themselves what a person would, once in a window: pytest -m browser."""
    site, _ = two_sites
    playlist = site.add("/master.m3u8", "#EXTM3U\n", "application/vnd.apple.mpegurl")
    api = site.add("/api/play", "{}", "application/json")
    site.guarded["/api/play"] = """<title>Just a moment...</title><script>window._cf_chl_opt = {};
        setTimeout(() => { document.cookie = "passed=yes; path=/"; location.reload(); }, 700);</script>"""
    page = site.add(
        "/watch",
        f"""<!doctype html>{STYLE}<div class=player><div class=play></div></div><script>{FEED}
        async function start() {{
          document.querySelector(".player").innerHTML = '<video style="width:800px;height:450px"></video>';
          const answer = await fetch("/api/play", {{method: "POST"}});
          if (answer.ok) feed(document.querySelector("video"), "{playlist}", 900);
        }}
        document.querySelector(".play").onclick = start;
        if (location.search === "?person") setTimeout(start, 700);</script>""",
    )
    # Nobody is there to pass it: the first press is the last, and the look says why.
    sight = look(page, real_browser)
    assert sight.refusal() == api and sight.presses == 1 and sight.leads() == [] and sight.check() == ""
    monkeypatch.setattr(browser_pages, "WINDOW_ARGUMENTS", ("--headless=new", "--window-size=1280,900", "--deny-permission-prompts", "--autoplay-policy=no-user-gesture-required"))
    lines: list[str] = []
    sight = look(page + "?person", real_browser, say=lines.append, window=True)
    assert sight.leads() == [Lead(playlist, page + "?person", seconds=900, certain=True)] and sight.presses == 0 and sight.refusal() == ""
    assert [line[:14] for line in lines] == ["  網站在播放時要求真人驗證（"[:14], "  回到原本的網頁了，請再按一次播放。"[:14], "  目前找到：http://127"[:14]]
    assert profiles_left() == []


@pytest.mark.browser
def test_a_real_browser_keeps_a_page_of_the_outside_from_this_machine(
    quick: None, two_sites: tuple[LocalPages, LocalPages], real_browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Needs Chrome, Edge or Brave on this machine, which is run without a window: pytest -m browser. The app has no guard
    of its own for this: a page that is looked at without anybody watching is to get no further than in the owner's own
    browser."""
    site, inside = two_sites
    page = site.add(
        "/watch",
        f"""<!doctype html><script>
        const at = "{inside.address}";
        fetch(at + "/fetch", {{mode: "no-cors"}}).catch(() => {{}});
        fetch(at + "/post", {{method: "POST", mode: "no-cors", body: "x"}}).catch(() => {{}});
        new Image().src = at + "/image.png";
        try {{ new WebSocket(at.replace("http", "ws") + "/socket"); }} catch (error) {{}}
        const frame = document.createElement("iframe"); frame.src = at + "/frame"; document.documentElement.append(frame);
        fetch("/ran");</script>""",
    )
    # Both sites are this machine's, and so one may ask the other.
    look(page, real_browser)
    assert {"/fetch", "/post", "/image.png", "/frame"} <= set(inside.asked)
    inside.asked.clear()
    site.asked.clear()
    # One that browsers take for a site of the outside, by a switch that they have for tests, may not.
    port = site.address.rpartition(":")[2]
    monkeypatch.setattr(browser_pages, "HIDDEN_ARGUMENTS", (*browser_pages.HIDDEN_ARGUMENTS, f"--ip-address-space-overrides=127.0.0.1:{port}=public"))
    look(page, real_browser)
    assert "/ran" in site.asked and inside.asked == []
