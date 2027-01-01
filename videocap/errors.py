from __future__ import annotations

import functools
import re
from typing import Iterable, NamedTuple, Optional, Sequence

from videocap.config import FRAGMENT_FAILURES_LIMIT
from videocap.sites import HOST_SITES, LOGIN_COOKIES, SITE_NAMES, extractor_for, host_of, is_media_link, is_youtube_url, site_label, site_of_host


JS_RUNTIME_HINT = (
    "YouTube 需要 JavaScript 執行環境（Deno）才能提供完整的畫質，這台電腦目前沒有可用的。"
    "在自己的電腦上執行時，請到「系統」頁按「安裝 Deno」。"
)
# For a run that yt-dlp did not say lacked a runtime, and that still could not work out what YouTube's player asks
# for. YouTube changes that often, and a yt-dlp from before a change cannot follow it: on a machine that has Deno, the
# button the hint above names is not even shown. The page that updates yt-dlp says so when Deno is missing after all.
CHALLENGE_UNSOLVED_HINT = (
    "yt-dlp 算不出 YouTube 播放器要求的參數，所以拿不到完整的畫質。最常見的原因是 yt-dlp 太舊（YouTube 常改版）："
    "在自己的電腦上執行時，請到「系統」頁的「yt-dlp 更新」按「檢查新版本」更新，再重新啟動 App。"
    "那一頁如果顯示「未偵測到 Deno」，請先按「安裝 Deno」。"
)
# yt-dlp only warns about these, and the failure they cause comes later in other words. The first are its words for
# having found no JavaScript runtime; the others say that a challenge was not solved, with a runtime or without.
NO_JS_RUNTIME_MARKERS = ("no supported javascript runtime", "js runtime")
CHALLENGE_UNSOLVED_MARKERS = ("n challenge solving failed", "signature solving failed")
JS_RUNTIME_MARKERS = (*NO_JS_RUNTIME_MARKERS, *CHALLENGE_UNSOLVED_MARKERS)
# What a missing JavaScript runtime leads to: YouTube then offers few formats, or only ones that refuse to download.
MISSING_FORMAT_MARKERS = ("requested format is not available", "no video formats found", "http error 403")
BOT_CHECK_HINT = (
    "YouTube 要求驗證身分（判定為自動化流量），雲端主機和 VPN 的網路常遇到。請在「會員登入」登入帳號後再試；"
    "如果是在雲端主機上使用，建議改在自己的電腦上執行。"
)
RATE_LIMIT_HINT = "YouTube 暫時限制了請求頻率，請稍後再試（可能長達一小時）。"
CONNECTION_LOST_HINT = "下載途中網路連線中斷，請重新下載。"
UNREACHABLE_HINT = "連不上 YouTube，請確認網路或代理伺服器設定。"
# Named, because the queue acts on these by itself: it pauses after the first two and retries after the last two.
BOT_CHECK = "bot_check"
RATE_LIMIT = "rate_limit"
# A site that wants a person to pass its check, which the app can say only after it has tried as a browser.
HUMAN_CHECK = "human_check"
# What yt-dlp says when a site refuses a request, in any of the ways below that are not a check for a person.
HTTP_403 = "http_403"
# An HTTP 403 for a stream or a media file that a link led to, while the link's own page was let through. yt-dlp words
# it as any other, even calling the stream's address a "webpage" and naming the page beside it, so only the addresses
# that the run was refused at can tell: see refused_past_the_link.
STREAM_REFUSED = "stream_refused"
# yt-dlp's word that it saw no video in a page, or could not read the link at all. The player of a page may still keep
# its stream's address in a script yt-dlp does not read: see videocap.page_streams.
UNREADABLE_LINK = "unreadable_link"
# A download given up on because its stream's fragments kept failing, in the words of
# videocap.downloader.FragmentsKeepFailing, which quote the last failure.
FRAGMENTS_FAILED = "fragments_failed"
FRAGMENTS_FAILED_MARKER = "Gave up on the stream's fragments"
# A download that a site began to refuse the fragments of after it had let some through, in the words of
# videocap.downloader.StreamAddressExpired: the stream's address was good for a while only. For a stream that a
# page's search found, the page is asked for the address again (see videocap.downloader.download_candidate), and
# this is told only when that could not go on.
STREAM_EXPIRED = "stream_expired"
STREAM_EXPIRED_MARKER = "The stream's address stopped being served"
# A site that lets only a browser in. What the person can do about it depends on who they are and on what is
# installed, so the caller of humanize_ytdlp_error says it.
IMPERSONATION = "impersonation"
# How much of yt-dlp's own message is quoted after the app's words for it.
QUOTE_LENGTH = 200
# Where a sentence, or a part of one, ends: in yt-dlp's English and in the app's own Chinese. A dot inside an address
# has no space after it.
SENTENCE_END_RE = re.compile(r"[.;!?](?=\s)|[。；！？]")
CONNECTION_LOST = "connection_lost"
UNREACHABLE = "unreachable"

# What another site's hints call it when it has no name of its own here, as for a direct link or an ordinary page.
UNNAMED_SITE = "這個網站"
# Where another site's hints send a person who must log in.
OTHER_SITE_LOGIN = "請在左側「會員登入」選擇已登入{site}的瀏覽器，或上傳 cookies.txt"
# yt-dlp starts an extractor's message with the extractor's name: "[vimeo] 76979871: ...", "[generic] clip: ...".
LEADING_TAG_RE = re.compile(r"\[([^\]]+)\]")
YOUTUBE_PREFIX = "youtube"
# The two messages that name no extractor, only the link nothing could read.
UNREADABLE_LINK_RE = re.compile(r"(?:unsupported url: |found for url )(\S+)")
# A site that wants a login, in any of the words a site or yt-dlp has for it.
LOGIN = "login"
# A site that let a few requests through without a login and then no more.
ANONYMOUS_LIMIT = "anonymous_limit"
# A link of a site in videocap.sites.HOST_SITES that yt-dlp could make nothing of. A share link of such a site is
# followed to where it leads: to the page of a video, to a page of another kind, or to the site's login page.
HOST_SITE_LINK = r"(?:unsupported url: |found for url )https?://(?:[\w-]+\.)?"
LOGIN_PAGE_RE = re.compile(HOST_SITE_LINK + r"(?:facebook\.com/(?:login|checkpoint)|instagram\.com/accounts/login)")
HOST_SITE_PAGE_RE = re.compile(HOST_SITE_LINK + "(?:" + "|".join(re.escape(domain) for domain, _ in HOST_SITES) + ")/")
# Such a link that led to a page which is no video's: a photo, a profile, or the box of a site that another page embeds.
UNSUPPORTED_PAGE = "unsupported_page"
# The kinds that say no more of a link than that yt-dlp made nothing of it. Neither is a word against the link, as a
# refusal is, when it was only one of the things a page's search tried.
NOTHING_READ = (UNREADABLE_LINK, UNSUPPORTED_PAGE)
# How yt-dlp's warning goes on, after the site's name, when the cookies it was given hold a login the site no longer
# takes: "The provided Instagram account cookies are no longer valid". It then reads the link as someone who is not
# logged in.
STALE_LOGIN_MARKER = "account cookies are no longer valid"
# A site's name in a hint already given, which is short and holds no sentence's punctuation. A Latin name has a space
# on either side of it, which counts.
SITE_NAME_LENGTH = 38
SITE_IN_HINT = r"[^，。：\n]{1,40}?"
# Chinese characters, which a Latin name is set off from by spaces.
CJK_RE = re.compile(r"[\u3400-\u9fff]")

Marker = str | re.Pattern[str]


class Hint(NamedTuple):
    """One kind of failure: what finds it in yt-dlp's message, and what the person is told."""

    kind: str
    markers: tuple[Marker, ...]
    # What a YouTube link is told, and a message that names no site; None for a failure only other sites give.
    youtube: Optional[str]
    # What another site's link is told, with {site} for the site's name; None to tell it the same as YouTube.
    other: Optional[str] = None
    # A failure, or advice, that exists only on YouTube: another site's message is left to a later hint.
    youtube_only: bool = False

    def text_for(self, site: Optional[str]) -> Optional[str]:
        """The hint for a message about this site, None meaning YouTube; None when this hint is not for that site."""
        if site is None:
            return self.youtube
        if self.youtube_only:
            return None
        template = self.other if self.other is not None else self.youtube
        return with_site(template, site) if template else None

    def begins(self, message: str) -> bool:
        """Whether humanize_ytdlp_error gave this message this hint, for whichever site."""
        if self.youtube and message.startswith(self.youtube):
            return True
        return bool(self.other and given_hint_pattern(self.other).match(message))


# Checked in order, against the lowercased message; a marker is a substring or a pattern.
YTDLP_ERROR_HINTS: tuple[Hint, ...] = (
    # File problems come first: their messages quote the file's path, and the video title in it could match a hint below.
    Hint("disk_full", ("no space left", "errno 28", "winerror 112"), "下載資料夾所在的硬碟空間不足，請清出空間後重試。"),
    Hint("file_in_use", ("being used by another process", "winerror 32"), "檔案正被其他程式使用（例如播放器），請關閉後重試。"),
    Hint(
        "no_permission",
        (re.compile(r"winerror 5\b"), re.compile(r"errno 13\b"), "permission denied"),
        "沒有權限存取檔案：檔案可能正被其他程式（例如播放器）開啟，或資料夾不允許寫入。請關閉相關程式後重試，或改用其他下載資料夾。",
    ),
    Hint(
        "path_too_long",
        (
            "file name too long",
            "errno 36",
            "winerror 206",
            # Windows without long paths turned on calls a path past 260 characters missing instead.
            re.compile(r"(?:errno 2\b|winerror 3\b|no such file or directory).*?['\"][^'\"]{240,}"),
        ),
        "檔名或路徑太長，請改用較短的下載資料夾或「自訂名稱」。",
    ),
    Hint(
        "no_ffmpeg",
        ("ffmpeg not found", "ffprobe not found", "ffmpeg is not installed", "ffmpeg could not be found"),
        "這項功能需要 ffmpeg，請先安裝後重新啟動 App。",
    ),
    # Also a post-processing error, but a network one: ffmpeg is not involved.
    Hint(
        "sponsorblock",
        ("communicate with sponsorblock",),
        "連不上 SponsorBlock 服務，請稍後再試，或在側邊欄把「SponsorBlock」改成「不使用」。",
    ),
    Hint("postprocessing", ("conversion failed", "postprocessing:"), "ffmpeg 後處理失敗（合併影音或嵌入字幕）。"),
    # yt-dlp's own lists of sites it refuses. Their words also say "will NOT be supported" and "DRM protected".
    Hint("drm_site", ("known to use drm protection",), "這個網站的影片都受 DRM 版權保護，無法下載。"),
    Hint("refused_site", ("primarily used for piracy", "this website is not supported"), "yt-dlp 不支援這個網站，所以無法下載。"),
    # Before everything a request can fail of: yt-dlp marks this extractor as not working, so whatever it fails with,
    # what the person can do is the same.
    Hint(
        "profile_listing",
        (re.compile(r"\[instagram:user\]"),),
        None,
        "{site}的帳號頁面列不出影片：yt-dlp 目前把這項功能標示為失效。請貼單一貼文或 Reels 的連結。",
    ),
    # Before every hint of a refusal below: it quotes the last fragment's failure, an HTTP 403 or 429 among them, and
    # would then be told as a refusal of the link itself.
    Hint(
        FRAGMENTS_FAILED,
        (FRAGMENTS_FAILED_MARKER.lower(),),
        f"YouTube 的串流片段連續 {FRAGMENT_FAILURES_LIMIT} 段下載失敗，已停止這部影片，其餘的片段沒有再試。"
        "請稍後再試；一直失敗時，可以在側邊欄換一個「YouTube 用戶端」。",
        f"{{site}}的串流片段連續 {FRAGMENT_FAILURES_LIMIT} 段下載失敗，已停止這部影片，其餘的片段沒有再試。"
        "常見原因是串流網址已經失效、網站只讓自己的播放器讀取片段，或網站限制了同時連線的數量（同一部影片請只開一個下載工作）。",
    ),
    Hint(
        STREAM_EXPIRED,
        (STREAM_EXPIRED_MARKER.lower(),),
        "YouTube 的串流網址在下載途中失效了，後面的片段被拒絕。請重新下載一次。",
        "{site}的串流網址在下載途中失效了：前面的片段下載得到，後面的被拒絕。這類網址只在一小段時間內有效。",
    ),
    # Before the 403 below: Cloudflare's check is an HTTP 403 too. YouTube's subtitles ask for impersonation without
    # needing it, and their warning is no failure, so this is for other sites only.
    Hint(
        IMPERSONATION,
        ("impersonat",),
        None,
        "{site}需要模擬瀏覽器（impersonation）才能下載：一般的程式連線會被它擋下。",
    ),
    # Found in no message: yt-dlp words this refusal as any other HTTP 403. The try that passed for a browser saw
    # the site answer with its check all the same, and humanize_human_check says so.
    Hint(
        HUMAN_CHECK,
        (),
        None,
        "{site}要求真人驗證（例如勾選「我不是機器人」），用模擬瀏覽器連線也過不了。App 不會代為通過驗證，不過你可以自己通過："
        "按這則訊息下方（或「系統」頁「網站驗證」）的按鈕開啟瀏覽器視窗，通過後再試一次。",
    ),
    # Found in no message either: humanize_ytdlp_error tells it from the 403 below by what the run was refused.
    Hint(
        STREAM_REFUSED,
        (),
        None,
        "網頁讀得到，但{site}拒絕了從網頁找到的串流或影片檔（HTTP 403），被擋下的不是你貼的網頁。常見原因是網頁列出的串流網址已經失效或不完整，"
        "或網站只讓自己的播放器讀取串流，這時填 Referer 不一定有用。如果這部影片要登入才能看，" + OTHER_SITE_LOGIN + " 後再試。",
    ),
    Hint(
        BOT_CHECK,
        ("not a bot",),
        BOT_CHECK_HINT,
        "{site}要求驗證身分（判定為自動化流量）。" + OTHER_SITE_LOGIN + " 後再試。",
    ),
    Hint(
        "ip_blocked",
        ("your ip is likely being blocked",),
        "YouTube 封鎖了這台機器的網路位址（IP），雲端主機和 VPN 常遇到。請換個網路再試；如果是在雲端主機上使用，建議改在自己的電腦上執行。",
        "{site}封鎖了這台機器的網路位址（IP），請換個網路再試。",
    ),
    Hint(
        "age_restricted",
        ("confirm your age", "inappropriate for some users"),
        "這是年齡限制影片，請在「會員登入」登入 YouTube 帳號。",
        "這是年齡限制影片，" + OTHER_SITE_LOGIN + "。",
    ),
    Hint("private", ("private video",), "這是私人影片，請在「會員登入」用有觀看權限的帳號登入。"),
    Hint(
        "members_only",
        ("members-only", "join this channel"),
        "這是頻道會員專屬影片，請在「會員登入」用已加入此頻道會員的帳號登入。如果已經登入，代表這個帳號的會員等級不足，或登入已失效。",
        "這部影片是{site}的會員專屬內容，需要有權限的帳號：" + OTHER_SITE_LOGIN + "。",
    ),
    Hint(
        "premium",
        ("music premium", "premium members"),
        "這是 YouTube Premium 專屬內容，需要用有訂閱的帳號在「會員登入」登入。",
        "這部影片是{site}的付費會員專屬內容，需要有訂閱的帳號：" + OTHER_SITE_LOGIN + "。",
    ),
    Hint("geo_restricted", ("available in your country", "geo restrict", "geo-restrict", "from your location"), "此影片在目前所在地區無法觀看。"),
    Hint(
        "client_refused",
        ("page needs to be reloaded", "必須重新載入頁面"),
        "這個 YouTube 用戶端目前無法使用（YouTube 改了它的驗證方式）。請在側邊欄把「YouTube 用戶端」改回「預設」，或換成清單裡的其他用戶端。",
        youtube_only=True,
    ),
    Hint("drm", ("drm protected",), "此影片受 DRM 保護，無法下載。"),
    # Before the limit and the login below: yt-dlp's words for it speak of a rate limit, and end in its advice on cookies.
    Hint(
        ANONYMOUS_LIMIT,
        ("rate-limit for accessing posts anonymously",),
        None,
        "{site}限制了沒有登入的存取次數，這次被擋下了。請在左側「會員登入」登入後再試，或隔一段時間再試。",
    ),
    Hint(
        RATE_LIMIT,
        ("rate-limited", "http error 429", "too many requests", "try again later"),
        RATE_LIMIT_HINT,
        "{site}暫時限制了請求頻率，請稍後再試。",
    ),
    Hint(
        HTTP_403,
        ("http error 403",),
        "YouTube 拒絕了下載請求。常見原因是這台機器的網路位址被限制（雲端主機、VPN 常見），或 yt-dlp 版本太舊。"
        "可以在「會員登入」登入帳號後再試；在自己的電腦上執行時，也可以到「系統」頁按「檢查新版本」更新 yt-dlp。",
        "{site}拒絕了下載請求（HTTP 403）。可能是需要登入（" + OTHER_SITE_LOGIN + "），"
        "連結已過期（請回到影片網頁重新複製連結），要求看到來源網頁（Referer，影片串流常見：請在「進階 yt-dlp 參數」"
        "填 --referer 加上影片所在網頁的網址），或這個網站不允許下載。",
    ),
    # YouTube's own 404s are the channel's, below; one while downloading a stream says nothing useful.
    Hint(
        "http_404",
        ("http error 404",),
        None,
        "找不到這部影片（HTTP 404）：連結可能已失效或打錯了。請回到影片所在的網頁，重新複製網址。",
    ),
    Hint(
        "range_refused",
        ("http error 416", "requested range not satisfiable"),
        "續傳失敗：這部影片的暫存檔已經對不上。請到下載資料夾刪除對應的 .part 檔後重新下載。",
    ),
    # The site's own words follow in yt-dlp's message, in whatever language the site answered in.
    Hint(
        "site_says_unavailable",
        ("the video is not available, facebook said",),
        None,
        "{site}表示這部影片無法觀看：可能已經刪除、設為不公開，或要登入有權限的帳號才看得到。",
    ),
    Hint(
        "unavailable",
        ("video unavailable", "video is unavailable", "no longer available", "has been removed", "has been terminated"),
        "影片無法使用，可能已被移除、設為不公開，或在主機所在地區無法觀看。",
    ),
    # After every hint above that names what the login is for: yt-dlp adds its advice about cookies to all of those.
    Hint(
        LOGIN,
        (
            "for the authentication",
            "to provide account credentials",
            "login required",
            "requires login",
            "only available for registered users",
            "need to log in",
            "need to login",
            "must be logged in",
        ),
        "這部影片需要登入 YouTube 才能觀看，請在左側「會員登入」選擇已登入 YouTube 的瀏覽器，或上傳 cookies.txt。",
        "{site}需要登入才能下載這部影片，" + OTHER_SITE_LOGIN + "。",
    ),
    # yt-dlp names the list it was reading; these are the account's own lists, which exist only for a logged-in viewer.
    Hint(
        "personal_list",
        (re.compile(r"\[youtube:tab\] (?:wl|ll|lm):"),),
        "「稍後觀看」和「喜歡的影片」是個人清單，需要先在「會員登入」登入帳號才能下載。",
    ),
    Hint("no_channel_or_list", ("channel/playlist does not exist",), "找不到這個頻道或播放清單，請確認網址是否正確。"),
    Hint(
        "no_channel",
        ("this channel does not exist", re.compile(r"\[youtube:tab\].*http error 404")),
        "找不到這個頻道，請確認網址或 @頻道代號 是否正確。",
        "找不到這個頻道，請確認網址是否正確。",
    ),
    Hint("no_playlist", ("playlist does not exist", "playlist is private"), "找不到這個播放清單，可能已被刪除或設為不公開。"),
    Hint("upcoming", ("will begin in", "premieres in"), "直播或首播尚未開始，開始後才能下載。"),
    Hint("not_live", ("not currently live",), "這個頻道目前沒有在直播。"),
    Hint("format_unavailable", ("requested format is not available",), "找不到符合條件的影片格式，請改選其他畫質。"),
    Hint(
        "no_video_in_post",
        ("there is no video in this post",),
        None,
        "這則{site}貼文裡沒有影片（只有照片）。App 只下載影片，照片不會下載。",
    ),
    Hint(
        "no_formats",
        ("no video formats found",),
        "YouTube 沒有提供這部影片任何可下載的格式，常見原因是 yt-dlp 版本太舊，或 YouTube 暫時限制了這台機器。請稍後再試。",
        "{site}沒有提供這部影片任何可下載的格式。可能需要登入（左側「會員登入」），或這部影片無法下載。",
    ),
    # The runtime that is missing first: yt-dlp then fails at the challenge as well.
    Hint("js_runtime", NO_JS_RUNTIME_MARKERS, JS_RUNTIME_HINT, youtube_only=True),
    Hint("challenge_unsolved", CHALLENGE_UNSOLVED_MARKERS, CHALLENGE_UNSOLVED_HINT, youtube_only=True),
    Hint(
        "cookies_locked",
        ("could not copy",),
        "讀不到瀏覽器的 cookies：這個瀏覽器執行時會鎖定資料。請完全關閉瀏覽器後再試，或改用 Firefox、cookies.txt。",
    ),
    Hint(
        "cookies_encrypted",
        ("failed to decrypt", "dpapi"),
        "無法解密這個瀏覽器的 cookies，新版 Chrome、Edge 在 Windows 上常有這個問題。請改用 Firefox 或 cookies.txt。",
    ),
    Hint(
        "no_cookies",
        ("cookies database",),
        "找不到這個瀏覽器的 cookies，請確認已安裝這個瀏覽器，並在裡面登入 YouTube。",
        "找不到這個瀏覽器的 cookies，請確認已安裝這個瀏覽器，並在裡面登入{site}。",
    ),
    Hint("bad_cookies_file", ("netscape format", "failed to load cookies"), "cookies.txt 無法讀取，請確認是 Netscape 格式。"),
    # For a channel's home page the tab comes from the sidebar setting, not from the pasted link.
    Hint(
        "no_channel_tab",
        ("does not have a",),
        "這個頻道沒有這個分頁（例如沒有直播或 Shorts）。貼的是頻道首頁時，請到側邊欄「播放清單與頻道」把「頻道內容」改成其他分頁或「全部分頁」；"
        "貼的是分頁網址時，請改貼頻道首頁。",
        youtube_only=True,
    ),
    Hint("truncated_link", ("looks truncated",), "網址不完整，請重新複製完整網址。"),
    # Before the link that nothing could read, which these two are to yt-dlp: a share link that led to the site's login
    # page, told in the words of the login above, and a page of the site that is no video's.
    Hint(LOGIN, (LOGIN_PAGE_RE,), None, "{site}需要登入才能下載這部影片，" + OTHER_SITE_LOGIN + "。"),
    Hint(
        UNSUPPORTED_PAGE,
        (HOST_SITE_PAGE_RE,),
        None,
        "{site}的這種連結無法下載：yt-dlp 只認得單一影片、Reels 和貼文的連結，照片、帳號首頁或粉絲專頁這類頁面不行。"
        "如果這是分享連結，請在瀏覽器打開它，再複製網址列的網址貼上；要登入才看得到的內容，請先在左側「會員登入」登入。",
    ),
    Hint(
        UNREADABLE_LINK,
        ("no suitable extractor", "unsupported url"),
        "無法辨識這個網址，請從瀏覽器網址列或 YouTube 的「分享」重新複製完整連結。",
        "這個網址裡找不到可以下載的影片：yt-dlp 不支援這個網站，或這個網頁裡沒有影片。請確認貼的是影片所在網頁的完整網址。",
    ),
    Hint("bad_subtitle_languages", ("wrong regex for subtitlelangs",), "字幕語言代碼不是有效的正規表示式，請修改後再試。"),
    # Windows words these in the system's language, so only the error number can be matched.
    Hint(
        CONNECTION_LOST,
        ("winerror 10054", "connection reset", "did not get any data blocks", "content too short", re.compile(r"fragment \d+ not found")),
        CONNECTION_LOST_HINT,
    ),
    Hint(
        UNREACHABLE,
        (
            "name resolution",
            "getaddrinfo",
            "network is unreachable",
            "connection refused",
            "timed out",
            "unable to connect",
            "winerror 10060",
            "winerror 10061",
            # Python's own wrapper for any request that never reached the server, such as through a proxy that is down.
            "urlopen error",
        ),
        UNREACHABLE_HINT,
        "連不上{site}，請確認網址是否正確，以及網路或代理伺服器設定。",
    ),
    # Last, because yt-dlp adds this sentence to any error it did not expect, which is usually a change on the site.
    Hint(
        "site_changed",
        ("confirm you are on the latest version",),
        "yt-dlp 讀不懂 YouTube 這次的回應，通常是 YouTube 改版、需要更新 yt-dlp。在自己的電腦上執行時，可以到「系統」頁按「檢查新版本」更新 yt-dlp。",
        "yt-dlp 讀不懂{site}這次的回應，可能是網站改版了。可以到「系統」頁按「檢查新版本」更新 yt-dlp 後再試。",
    ),
)

YOUTUBE_ERROR_ID_RE = re.compile(r"\[youtube\]\s+([\w-]{11}):")


def with_site(template: str, site: str) -> str:
    """The hint with the site's name in it. A Latin name is set off from Chinese by spaces, as YouTube is above."""
    pieces = template.split("{site}")
    text = pieces[0]
    latin_start, latin_end = site[:1].isascii() and site[:1].isalnum(), site[-1:].isascii() and site[-1:].isalnum()
    for piece in pieces[1:]:
        before = " " if latin_start and text and CJK_RE.match(text[-1]) else ""
        after = " " if latin_end and piece and CJK_RE.match(piece[0]) else ""
        text += f"{before}{site}{after}{piece}"
    return text


@functools.lru_cache(maxsize=None)
def given_hint_pattern(template: str) -> re.Pattern[str]:
    """Finds this hint at the start of a message it was given to, whichever site it names."""
    return re.compile(SITE_IN_HINT.join(re.escape(piece) for piece in template.split("{site}")))


@functools.cache
def extractor_keys() -> dict[str, str]:
    """yt-dlp's extractors by the name their messages start with ("archive.org"), to the key a site's name is found by
    ("ArchiveOrg"). A tag that is not here is a step's, such as [download] or [Merger], and names no site."""
    from yt_dlp.extractor import gen_extractor_classes

    return {str(ie.IE_NAME).lower(): str(ie.ie_key()) for ie in gen_extractor_classes()}


def site_in_message(cleaned: str, url: str = "") -> Optional[str]:
    """The other site a message is about, as its hints name it. None for YouTube. A message that names no site, as
    one from fetching a video's file does not, is about the site of the link it came from; with no link either, it
    reads as it always has."""
    tag = LEADING_TAG_RE.match(cleaned)
    if tag:
        name = tag.group(1).lower()
        if name.startswith(YOUTUBE_PREFIX):
            return None
        key = extractor_keys().get(name)
        if key is not None:
            return site_named(key, url)
    link = UNREADABLE_LINK_RE.search(cleaned.lower())
    # A link without a host, as written without https://, is read as YouTube's: other sites' links need one.
    if link and host_of(link.group(1)) and not is_youtube_url(link.group(1)):
        # The link in the message is where a share link led; the one it came from says whose it was as well.
        return site_of_host(host_of(link.group(1))) or site_of_host(host_of(url)) or UNNAMED_SITE
    if host_of(url) and not is_youtube_url(url):
        return site_named(extractor_for(url) or "generic", url)
    return None


def site_named(key: str, url: str = "") -> Optional[str]:
    """The site an extractor is of, as hints name it. The link says it for the extractor that reads any page, when the
    link is of a site known by its host alone (see videocap.sites.HOST_SITES)."""
    if key.lower().startswith(YOUTUBE_PREFIX):
        # YouTube's videos in a web archive, still YouTube's.
        return None
    label = site_label(key, url)
    # A direct link's or an ordinary page's extractor is named after the link, which the hint does not repeat.
    return label if label in {known for _, known in SITE_NAMES} else UNNAMED_SITE


def matches_marker(marker: Marker, lowered: str) -> bool:
    return bool(marker.search(lowered)) if isinstance(marker, re.Pattern) else marker in lowered


def matching_hint(cleaned: str, url: str = "") -> Optional[tuple[Hint, str]]:
    """The first hint whose markers are in the message and that is given for the site the message is about."""
    lowered = cleaned.lower()
    site = site_in_message(cleaned, url)
    for hint in YTDLP_ERROR_HINTS:
        if any(matches_marker(marker, lowered) for marker in hint.markers):
            text = hint.text_for(site)
            if text:
                return hint, text
    return None


def cut_at_a_sentence(text: str, limit: int = QUOTE_LENGTH) -> str:
    """The text, or as many whole sentences of it as fit. Cut by length alone, yt-dlp's advice stopped in the middle
    of an instruction, which reads as if the rest had been lost."""
    if len(text) <= limit:
        return text
    start = text[:limit]
    ends = [match.end() for match in SENTENCE_END_RE.finditer(start)]
    if ends and ends[-1] >= limit // 3:
        return start[: ends[-1]].rstrip(".;。；") + "…"
    # No sentence ends in reach, as in one long line of a log: then at a word, and failing that at the limit.
    ends_with_a_word = start[-1].isspace() or text[limit].isspace()
    words = start.rstrip() if ends_with_a_word else start.rsplit(None, 1)[0]
    return (words if len(words) >= limit // 3 else start).rstrip(",;:，；：") + "…"


def refused_past_the_link(url: str, refused: Sequence[str]) -> bool:
    """Whether all that a run was refused (HTTP 403), at these addresses, were streams and media files that the link led
    to, so its own page was let through. A page, an API or a picture among them, or a link that itself names a file,
    leaves nothing to conclude."""
    return bool(refused) and not is_media_link(url) and all(is_media_link(address) for address in refused)


def stream_refusal(cleaned: str, site: str, address: str) -> str:
    """What a person is told, ahead of yt-dlp's message, of a stream or a file refused at this address."""
    hint = next(hint for hint in YTDLP_ERROR_HINTS if hint.kind == STREAM_REFUSED)
    # yt-dlp may read such an address the way it reads a page, and then says "webpage" of it.
    webpage = "原始訊息裡的 webpage 指的是這個串流網址。" if "download webpage" in cleaned.lower() else ""
    return f"{hint.text_for(site)}被拒絕的主機：{host_of(address)}。{webpage}"


def humanize_ytdlp_error(message: str, url: str = "", browser_advice: str = "", refused: Sequence[str] = ()) -> str:
    """yt-dlp's message with what to do about it in front. The link the message came from says which site it is
    about when the message itself does not. `browser_advice` is added for a site that lets only a browser in: what
    this person can do about that, from videocap.impersonation.advice, and nothing for a visitor. `refused` is the
    addresses the run was answered HTTP 403 at, which can tell a refused stream from a refused page."""
    cleaned = message.removeprefix("ERROR: ").strip()
    matched = matching_hint(cleaned, url)
    if not matched:
        return cleaned
    hint, text = matched
    site = site_in_message(cleaned, url)
    if hint.kind == HTTP_403 and site and refused_past_the_link(url, refused):
        text = stream_refusal(cleaned, site, refused[0])
    return f"{text}{browser_advice if hint.kind == IMPERSONATION else ''}（原始訊息：{cut_at_a_sentence(cleaned)}）"


def humanize_human_check(message: str, url: str = "", host: str = "") -> str:
    """yt-dlp's message for a refusal that the caller knows to be a site's check for a person: the try that passed
    for a browser was answered with it. `host` names the site outright, for a check met somewhere other than at the
    link the person gave: at a stream of its page, or at a page that it embeds. The message may be empty, when the
    check was met while the app itself read a page and yt-dlp said nothing."""
    cleaned = message.removeprefix("ERROR: ").strip()
    hint = next(hint for hint in YTDLP_ERROR_HINTS if hint.kind == HUMAN_CHECK)
    # A name longer than a hint may hold would no longer be told for this hint: see SITE_IN_HINT.
    site = host if 0 < len(host) <= SITE_NAME_LENGTH else site_in_message(cleaned, url) or UNNAMED_SITE
    text = str(hint.text_for(site))
    return f"{text}（原始訊息：{cut_at_a_sentence(cleaned)}）" if cleaned else text


# The failures that a site's refusal of a request can be behind, which a word on the owner's Referer may help with.
REFUSAL_KINDS = (HTTP_403, STREAM_REFUSED, HUMAN_CHECK, FRAGMENTS_FAILED, STREAM_EXPIRED)


# What a person is told whose Referer is the address of a stream or a file: no page's player sends that, and a site that
# checks where a request came from refuses it. The Referer is the owner's own, saved with the settings and sent with every
# request of every link, so it may be a leftover from another link.
REFERER_IS_A_STREAM = (
    "「進階 yt-dlp 參數」的來源網頁（Referer）填的是串流或影片檔的網址（{site}）。"
    "來源網頁要填「影片所在網頁」的網址；網站看到串流自己的網址，多半會拒絕。"
    "這個值會送給每個連結的每個請求，而 App 找得到網頁裡的串流時，會自己帶正確的來源網頁，所以這一行可以拿掉。"
)


def referer_advice(referer: str) -> str:
    return REFERER_IS_A_STREAM.format(site=host_of(referer) or referer)


def add_referer_advice(message: str, referer: str) -> str:
    """A site's refusal (HTTP 403, of a page or of its stream, or its check for a person) with a word on the owner's Referer
    when that is the address of a stream or a file, which may be why the site refused. Any other failure, and any other
    Referer, leaves it as it is."""
    if not referer or not is_media_link(referer) or failure_kind(message) not in REFUSAL_KINDS:
        return message
    advice = referer_advice(referer)
    return message if advice in message else f"{message}\n\n{advice}"


# What a person is told whose Referer took the place of the one a page's player, or a page it embeds, would have sent,
# when the site then refused. The app's own hint for an HTTP 403 says to fill a Referer in, and the Referer that was
# right for one link is sent with every other.
REFERER_OVER_THE_PLAYERS = (
    "「進階 yt-dlp 參數」的來源網頁（Referer：{owner}）蓋過了 App 照播放器算出來的來源（{computed}）。"
    "這個網站可能只接受後者；如果這一行是之前照 HTTP 403 的提示填的，可以拿掉再試一次。"
)
# The same, for a player that was seen to send none.
REFERER_WHERE_NONE_IS_SENT = (
    "「進階 yt-dlp 參數」填了來源網頁（Referer：{owner}），但瀏覽器要這個串流時沒有送出來源網頁。"
    "這個網站可能因此拒絕，可以拿掉那一行再試一次。"
)


def add_overridden_referer_advice(message: str, owner: str, computed: str) -> str:
    """A site's refusal of what a page's search found, with a word on the owner's Referer when it was sent in place of
    the one the app would have sent, `computed`, which is "" for a player that sends none. A Referer that is the address
    of a stream has advice of its own: see add_referer_advice."""
    if not owner or owner == computed or is_media_link(owner):
        return message
    if failure_kind(message) not in REFUSAL_KINDS:
        return message
    advice = (REFERER_OVER_THE_PLAYERS if computed else REFERER_WHERE_NONE_IS_SENT).format(owner=owner, computed=computed)
    return message if advice in message else f"{message}\n\n{advice}"


# What a person is told after a site's word that it wants a login, of the login they did give: by what the cookies in
# use hold for that site, which is read without asking the site anything.
LOGIN_NOT_IN_COOKIES = "目前選的登入資料裡沒有{site}的登入。請先在那個瀏覽器登入{site}，或重新匯出包含{site}的 cookies.txt，再試一次。"
LOGIN_REFUSED_ANYWAY = "這次已經帶著{site}的登入資料，仍然被拒絕：登入可能已經失效，或這個帳號沒有權限看這則內容（不公開的帳號要先追蹤）。"
LOGIN_NO_LONGER_VALID = "cookies 裡的{site}登入已經失效，這次是以未登入的方式讀取的。請重新登入{site}，再匯出 cookies.txt 或重新選擇瀏覽器。"
# For someone who is not logged in, yt-dlp sends its main question about an Instagram post only when it can pass for
# a browser; without that it is left with what the post's page gives away.
LOGIN_OR_A_BROWSER = "沒有登入時，yt-dlp 對{site}貼文的主要查詢只在可以模擬瀏覽器時才會送出。"
NO_LOGIN, LOGIN_MISSING, LOGIN_PRESENT, LOGIN_STALE = "", "missing", "present", "stale"
LOGIN_STATE_ADVICE = {LOGIN_MISSING: LOGIN_NOT_IN_COOKIES, LOGIN_PRESENT: LOGIN_REFUSED_ANYWAY, LOGIN_STALE: LOGIN_NO_LONGER_VALID}
LOGIN_KINDS = (LOGIN, ANONYMOUS_LIMIT)
SITES_READ_AS_A_BROWSER = ("Instagram",)


def login_advice(site: str, state: str, browser_advice: str = "") -> str:
    """What to add to a failure for want of a login to this site: `state` is what the cookies in use hold for it, one
    of the four above, and `browser_advice` is videocap.impersonation.advice's, empty once the app can pass for a
    browser. "" for a site whose login cookies are not known here."""
    if site not in LOGIN_COOKIES:
        return ""
    parts = [with_site(LOGIN_STATE_ADVICE[state], site)] if state in LOGIN_STATE_ADVICE else []
    if browser_advice and site in SITES_READ_AS_A_BROWSER and state != LOGIN_PRESENT:
        parts.append(with_site(LOGIN_OR_A_BROWSER, site) + browser_advice)
    return "".join(parts)


def add_login_advice(message: str, site: str, state: str, browser_advice: str = "") -> str:
    """A site's word that it wants a login, with a word on the login that was given. Any other failure, and a site
    whose login cookies are not known here, leaves the message as it is."""
    if failure_kind(message) not in LOGIN_KINDS:
        return message
    advice = login_advice(site, state, browser_advice)
    return message if not advice or advice in message else f"{message}\n\n{advice}"


def classify_failure(message: str) -> Optional[tuple[Hint, str]]:
    """The hint a failure gets, from yt-dlp's own words or from words humanize_ytdlp_error already gave it. Those start
    with their hint, and quote only the start of the original, which may have lost the part that named the reason."""
    for hint in YTDLP_ERROR_HINTS:
        if hint.begins(message):
            given = given_hint_pattern(hint.other).match(message) if hint.other else None
            return hint, given.group(0) if given else str(hint.youtube)
    return matching_hint(message.removeprefix("ERROR: ").strip())


def failure_kind(message: str) -> Optional[str]:
    """What kind of failure this is, such as "rate_limit", whichever site it happened on and whether or not it was
    already put in words for the person."""
    classified = classify_failure(message)
    return classified[0].kind if classified else None


def failure_hint(message: str) -> Optional[str]:
    """The hint this failure gets, or got."""
    classified = classify_failure(message)
    return classified[1] if classified else None


def is_rate_limited(message: str) -> bool:
    """HTTP 429 or a site's check for bots: more requests now only make it last longer."""
    return failure_kind(message) in (RATE_LIMIT, BOT_CHECK)


def is_network_loss(message: str) -> bool:
    """The connection dropped or never came up, which often passes by itself."""
    return failure_kind(message) in (CONNECTION_LOST, UNREACHABLE)


def is_unreachable(message: str) -> bool:
    """The site could not be reached at all, as with a mistyped address, rather than lost during a download."""
    return failure_kind(message) == UNREACHABLE


def warns_of_missing_js_runtime(warnings: Iterable[str]) -> bool:
    return any(marker in warning.lower() for warning in warnings for marker in JS_RUNTIME_MARKERS)


def js_runtime_hint(warnings: Iterable[str]) -> str:
    """What to say of the formats that a run's warnings tell are missing: that there is no JavaScript runtime, when
    yt-dlp said it found none, and otherwise that it could not work out what YouTube's player asks for, which a newer
    yt-dlp most often can."""
    found_none = any(marker in warning.lower() for warning in warnings for marker in NO_JS_RUNTIME_MARKERS)
    return JS_RUNTIME_HINT if found_none else CHALLENGE_UNSOLVED_HINT


def explain_missing_js_runtime(raw_errors: list[str], errors: list[str], lower_quality: list[str], hint: str = JS_RUNTIME_HINT) -> None:
    """Adds `hint`, which js_runtime_hint chose, to the humanized errors, after yt-dlp warned that it had no JavaScript
    runtime or could not solve a challenge.

    It goes on the first error that causes; a private or removed video fails for its own reason. Without such an
    error, videos that came out below the chosen quality get a message of their own."""
    caused = [index for index, message in enumerate(raw_errors) if any(marker in message.lower() for marker in MISSING_FORMAT_MARKERS)]
    if caused:
        if hint not in errors[caused[0]]:
            errors[caused[0]] = f"{errors[caused[0]]}\n\n{hint}"
    elif lower_quality:
        errors.append(f"{'；'.join(lower_quality)}。{hint}")


def extract_failed_video_id(message: str) -> Optional[str]:
    """yt-dlp names the failing video in its message, which is the only way to retry just that one."""
    match = YOUTUBE_ERROR_ID_RE.search(message)
    return match.group(1) if match else None
