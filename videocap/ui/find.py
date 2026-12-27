"""The two buttons under a failure of a page in which only a browser finds the video: a window in which the owner presses
play, or a try without one. See videocap.browser_search."""

from __future__ import annotations

from typing import Callable

import streamlit as st

from videocap import browser_search
from videocap.errors import HTTP_403, STREAM_EXPIRED, STREAM_REFUSED, UNREADABLE_LINK, failure_kind
from videocap.options import network_options
from videocap.page_streams import found_by_browser
from videocap.sites import host_of, link_kind
from videocap.ui.context import AppContext, collect_settings
from videocap.ui.verify import AWAY_FROM_THE_MACHINE, can_pass_checks
from videocap.verification import no_browser_reason


STARTED_KEY = "browser_search_started"
NOTICE_KEY = "browser_search_notice"
WINDOW_LABEL = "開視窗，自己按播放"
HIDDEN_LABEL = "自動嘗試（不開視窗）"
CANCEL_LABEL = "取消"
EXPLANATION = (
    "有些網頁的播放器，要用瀏覽器打開、按下播放才會出現。App 可以用這台電腦的 Chrome、Edge 或 Brave 打開這個網頁來找影片，"
    "找到後會自動接著做。用的是全新的暫時設定檔，不會讀你平常瀏覽器的任何資料。"
)
WINDOW_HELP = "開一個瀏覽器視窗，由你自己按下播放；網站要求真人驗證時，也由你自己通過。彈出的廣告分頁會自動關掉，找到影片後視窗自動關閉。"
HIDDEN_HELP = "App 在看不見的瀏覽器裡打開網頁、替你按播放，最多約 40 秒。有些網站認得出這是自動操作而拒絕，那時請改用開視窗。"
# What a page's failure may be of, for a browser to know better: no video in what was read of it, or none that was let
# through to the app, or one whose address has run out.
MAY_BE_FOUND = (UNREADABLE_LINK, STREAM_REFUSED, STREAM_EXPIRED, HTTP_403)


def may_need_a_browser(url: str, message: str) -> bool:
    """Whether a browser may find the video of a link that failed so: that of an ordinary page, and no site's that yt-dlp
    knows, nor a file's or a stream's own link. And find it again where one did before, whatever became of that."""
    return link_kind(url) == "page" and (failure_kind(message) in MAY_BE_FOUND or bool(found_by_browser.of(url)))


def start(url: str, window: bool, proxy: str = "") -> None:
    try:
        st.session_state[STARTED_KEY] = browser_search.start_search(url, window, proxy).number
    except browser_search.SearchUnavailable as error:
        st.session_state[NOTICE_KEY] = str(error)


def _search_fragment(key: str) -> None:
    search = browser_search.current_search()
    status = search.status() if search else None
    if search is None or status is None or not status.active:
        # It ended while this waited to be drawn again: the page itself says how, and goes on.
        st.rerun(scope="app")
        return
    st.info(status.message, icon=":material/travel_explore:")
    st.button(CANCEL_LABEL, key=f"find_cancel_{key}", on_click=search.cancel)


def render_browser_search(ctx: AppContext, url: str, key: str, go_on: Callable[[], None]) -> None:
    """Under a failure that a browser may know better: has one look for the page's video, and shows how that goes. `key`
    tells this place from the others on the page. Once the video is found, `go_on` does again what failed, by itself,
    for whoever asked for the search and in the place where they did."""
    if not url or not ctx.trusted:
        return
    if not can_pass_checks(ctx):
        st.caption(AWAY_FROM_THE_MACHINE)
        return
    notice = st.session_state.pop(NOTICE_KEY, None)
    if notice:
        st.warning(notice)
    search = browser_search.current_search()
    status = search.status() if search else None
    if status is not None and status.active:
        if status.url == url:
            st.fragment(_search_fragment, run_every="1s")(key)
        else:
            st.caption(f"正在用瀏覽器找另一個網頁的影片（{host_of(status.url)}），請等它結束或先取消。")
        return
    if status is not None and status.url == url:
        if status.state == browser_search.FOUND and st.session_state.get(STARTED_KEY) == status.number:
            del st.session_state[STARTED_KEY]
            browser_search.forget_search()
            st.success(status.message)
            go_on()
            st.rerun()
        (st.success if status.state == browser_search.FOUND else st.warning)(status.message)
    reason = no_browser_reason()
    if reason:
        st.caption(reason)
        return
    st.caption(EXPLANATION)
    # The browser goes the way the app's own requests do, whose address the stream may be signed for.
    proxy = network_options(collect_settings(), ctx.limits).proxy
    with st.container(horizontal=True, gap="small"):
        st.button(WINDOW_LABEL, key=f"find_window_{key}", on_click=start, args=(url, True, proxy), icon=":material/open_in_new:", help=WINDOW_HELP, type="primary")
        st.button(HIDDEN_LABEL, key=f"find_hidden_{key}", on_click=start, args=(url, False, proxy), icon=":material/travel_explore:", help=HIDDEN_HELP)
