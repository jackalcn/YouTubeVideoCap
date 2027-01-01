"""Facebook's and Instagram's links: told for theirs whatever their shape, cleaned of what the sites' share buttons add,
their failures put in words, and the login among the cookies told of without a cookie's value ever being shown.

Every address, ID and cookie here is made up, and nothing is asked of either site: links are read as text, and yt-dlp's
part is played by a stand-in."""

from __future__ import annotations

import http.cookiejar
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
import yt_dlp

import videocap.inspector as inspector
from test_inspector import PLAYABLE, OfflineYDL, offline_ydl  # noqa: F401
from videocap.config import EXPIRED_LOGIN_MESSAGE, NO_KNOWN_LOGIN_MESSAGE
from videocap.downloader import login_in_use, run_download
from videocap.errors import (
    ANONYMOUS_LIMIT,
    LOGIN,
    LOGIN_MISSING,
    LOGIN_NO_LONGER_VALID,
    LOGIN_NOT_IN_COOKIES,
    LOGIN_OR_A_BROWSER,
    LOGIN_PRESENT,
    LOGIN_REFUSED_ANYWAY,
    LOGIN_STALE,
    NO_LOGIN,
    UNREADABLE_LINK,
    add_login_advice,
    failure_kind,
    humanize_ytdlp_error,
    with_site,
)
from videocap.options import AccessLimits, DownloadOptions, options_from_spec
from videocap.page_streams import holds_no_video
from videocap.settings import DownloadSettings, JobSpec
from videocap.sites import LOGIN_COOKIES, has_own_extractor, link_kind, site_label, site_login, site_of_host, site_of_url, strip_tracking
from videocap.ui.find import may_need_a_browser
from videocap.urls import describe_url_counts, parse_links


WATCH_LINK = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
REEL = "https://www.facebook.com/reel/1234567890123456"
FB_VIDEO = "https://www.facebook.com/watch/?v=1234567890123456"
FB_SHARE = "https://www.facebook.com/share/v/1AbCdEfGhI/"
FB_PHOTO = "https://www.facebook.com/photo/?fbid=123456789&set=a.1234"
IG_POST = "https://www.instagram.com/p/C1a2b3c4d5e/"
IG_REEL = "https://www.instagram.com/reel/C1a2b3c4d5e/"
IG_SHARE = "https://www.instagram.com/share/reel/BAbCdEfGhI"
# What yt-dlp adds to a failure for want of a login.
COOKIES_ADVICE = (
    "Use --cookies-from-browser or --cookies for the authentication. "
    "See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp  for how to manually pass cookies"
)
FOLLOWERS_ONLY = f"ERROR: [Instagram] C1a2b3c4d5e: This content is only available for registered users who follow this account. {COOKIES_ADVICE}"
STALE_WARNING = "The provided Instagram account cookies are no longer valid"
# No cookie's value may show anywhere: on the page, in a failure's words, or in what a test prints.
SECRET = "made-up-cookie-value-9f3a"
# Noon on the first day of 2100, which is that day in every time zone.
FAR = 4102488000
LONG_AGO = 1000000000
INSTALL = "請到「系統」頁安裝模擬瀏覽器後再試。"


# Whose link it is


@pytest.mark.parametrize(
    ("host", "site"),
    [
        ("www.facebook.com", "Facebook"),
        ("facebook.com", "Facebook"),
        ("m.facebook.com", "Facebook"),
        ("fb.watch", "Facebook"),
        ("www.instagram.com", "Instagram"),
        ("WWW.Instagram.com", "Instagram"),
        ("instagr.am", "Instagram"),
        ("notfacebook.com", ""),
        ("facebook.com.evil.example", ""),
        ("fb.watch.evil.example", ""),
        ("www.youtube.com", ""),
        ("example.com", ""),
        ("", ""),
    ],
)
def test_a_host_says_whether_a_link_is_facebooks_or_instagrams(host: str, site: str) -> None:
    assert site_of_host(host) == site


@pytest.mark.parametrize(
    ("link", "site"),
    [
        (FB_SHARE, "Facebook"),
        ("https://www.facebook.com/share/r/1AbCdEfGhI/", "Facebook"),
        ("https://www.facebook.com/share/p/1AbCdEfGhI/", "Facebook"),
        ("https://fb.watch/aBcDeFgHiJ/", "Facebook"),
        (IG_SHARE, "Instagram"),
        ("https://www.instagram.com/share/p/BAbCdEfGhI", "Instagram"),
        ("https://instagr.am/p/C1a2b3c4d5e/", "Instagram"),
        # A page of the site that is no video's: still the site's, and told so when it fails.
        (FB_PHOTO, "Facebook"),
        # The shapes yt-dlp has an extractor for, as before.
        (REEL, "Facebook"),
        (FB_VIDEO, "Facebook"),
        (IG_POST, "Instagram"),
        (IG_REEL, "Instagram"),
    ],
)
def test_a_link_of_these_sites_is_the_sites_own_and_no_ordinary_page(link: str, site: str) -> None:
    assert link_kind(link) == "known"
    assert site_of_url(link) == site


@pytest.mark.parametrize("link", ["https://notfacebook.com/share/v/1AbCdEfGhI/", "https://facebook.com.evil.example/share/v/1AbCdEfGhI/"])
def test_a_host_that_only_looks_like_one_of_them_is_an_ordinary_page(link: str) -> None:
    assert link_kind(link) == "page"
    assert site_of_url(link).endswith("（一般網頁）")


def test_inside_another_page_only_what_yt_dlp_reads_is_a_video_of_these_sites() -> None:
    """A link that someone pastes is the site's by its host. What a page embeds is another matter: its like button and
    its "find us" box are the site's too, and hold no video."""
    plugin_video = "https://www.facebook.com/plugins/video.php?href=https%3A%2F%2Fwww.facebook.com%2Fsomeone%2Fvideos%2F1234567890123456%2F"
    for address in (REEL, FB_VIDEO, plugin_video, IG_POST, f"{IG_POST}embed/", "https://www.youtube.com/embed/jNQXAC9IVRw"):
        assert has_own_extractor(address), address
    boxes = (
        "https://www.facebook.com/plugins/page.php?href=https%3A%2F%2Fwww.facebook.com%2Fsomepage&tabs=timeline",
        "https://www.facebook.com/plugins/like.php?href=https%3A%2F%2Fsite.example%2Fwatch%2F1",
        FB_SHARE,
        IG_SHARE,
    )
    for address in boxes:
        assert link_kind(address) == "known" and not has_own_extractor(address), address
    assert not has_own_extractor("https://site.example/player.html") and not has_own_extractor("https://site.example/clip.mp4")


def test_what_read_the_link_names_the_site_unless_it_reads_any_page() -> None:
    # The extractor that reads any page is the one that follows a share link.
    assert site_label("generic", FB_SHARE) == "Facebook"
    assert site_label("", IG_SHARE) == "Instagram"
    assert site_label("Facebook", "") == "Facebook"
    assert site_label("Vimeo", FB_SHARE) == "Vimeo"
    # A file is a file, wherever it is kept.
    assert site_label("generic", "https://www.facebook.com/files/clip.mp4") == "www.facebook.com（直接連結）"


# What the sites add to a link


@pytest.mark.parametrize(
    ("link", "cleaned"),
    [
        (f"{REEL}?mibextid=AbC123&rdid=xYz&share_url=https%3A%2F%2Fwww.facebook.com%2Fshare%2Fr%2FAbC%2F", REEL),
        (f"{FB_SHARE}?mibextid=AbC123", FB_SHARE),
        ("https://fb.watch/aBcDeFgHiJ/?mibextid=AbC123", "https://fb.watch/aBcDeFgHiJ/"),
        # An index after the name, as the site writes it and as a browser's address bar encodes it.
        (f"{REEL}?__cft__[0]=AZx-1&__tn__=%2CO%2CP-R", REEL),
        (f"{REEL}?__cft__%5B0%5D=AZx-1&__xts__%5B0%5D=68.ARx", REEL),
        (f"{REEL}?__cft__%5b0%5d=AZx-1&__xts__[0]=68.ARx&__tn__=H-R", REEL),
        (f"{REEL}?__CFT__%5B1%5D=AZx-1", REEL),
        # What names the video stays, in the order and the spelling it came in.
        ("https://www.facebook.com/watch/?ref=saved&v=1234567890123456&sfnsn=mo", FB_VIDEO),
        (
            "https://m.facebook.com/story.php?story_fbid=123456789&id=987654321&mibextid=AbC123&__cft__[0]=AZx",
            "https://m.facebook.com/story.php?story_fbid=123456789&id=987654321",
        ),
        (f"{FB_PHOTO}&__cft__%5B0%5D=AZx&__tn__=EH-R", FB_PHOTO),
        (
            "https://www.facebook.com/plugins/video.php?href=https%3A%2F%2Fwww.facebook.com%2Fpage%2Fvideos%2F123%2F&show_text=0",
            "https://www.facebook.com/plugins/video.php?href=https%3A%2F%2Fwww.facebook.com%2Fpage%2Fvideos%2F123%2F&show_text=0",
        ),
        (f"{IG_POST}?img_index=2&igsh=MWabc123&utm_source=ig_web_copy_link", IG_POST),
        (f"{IG_REEL}?igshid=MWabc123", IG_REEL),
        (REEL, REEL),
    ],
)
def test_what_the_sites_add_to_a_shared_link_is_taken_off(link: str, cleaned: str) -> None:
    assert strip_tracking(link) == cleaned
    assert parse_links(link, other_sites=True).urls == [cleaned]


@pytest.mark.parametrize(
    "link",
    [
        "https://example.com/watch?mibextid=AbC&ref=home&rdid=1&__cft__[0]=x&__cft__%5B0%5D=y&__tn__=z&img_index=2",
        # One site's names are not the other's.
        f"{IG_POST}?ref=home&mibextid=AbC&__cft__[0]=x",
        f"{REEL}?img_index=2",
    ],
)
def test_the_same_names_mean_whatever_another_site_says(link: str) -> None:
    assert strip_tracking(link) == link


def test_one_video_shared_three_ways_is_one_link() -> None:
    found = parse_links(f"{REEL}?mibextid=AbC\n{REEL}?__cft__%5B0%5D=AZx&__tn__=R\n{REEL}", other_sites=True)
    assert found.urls == [REEL]


def test_a_share_link_among_other_links_does_not_wait_as_an_ordinary_page_does() -> None:
    page = "https://example.com/article"
    found = parse_links(f"{WATCH_LINK}\n{FB_SHARE}\nhttps://fb.watch/aBcDeFgHiJ/\n{IG_SHARE}\n{page}", other_sites=True)
    assert found.urls == [WATCH_LINK, FB_SHARE, "https://fb.watch/aBcDeFgHiJ/", IG_SHARE]
    assert found.pages == [page]
    assert describe_url_counts(found.urls) == "1 部影片、Facebook 2 個連結、Instagram 1 個連結"


def test_a_visitor_still_gets_neither_site() -> None:
    found = parse_links(f"{WATCH_LINK}\n{FB_SHARE}\n{IG_REEL}")
    assert found.urls == [WATCH_LINK]
    assert found.blocked == [FB_SHARE, IG_REEL]


# What a failure is told as


def hint_of(message: str, url: str) -> str:
    """The app's words, without the original quoted after them."""
    return humanize_ytdlp_error(message, url).partition("（原始訊息：")[0]


@pytest.mark.parametrize(
    ("message", "url", "expected", "kind"),
    [
        ("ERROR: [Instagram] C1a2b3c4d5e: There is no video in this post", IG_POST, "這則 Instagram 貼文裡沒有影片（只有照片）", "no_video_in_post"),
        (
            "ERROR: [Instagram] C1a2b3c4d5e: The webpage request was redirected to the login page. "
            f"You have exceeded the rate-limit for accessing posts anonymously. {COOKIES_ADVICE}",
            IG_REEL,
            "Instagram 限制了沒有登入的存取次數",
            ANONYMOUS_LIMIT,
        ),
        (FOLLOWERS_ONLY, IG_POST, "Instagram 需要登入才能下載這部影片", LOGIN),
        (
            "ERROR: [instagram:user] someuser: Unable to extract user id; please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= ",
            "https://www.instagram.com/someuser/",
            "Instagram 的帳號頁面列不出影片",
            "profile_listing",
        ),
        (
            f"ERROR: [instagram:user] someuser: Unable to download JSON metadata: HTTP Error 401: Unauthorized. {COOKIES_ADVICE}",
            "https://www.instagram.com/someuser/",
            "Instagram 的帳號頁面列不出影片",
            "profile_listing",
        ),
        (
            'ERROR: [facebook] 1234567890123456: The video is not available, Facebook said: "This content isn\'t available right now"',
            FB_VIDEO,
            "Facebook 表示這部影片無法觀看",
            "site_says_unavailable",
        ),
        # Where a share link led, when that was the site's login page.
        ("ERROR: Unsupported URL: https://www.facebook.com/login/?next=https%3A%2F%2Fwww.facebook.com%2Fshare%2Fv%2F1AbCdEfGhI%2F", FB_SHARE, "Facebook 需要登入才能下載這部影片", LOGIN),
        ("ERROR: Unsupported URL: https://m.facebook.com/login.php?next=x", "https://fb.watch/aBcDeFgHiJ/", "Facebook 需要登入才能下載這部影片", LOGIN),
        ("ERROR: Unsupported URL: https://www.facebook.com/checkpoint/?next=x", FB_SHARE, "Facebook 需要登入才能下載這部影片", LOGIN),
        ("ERROR: Unsupported URL: https://www.instagram.com/accounts/login/?next=%2Fshare%2Freel%2FBAbCdEfGhI", IG_SHARE, "Instagram 需要登入才能下載這部影片", LOGIN),
        # A page of the site that is no video's, and a share link that led nowhere.
        (f"ERROR: Unsupported URL: {FB_PHOTO}", FB_PHOTO, "Facebook 的這種連結無法下載", "unsupported_page"),
        ("ERROR: Unsupported URL: https://fb.watch/aBcDeFgHiJ/", "https://fb.watch/aBcDeFgHiJ/", "Facebook 的這種連結無法下載", "unsupported_page"),
        (f"ERROR: Unsupported URL: {IG_SHARE}", IG_SHARE, "Instagram 的這種連結無法下載", "unsupported_page"),
        ("ERROR: No suitable extractor found for URL https://www.instagram.com/someuser/tagged/", "https://www.instagram.com/someuser/tagged/", "Instagram 的這種連結無法下載", "unsupported_page"),
        # A share link is read by the extractor that reads any page, and the site is still named.
        ("ERROR: [generic] Unable to download webpage: HTTP Error 403: Forbidden (caused by <HTTPError 403: Forbidden>)", FB_SHARE, "Facebook 拒絕了下載請求", "http_403"),
    ],
)
def test_a_failure_on_these_sites_is_put_in_words(message: str, url: str, expected: str, kind: str) -> None:
    told = humanize_ytdlp_error(message, url)
    assert hint_of(message, url).startswith(expected)
    # The original is still there to be pasted back.
    assert "（原始訊息：" in told
    # Told once, it is still known for what it was.
    assert failure_kind(message) == kind and failure_kind(told) == kind


def test_other_sites_pages_are_told_as_before() -> None:
    message = "ERROR: Unsupported URL: https://example.com/login/?next=x"
    assert hint_of(message, "https://example.com/watch").startswith("這個網址裡找不到可以下載的影片")
    assert failure_kind(message) == UNREADABLE_LINK
    assert hint_of("ERROR: Unsupported URL: https://www.youtube.com/feed/library", "https://www.youtube.com/feed/library").startswith("無法辨識這個網址")
    assert hint_of("ERROR: [vimeo] 76979871: There is no video in this post", "https://vimeo.com/76979871").startswith("這則 Vimeo 貼文裡沒有影片")


# The login that was given


@pytest.mark.parametrize(
    ("state", "said", "unsaid"),
    [
        (NO_LOGIN, [], [LOGIN_NOT_IN_COOKIES, LOGIN_REFUSED_ANYWAY, LOGIN_NO_LONGER_VALID]),
        (LOGIN_MISSING, [LOGIN_NOT_IN_COOKIES], [LOGIN_REFUSED_ANYWAY, LOGIN_NO_LONGER_VALID]),
        (LOGIN_PRESENT, [LOGIN_REFUSED_ANYWAY], [LOGIN_NOT_IN_COOKIES, LOGIN_NO_LONGER_VALID]),
        (LOGIN_STALE, [LOGIN_NO_LONGER_VALID], [LOGIN_NOT_IN_COOKIES, LOGIN_REFUSED_ANYWAY]),
    ],
)
def test_a_failure_for_want_of_a_login_says_what_the_cookies_held(state: str, said: list[str], unsaid: list[str]) -> None:
    told = humanize_ytdlp_error(FOLLOWERS_ONLY, IG_POST)
    advised = add_login_advice(told, "Instagram", state)
    assert advised.startswith(told)
    for template in said:
        assert with_site(template, "Instagram") in advised
    for template in unsaid:
        assert with_site(template, "Instagram") not in advised
    # Still the failure it was, for the queue and for the next word of advice.
    assert failure_kind(advised) == LOGIN
    # Said once.
    assert add_login_advice(advised, "Instagram", state) == advised


def test_instagram_without_a_login_is_told_of_the_browser_it_needs() -> None:
    told = humanize_ytdlp_error(FOLLOWERS_ONLY, IG_POST)
    browser = with_site(LOGIN_OR_A_BROWSER, "Instagram")
    for state in (NO_LOGIN, LOGIN_MISSING, LOGIN_STALE):
        assert add_login_advice(told, "Instagram", state, INSTALL).endswith(browser + INSTALL)
    # A login that is there needs no browser, and an app that can already pass for one has no advice to give.
    assert browser not in add_login_advice(told, "Instagram", LOGIN_PRESENT, INSTALL)
    assert browser not in add_login_advice(told, "Instagram", NO_LOGIN, "")
    # Facebook answers a program as it answers a browser.
    facebook = humanize_ytdlp_error(f"ERROR: [facebook] 1: This video is only available for registered users. {COOKIES_ADVICE}", FB_VIDEO)
    assert add_login_advice(facebook, "Facebook", NO_LOGIN, INSTALL) == facebook


def test_only_a_failure_for_want_of_a_login_gets_the_word_on_the_login() -> None:
    no_video = humanize_ytdlp_error("ERROR: [Instagram] C1a2b3c4d5e: There is no video in this post", IG_POST)
    assert add_login_advice(no_video, "Instagram", LOGIN_MISSING, INSTALL) == no_video
    # A site whose login cookies are not known here is told nothing of them.
    vimeo = humanize_ytdlp_error(f"ERROR: [vimeo] 76979871: This video is only available for registered users. {COOKIES_ADVICE}", "https://vimeo.com/76979871")
    assert add_login_advice(vimeo, "Vimeo", LOGIN_MISSING, INSTALL) == vimeo
    assert add_login_advice(vimeo, "", LOGIN_MISSING, INSTALL) == vimeo
    # The limit on those who are not logged in is a want of a login too.
    limit = humanize_ytdlp_error(f"ERROR: [Instagram] C1: You have exceeded the rate-limit for accessing posts anonymously. {COOKIES_ADVICE}", IG_POST)
    assert with_site(LOGIN_NOT_IN_COOKIES, "Instagram") in add_login_advice(limit, "Instagram", LOGIN_MISSING)


# The login among the cookies


def cookie(domain: str, name: str, value: str = SECRET, expires: Optional[int] = FAR) -> http.cookiejar.Cookie:
    return http.cookiejar.Cookie(0, name, value, None, False, domain, True, domain.startswith("."), "/", True, True, expires, False, None, None, {})


def test_a_sites_login_is_told_from_its_cookies_and_never_their_value() -> None:
    found = site_login([cookie(".instagram.com", "sessionid"), cookie(".instagram.com", "csrftoken")], "Instagram")
    assert (found.site, found.present, found.expires) == ("Instagram", True, FAR)
    assert SECRET not in repr(found)
    # Facebook's login is two cookies, and runs out when the first of them does.
    both = [cookie(".facebook.com", "c_user", expires=FAR), cookie(".facebook.com", "xs", expires=FAR - 1000)]
    assert site_login(both, "Facebook") == site_login(reversed(both), "Facebook")
    assert site_login(both, "Facebook").expires == FAR - 1000
    assert not site_login(both[:1], "Facebook").present
    # One that ends with the browser has no date.
    assert site_login([cookie("www.instagram.com", "sessionid", expires=None)], "Instagram") == site_login([cookie(".instagram.com", "sessionid", expires=0)], "Instagram")
    assert site_login([cookie(".instagram.com", "sessionid", expires=None)], "Instagram").expires is None


@pytest.mark.parametrize(
    "cookies",
    [
        [],
        [cookie(".instagram.com", "csrftoken")],
        # Past its date, empty, or another site's.
        [cookie(".instagram.com", "sessionid", expires=LONG_AGO)],
        [cookie(".instagram.com", "sessionid", value="")],
        [cookie(".notinstagram.com", "sessionid")],
        [cookie(".instagram.com.evil.example", "sessionid")],
        [cookie(".facebook.com", "sessionid")],
    ],
)
def test_cookies_that_hold_no_login_to_a_site(cookies: list[http.cookiejar.Cookie]) -> None:
    assert site_login(cookies, "Instagram", now=FAR - 5) == site_login([], "Instagram")
    assert not site_login(cookies, "Instagram", now=FAR - 5).present


def owner_options(url: str, output_dir: Path, cookies: Optional[Path] = None) -> DownloadOptions:
    spec = JobSpec(url=url, settings=DownloadSettings(), output_dir=str(output_dir))
    return options_from_spec(spec, AccessLimits(), cookie_file=cookies)


def loaded(*cookies: http.cookiejar.Cookie) -> Any:
    """A YoutubeDL that has loaded these cookies, as one that has made a request has."""
    return SimpleNamespace(cookiejar=list(cookies))


def test_what_a_runs_cookies_held_of_the_sites_login(tmp_path: Path) -> None:
    session = cookie(".instagram.com", "sessionid")
    with_login = owner_options(IG_POST, tmp_path, tmp_path / "cookies.txt")
    without = owner_options(IG_POST, tmp_path)
    assert login_in_use(loaded(session), IG_POST, with_login, []) == ("Instagram", LOGIN_PRESENT)
    assert login_in_use(loaded(cookie(".facebook.com", "c_user")), IG_SHARE, with_login, []) == ("Instagram", LOGIN_MISSING)
    assert login_in_use(loaded(cookie(".facebook.com", "c_user"), cookie(".facebook.com", "xs")), FB_SHARE, with_login, []) == ("Facebook", LOGIN_PRESENT)
    # No login was chosen, so there is nothing to say of one.
    assert login_in_use(loaded(), IG_POST, without, []) == ("Instagram", NO_LOGIN)
    # Cookies that were never loaded are not asked for: a browser's that cannot be read have said so themselves.
    assert login_in_use(SimpleNamespace(), IG_POST, with_login, []) == ("Instagram", NO_LOGIN)
    # yt-dlp took the login out of the cookies when the site refused it, and warned.
    assert login_in_use(loaded(), IG_POST, with_login, ["WARNING: [Instagram] C1: " + STALE_WARNING]) == ("Instagram", LOGIN_STALE)
    # YouTube's warning of the same words is not Instagram's.
    assert login_in_use(loaded(session), IG_POST, with_login, ["The provided YouTube account cookies are no longer valid."]) == ("Instagram", LOGIN_PRESENT)
    # Other links, and anyone who is not this machine's owner.
    assert login_in_use(loaded(session), "https://vimeo.com/76979871", with_login, []) == ("", NO_LOGIN)
    assert login_in_use(loaded(session), WATCH_LINK, with_login, []) == ("", NO_LOGIN)
    # A visitor's options for such a link cannot even be made.
    with pytest.raises(ValueError, match="YouTube"):
        options_from_spec(JobSpec(url=IG_POST, settings=DownloadSettings(), output_dir=str(tmp_path)), AccessLimits.for_public_host())
    assert login_in_use(loaded(session), IG_POST, replace(with_login, other_sites=False), []) == ("", NO_LOGIN)


def write_cookies(path: Path, *cookies: tuple[str, str, int]) -> Path:
    lines = ["# Netscape HTTP Cookie File"]
    lines += [f"{domain}\tTRUE\t/\tTRUE\t{expires}\t{name}\t{SECRET}" for domain, name, expires in cookies]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def refused_for_want_of_a_login(ydl: Any) -> Any:
    # What an extractor's first request does, before the site answers.
    ydl.cookiejar
    raise yt_dlp.utils.DownloadError(FOLLOWERS_ONLY)


@pytest.mark.parametrize(
    ("cookies", "said"),
    [
        (None, ""),
        ([(".youtube.com", "SAPISID", FAR)], LOGIN_NOT_IN_COOKIES),
        ([(".instagram.com", "sessionid", FAR)], LOGIN_REFUSED_ANYWAY),
    ],
)
def test_a_look_at_a_link_says_what_the_cookies_held(offline_ydl: type[OfflineYDL], tmp_path: Path, cookies: Any, said: str) -> None:  # noqa: F811
    offline_ydl.answer = refused_for_want_of_a_login
    cookie_file = write_cookies(tmp_path / "cookies.txt", *cookies) if cookies is not None else None
    report = inspector.inspect_link(IG_POST, owner_options(IG_POST, tmp_path, cookie_file))
    assert report["error"].startswith("Instagram 需要登入才能下載這部影片")
    advice = [with_site(template, "Instagram") for template in (LOGIN_NOT_IN_COOKIES, LOGIN_REFUSED_ANYWAY, LOGIN_NO_LONGER_VALID)]
    assert [text for text in advice if text in report["error"]] == ([with_site(said, "Instagram")] if said else [])
    assert SECRET not in str(report)


def test_a_login_the_site_no_longer_takes_is_told_whether_or_not_the_link_was_read(offline_ydl: type[OfflineYDL], tmp_path: Path) -> None:  # noqa: F811
    stale = with_site(LOGIN_NO_LONGER_VALID, "Instagram")
    options = owner_options(IG_POST, tmp_path, write_cookies(tmp_path / "cookies.txt", (".instagram.com", "sessionid", FAR)))

    def refused(ydl: Any) -> Any:
        ydl.report_warning(STALE_WARNING)
        raise yt_dlp.utils.DownloadError(FOLLOWERS_ONLY)

    offline_ydl.answer = refused
    report = inspector.inspect_link(IG_POST, options)
    assert stale in report["error"] and SECRET not in str(report)

    def read_all_the_same(ydl: Any) -> Any:
        ydl.report_warning(STALE_WARNING)
        return ydl.process_ie_result({"extractor": "Instagram", "extractor_key": "Instagram", "webpage_url": IG_POST, **PLAYABLE}, download=False)

    offline_ydl.answer = read_all_the_same
    report = inspector.inspect_link(IG_POST, options)
    assert report["error"] == "" and report["details"][0] == stale


def test_a_page_of_these_sites_is_not_searched_for_a_player(offline_ydl: type[OfflineYDL], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    unsupported = f"ERROR: Unsupported URL: {FB_PHOTO}"
    # An ordinary page that yt-dlp saw no video in is read again for its scripts and iframes; these sites' are not.
    assert holds_no_video("https://example.com/watch/page.html", ["ERROR: Unsupported URL: https://example.com/watch/page.html"])
    assert not holds_no_video(FB_PHOTO, [unsupported])
    assert not holds_no_video(FB_SHARE, [f"ERROR: Unsupported URL: {FB_SHARE}"])

    def searched(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the page was searched")

    monkeypatch.setattr(inspector, "inspect_stream_in_page", searched)
    offline_ydl.answer = yt_dlp.utils.DownloadError(unsupported)
    report = inspector.inspect_link(FB_PHOTO, owner_options(FB_PHOTO, tmp_path))
    assert report["error"].startswith("Facebook 的這種連結無法下載")


def test_no_browser_is_offered_to_look_for_the_video_of_these_sites_pages() -> None:
    # The two buttons under a failure are for an ordinary page, whose player only a browser brings up. These sites'
    # failures say what is wrong in words of their own, and a browser with no login of theirs would know no better.
    ordinary = "https://example.com/watch/page.html"
    assert may_need_a_browser(ordinary, humanize_ytdlp_error(f"ERROR: Unsupported URL: {ordinary}", ordinary))
    refused = "ERROR: [facebook] 1234567890123456: Unable to download webpage: HTTP Error 403: Forbidden (caused by <HTTPError 403: Forbidden>)"
    for link in (FB_PHOTO, FB_SHARE, FB_VIDEO, IG_SHARE, IG_POST):
        for message in (f"ERROR: Unsupported URL: {link}", refused, FOLLOWERS_ONLY):
            assert not may_need_a_browser(link, humanize_ytdlp_error(message, link)), (link, message)


# The download says the same


class Progress:
    def progress(self, value: float, text: str = "") -> None:
        pass


def test_a_download_says_what_the_cookies_held_and_does_not_call_it_youtubes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale = with_site(LOGIN_NO_LONGER_VALID, "Instagram")
    options = owner_options(IG_POST, tmp_path / "out", write_cookies(tmp_path / "cookies.txt", (".instagram.com", "sessionid", FAR)))

    def refused(ydl: Any, url: str, download: bool = True, *args: Any, **kwargs: Any) -> Any:
        ydl.cookiejar
        ydl.report_error(FOLLOWERS_ONLY.removeprefix("ERROR: "))

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", refused)
    outcome = run_download(IG_POST, options, Progress())
    assert len(outcome["errors"]) == 1 and outcome["errors"][0].startswith("Instagram 需要登入才能下載這部影片")
    assert with_site(LOGIN_REFUSED_ANYWAY, "Instagram") in outcome["errors"][0]

    def refused_as_stale(ydl: Any, url: str, download: bool = True, *args: Any, **kwargs: Any) -> Any:
        ydl.report_warning(STALE_WARNING)
        ydl.report_error(FOLLOWERS_ONLY.removeprefix("ERROR: "))

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", refused_as_stale)
    outcome = run_download(IG_POST, options, Progress())
    assert len(outcome["errors"]) == 1 and stale in outcome["errors"][0]
    # The words were YouTube's alone before, whichever site's login had gone stale.
    assert EXPIRED_LOGIN_MESSAGE not in outcome["errors"] and stale not in outcome["notes"]

    def read_all_the_same(ydl: Any, url: str, download: bool = True, *args: Any, **kwargs: Any) -> Any:
        ydl.report_warning(STALE_WARNING)

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", read_all_the_same)
    outcome = run_download(IG_POST, options, Progress())
    assert outcome["errors"] == [] and outcome["notes"] == [stale]
    assert SECRET not in str(outcome)


# 確認登入狀態


def check(tmp_path: Path, *cookies: tuple[str, str, int]) -> list[tuple[str, str]]:
    return inspector.check_logins(inspector.LoginSource(cookie_file=write_cookies(tmp_path / "cookies.txt", *cookies)))


def test_the_owners_login_check_tells_of_each_site_by_its_cookies(offline_ydl: type[OfflineYDL], tmp_path: Path) -> None:  # noqa: F811
    found = check(tmp_path, (".facebook.com", "c_user", FAR), (".facebook.com", "xs", FAR), (".instagram.com", "sessionid", 0))
    assert [level for level, _ in found] == ["info", "info", "info"]
    youtube, facebook, instagram = (message for _, message in found)
    assert youtube == "YouTube：沒有登入資料。"
    assert facebook.startswith("Facebook：cookies 裡有登入資料（到期日 2100-01-01）。") and "不向 Facebook 確認" in facebook
    assert instagram.startswith("Instagram：cookies 裡有登入資料（沒有到期日）。")
    # Whether a login is there and until when, and nothing of what it is.
    assert SECRET not in str(found)


def test_the_login_check_names_a_site_whose_login_is_missing_or_past_its_date(offline_ydl: type[OfflineYDL], tmp_path: Path) -> None:  # noqa: F811
    # Half of Facebook's login, and an Instagram one that ran out.
    found = check(tmp_path, (".facebook.com", "c_user", FAR), (".instagram.com", "sessionid", FAR), (".youtube.com", "PREF", FAR))
    assert [message for _, message in found][:2] == ["YouTube：沒有登入資料。", "Facebook：沒有登入資料。"]
    found = check(tmp_path, (".facebook.com", "c_user", FAR), (".facebook.com", "xs", FAR), (".instagram.com", "sessionid", LONG_AGO))
    assert found[2] == ("info", "Instagram：沒有登入資料。")


def test_the_login_check_still_asks_youtube_about_its_own_login(offline_ydl: type[OfflineYDL], tmp_path: Path) -> None:  # noqa: F811
    cookies = [(".youtube.com", "LOGIN_INFO", FAR), (".youtube.com", "SAPISID", FAR), (".instagram.com", "sessionid", FAR)]
    offline_ydl.page = 'ytcfg.set({"LOGGED_IN":true});'
    found = check(tmp_path, *cookies)
    assert found[0][0] == "success" and found[1] == ("info", "Facebook：沒有登入資料。") and found[2][1].startswith("Instagram：cookies 裡有登入資料")
    offline_ydl.page = 'ytcfg.set({"LOGGED_IN":false});'
    assert check(tmp_path, *cookies)[0] == ("error", EXPIRED_LOGIN_MESSAGE)
    assert SECRET not in str(found)


def test_the_login_check_says_so_when_it_knows_none_of_the_logins(offline_ydl: type[OfflineYDL], tmp_path: Path) -> None:  # noqa: F811
    # Another site's login may well be there: it cannot be told from here.
    assert check(tmp_path, (".vimeo.com", "vimeo", FAR)) == [("warning", NO_KNOWN_LOGIN_MESSAGE)]
    assert inspector.check_logins(inspector.LoginSource()) == []
    unreadable = tmp_path / "broken.txt"
    unreadable.write_text("not a cookie file\n", encoding="utf-8")
    found = inspector.check_logins(inspector.LoginSource(cookie_file=unreadable))
    assert len(found) == 1 and found[0][0] == "error" and "cookies.txt 無法讀取" in found[0][1]


def test_every_site_with_a_known_login_is_one_the_app_names() -> None:
    assert set(LOGIN_COOKIES) == {"Facebook", "Instagram"}
    assert all(site_of_host(domain) == site for site, (domain, _) in LOGIN_COOKIES.items())
