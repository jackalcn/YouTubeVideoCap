"""Which site a link belongs to. YouTube is what the app was built for; this machine's owner may also download from
the other sites yt-dlp knows, from direct links to a media file, and from ordinary pages that hold a video."""

from __future__ import annotations

import functools
import hashlib
import ipaddress
import time
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional
from urllib.parse import unquote, urldefrag, urlparse, urlunparse

from videocap.config import YOUTUBE_HOSTS


# The same YouTube pages under another name. One spelling keeps duplicates together, and yt-dlp's clip pattern has no
# mobile host.
HOST_ALIASES = {"m.youtube.com": "www.youtube.com", "youtubekids.com": "www.youtube.com", "www.youtubekids.com": "www.youtube.com"}
STUDIO_HOST = "studio.youtube.com"

# Parameters that only say where a click came from. Everything else on another site's link is left exactly as it was
# written: a direct link's signature stops working when a parameter is dropped, reordered or encoded another way.
TRACKING_PREFIXES = ("utm_",)
TRACKING_NAMES = frozenset({"fbclid", "gclid", "dclid", "msclkid", "igshid", "igsh", "yclid", "mc_cid", "mc_eid"})
# Sites whose every link is theirs, whether or not yt-dlp has an extractor for its shape. What their own "share" buttons
# give (facebook.com/share/..., fb.watch/..., instagram.com/share/...) has none: yt-dlp follows where such a link leads,
# and the extractor of the page it leads to takes over.
HOST_SITES = (("facebook.com", "Facebook"), ("fb.watch", "Facebook"), ("instagram.com", "Instagram"), ("instagr.am", "Instagram"))
# What those sites' pages and share buttons add to a link to say who shared it and from where. Only on that site's own
# links: another site may give these names a meaning. What names the video itself (v, story_fbid, id, fbid, set, href)
# is not among them.
SITE_TRACKING_NAMES = {
    "Facebook": frozenset(
        {"mibextid", "rdid", "share_url", "sfnsn", "extid", "ref", "refsrc", "_rdr", "paipv", "eav", "notif_id", "notif_t", "acontext"}
    ),
    # Which picture of a post was on screen. yt-dlp lists every video of the post whatever this says.
    "Instagram": frozenset({"img_index"}),
}
# Names that come with an index after them: __cft__[0], which a link may also spell __cft__%5B0%5D.
SITE_TRACKING_PREFIXES = {"Facebook": ("__cft__", "__xts__", "__tn__")}
# The cookies that say a browser is logged in to a site, and the domain they are set for. yt-dlp's Instagram extractor
# goes by the same one; Facebook sets its two together.
LOGIN_COOKIES = {"Facebook": ("facebook.com", ("c_user", "xs")), "Instagram": ("instagram.com", ("sessionid",))}

# Names that only a machine's own network answers to: its own (RFC 6761), those found on the local link (mDNS), and the
# suffixes that home and office networks give their machines. None is a suffix of the public internet.
PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
# A link that ends in one of these names a media file or a stream's playlist itself.
MEDIA_LINK_EXTENSIONS = frozenset(
    {".mp4", ".webm", ".mkv", ".mov", ".m4v", ".flv", ".avi", ".ts", ".m3u8", ".mpd", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wav"}
)
# Services whose every video is encrypted (DRM). Nothing can be downloaded from them, and nothing is tried.
PROTECTED_HOSTS = (
    "netflix.com",
    "disneyplus.com",
    "primevideo.com",
    "hulu.com",
    "max.com",
    "hbomax.com",
    "tv.apple.com",
    "peacocktv.com",
    "paramountplus.com",
    "kktv.me",
    "catchplay.com",
    "video.friday.tw",
    "myvideo.net.tw",
    "litv.tv",
    "hamivideo.hinet.net",
)
# yt-dlp's own list of such sites answers through this extractor.
PROTECTED_EXTRACTOR = "KnownDRM"
# yt-dlp names what these find after the file or the page, so two sites can give the same name.
URL_NAMED_EXTRACTORS = frozenset({"generic", "html5mediaembed"})
# How much of a file says what kind it is: enough for two packets of a transport stream.
MEDIA_SNIFF_BYTES = 512
TS_PACKET_BYTES = 188
TS_SYNC_BYTE = 0x47
# The name part of a URL-keyed ID. yt-dlp's own can be a whole address, and the ID goes into file names.
URL_KEYED_NAME_LENGTH = 40
# How the sites people ask for most are shown; yt-dlp's extractor names start with these.
SITE_NAMES = (
    ("youtube", "YouTube"),
    ("vimeo", "Vimeo"),
    ("bilibili", "Bilibili"),
    ("facebook", "Facebook"),
    ("instagram", "Instagram"),
    ("twitter", "X（Twitter）"),
    ("tiktok", "TikTok"),
    ("douyin", "抖音"),
    ("twitch", "Twitch"),
    ("dailymotion", "Dailymotion"),
    ("niconico", "Niconico"),
    ("soundcloud", "SoundCloud"),
    ("reddit", "Reddit"),
    ("bluesky", "Bluesky"),
    ("weibo", "微博"),
    ("xiaohongshu", "小紅書"),
    ("archiveorg", "Internet Archive"),
)


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def is_private_address(address: str) -> bool:
    """Whether this IP address, written the ordinary way, is this machine's own or one of a private network: anything
    that is not an address of the public internet. Text that is no address at all counts as one too."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return True
    # ::ffff:127.0.0.1 is 127.0.0.1 to whatever connects to it, which not every Python's ipaddress says.
    mapped = getattr(parsed, "ipv4_mapped", None)
    parsed = mapped if mapped is not None else parsed
    return not parsed.is_global or parsed.is_multicast


def ipv4_number(part: str) -> Optional[int]:
    """One part of an IPv4 address as a browser reads it: decimal, octal after a 0, hexadecimal after 0x."""
    digits, base = (part[2:], 16) if part.startswith("0x") else (part[1:], 8) if len(part) > 1 and part.startswith("0") else (part, 10)
    if not digits:
        return 0 if base == 16 else None
    try:
        # int() also takes signs, spaces and underscores, which no address has.
        return int(digits, base) if digits.isascii() and digits.isalnum() else None
    except ValueError:
        return None


def spelled_ipv4(host: str) -> Optional[str]:
    """The IPv4 address that a host made of numbers stands for, as the URL standard reads it and as what connects
    reads it: 127.1, 2130706433, 0x7f.0.0.1 and 0177.0.0.1 are all 127.0.0.1. None for a host that is a name. "" for
    one that ends in a number and is no address, which no name does."""
    parts = host.split(".")
    if ipv4_number(parts[-1]) is None:
        return None
    numbers = [ipv4_number(part) for part in parts]
    if len(parts) > 4 or any(number is None for number in numbers):
        return ""
    *leading, last = [number for number in numbers if number is not None]
    if any(number > 255 for number in leading) or last >= 256 ** (4 - len(leading)):
        return ""
    value = last + sum(number << (8 * (3 - position)) for position, number in enumerate(leading))
    return str(ipaddress.IPv4Address(value))


def is_private_host(host: str) -> bool:
    """Whether a host, by how it is written alone, is this machine or one of its own network: localhost, a name with
    no dot or with a suffix only a private network gives, or a private address in any of the ways one can be written.
    Nothing is looked up, so a name that only resolves to such an address is not caught here. A page that leads a
    reader to such a host would have the app ask this machine's own network on the page's behalf."""
    name = host.lower().removesuffix(".")
    if not name:
        return False
    if ":" in name:
        return is_private_address(name)
    address = spelled_ipv4(name)
    if address is not None:
        return not address or is_private_address(address)
    return name == "localhost" or "." not in name or name.endswith(PRIVATE_SUFFIXES)


def merge_http_headers(*parts: Mapping[str, str]) -> dict[str, str]:
    """Headers from several sources, the later ones winning. Names are matched without regard to case, as HTTP does and
    as yt-dlp does when it adds its own. A value has no spaces around it: --add-headers "Referer: https://..." leaves
    the one after the colon in the value."""
    merged: dict[str, str] = {}
    for part in parts:
        for name, value in part.items():
            merged[name.title()] = str(value).strip()
    return merged


def referer_in(headers: Mapping[str, Any]) -> str:
    """The Referer among these headers, or "" when there is none."""
    return next((str(value).strip() for name, value in headers.items() if str(name).lower() == "referer"), "")


def is_youtube_host(host: str) -> bool:
    return host in YOUTUBE_HOSTS or host in HOST_ALIASES or host == STUDIO_HOST


def is_youtube_url(url: str) -> bool:
    return is_youtube_host(host_of(url))


def site_of_host(host: str) -> str:
    """The site a host is one of, by its name alone: "Facebook" for fb.watch and for any host of facebook.com. "" for a
    host of no site in HOST_SITES."""
    host = host.lower()
    return next((site for domain, site in HOST_SITES if host == domain or host.endswith(f".{domain}")), "")


def is_tracking_parameter(name: str, site: str = "") -> bool:
    """Whether a parameter of this name only says where a click came from. `site` is the site the link is of, by
    site_of_host, whose own such names count on its links alone."""
    # A name may be written encoded: __cft__%5B0%5D is __cft__[0].
    name = unquote(name).lower()
    if name.startswith(TRACKING_PREFIXES) or name in TRACKING_NAMES:
        return True
    return name in SITE_TRACKING_NAMES.get(site, ()) or name.startswith(SITE_TRACKING_PREFIXES.get(site, ()))


def strip_tracking(url: str) -> str:
    """The link without the parameters known to track a click, and otherwise untouched."""
    try:
        parsed = urlparse(url)
        site = site_of_host(parsed.hostname or "")
    except ValueError:
        return url
    parts = parsed.query.split("&") if parsed.query else []
    kept = [part for part in parts if not is_tracking_parameter(part.partition("=")[0], site)]
    if len(kept) == len(parts):
        return url
    return urlunparse(parsed._replace(query="&".join(kept)))


def is_media_link(url: str) -> bool:
    try:
        path = urlparse(url).path.lower()
    except ValueError:
        return False
    return any(path.endswith(extension) for extension in MEDIA_LINK_EXTENSIONS)


def is_protected_host(host: str) -> bool:
    return any(host == protected or host.endswith(f".{protected}") for protected in PROTECTED_HOSTS)


@functools.cache
def dedicated_extractors() -> tuple[Any, ...]:
    from yt_dlp.extractor import gen_extractor_classes

    return tuple(ie for ie in gen_extractor_classes() if ie.IE_NAME != "generic")


@functools.lru_cache(maxsize=4096)
def extractor_for(url: str) -> str:
    """The yt-dlp extractor written for this link's site, or "" when only the generic one would take the link."""
    for ie in dedicated_extractors():
        try:
            if ie.suitable(url):
                return str(ie.ie_key())
        except Exception:
            continue
    return ""


def link_kind(url: str) -> str:
    """youtube; protected (all DRM, nothing to download); known (a site yt-dlp has an extractor for); media (a direct
    link to a file or stream); or page (any other web page, which may or may not hold a video)."""
    host = host_of(url)
    if is_youtube_host(host):
        return "youtube"
    if is_protected_host(host):
        return "protected"
    if is_media_link(url):
        return "media"
    extractor = extractor_for(url)
    if extractor == PROTECTED_EXTRACTOR:
        return "protected"
    # A share link of a site in HOST_SITES is that site's video, not a page that may or may not hold one.
    return "known" if extractor or site_of_host(host) else "page"


def has_own_extractor(url: str) -> bool:
    """Whether yt-dlp has an extractor written for this very link, YouTube's included. For what a page embeds, which a
    site's name alone says too little of: the like button and the "find us" box in a page are Facebook's as well, and
    link_kind calls them known, but neither is a video."""
    kind = link_kind(url)
    return kind == "youtube" or (kind == "known" and bool(extractor_for(url)))


def site_label(extractor: str, url: str = "") -> str:
    """The site's name for the person, from the yt-dlp extractor that handled the link."""
    key = extractor.lower()
    if not key or key in URL_NAMED_EXTRACTORS:
        named = site_of_host(host_of(url))
        if named and not is_media_link(url):
            return named
        host = host_of(url) or "其他網站"
        return f"{host}（直接連結）" if is_media_link(url) else f"{host}（一般網頁）"
    return next((name for prefix, name in SITE_NAMES if key.startswith(prefix)), extractor)


def site_of_url(url: str) -> str:
    """The site's name before anything was fetched, from the link alone."""
    if is_youtube_url(url):
        return "YouTube"
    return site_label(extractor_for(url), url)


@dataclass(frozen=True)
class SiteLogin:
    """What a set of cookies holds of a site's login: whether it is there, and when it runs out. Never what the
    cookies hold, which is as good as the account's password."""

    site: str
    present: bool
    # Seconds since 1970, of the cookie that runs out first. None for a login with no date, and for none at all.
    expires: Optional[float] = None


def site_login(cookies: Iterable[Any], site: str, now: Optional[float] = None) -> SiteLogin:
    """The login to this site among these cookies, which are http.cookiejar's. A cookie past its date, an empty one and
    one set for another site do not count; a site that logs in with two cookies needs both."""
    domain, names = LOGIN_COOKIES[site]
    now = time.time() if now is None else now
    found: dict[str, Optional[float]] = {}
    for cookie in cookies:
        cookie_domain = str(cookie.domain or "").lstrip(".").lower()
        if cookie.name not in names or not cookie.value or not (cookie_domain == domain or cookie_domain.endswith(f".{domain}")):
            continue
        if cookie.expires and cookie.expires <= now:
            continue
        found[cookie.name] = float(cookie.expires) if cookie.expires else None
    if not all(name in found for name in names):
        return SiteLogin(site, False)
    dated = [expires for expires in found.values() if expires]
    return SiteLogin(site, True, min(dated) if dated else None)


def url_keyed_id(raw_id: str, page_url: str, media_url: str = "") -> str:
    """An ID for what a URL-named extractor found, which also says where it was found: "clip" becomes "clip-3f9a1c2e".
    Two sites' clip.mp4 would otherwise count as one video in the download archive and in file names.

    The same link always gives the same ID, so a download can be continued or recognised later. Click trackers and
    the part after "#" do not count; a signed link whose signature changed is, to this, another link."""
    page = urldefrag(strip_tracking(page_url)).url
    parts = [raw_id, page]
    try:
        media_path = urlparse(media_url).path
        page_path = urlparse(page).path
    except ValueError:
        media_path = page_path = ""
    # Two players on one page can point at files of the same name in different folders.
    if media_path and media_path != page_path:
        parts.append(media_path)
    digest = hashlib.sha1("\n".join(parts).encode("utf-8", errors="replace")).hexdigest()[:8]
    return f"{raw_id[:URL_KEYED_NAME_LENGTH]}-{digest}"


def media_extension_from_bytes(data: bytes) -> str:
    """The extension for a media file that starts with these bytes, or "" when they are no kind known here. For a
    direct link whose address has no extension and whose server calls the file plain data."""
    if data[4:8] == b"ftyp":
        brand = data[8:12]
        return "mov" if brand == b"qt  " else "m4a" if brand in (b"M4A ", b"M4B ") else "mp4"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        # Matroska and WebM start alike, and name themselves a few bytes in.
        return "webm" if b"webm" in data[:64] else "mkv"
    if data.startswith(b"OggS"):
        return "ogv" if b"theora" in data else "opus" if b"OpusHead" in data else "ogg"
    if data.startswith(b"RIFF"):
        return {b"AVI ": "avi", b"WAVE": "wav"}.get(data[8:12], "")
    if data.startswith(b"FLV"):
        return "flv"
    if data.startswith(b"fLaC"):
        return "flac"
    # An MP3 starts with its tags, or with a frame: eleven set bits, then the layer.
    if data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE6) == 0xE2):
        return "mp3"
    if data.startswith(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"):
        return "wmv"
    if data.startswith(b"\x00\x00\x01\xba"):
        return "mpg"
    # A transport stream is a run of 188-byte packets, each starting with the same byte.
    if len(data) > TS_PACKET_BYTES and data[0] == TS_SYNC_BYTE and data[TS_PACKET_BYTES] == TS_SYNC_BYTE:
        return "ts"
    return ""
