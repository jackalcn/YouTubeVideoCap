from __future__ import annotations

import copy
import io
from pathlib import Path
from typing import Any

import pytest
import yt_dlp

import videocap.inspector as inspector
from videocap.config import EXPIRED_LOGIN_MESSAGE, NO_LOGIN_COOKIES_MESSAGE, YOUTUBE_EXTRACTORS
from videocap.inspector import (
    collect_audio_languages,
    collect_resolutions,
    describe_formats,
    describe_selected_format,
    flatten_subtitle_tracks,
    format_video_details,
    iter_video_entries,
    rows_to_csv,
    summarize_reports,
)
from videocap.options import AccessLimits, DownloadOptions, options_from_spec
from videocap.settings import DownloadSettings, JobSpec


VIDEO_ONLY = {
    "format_id": "137",
    "vcodec": "avc1.640028",
    "acodec": "none",
    "ext": "mp4",
    "resolution": "1920x1080",
    "width": 1920,
    "height": 1080,
    "fps": 30.0,
    "dynamic_range": "SDR",
    "filesize": 1024 * 1024 * 50,
    "tbr": 2500.0,
}
AUDIO_ONLY = {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "ext": "m4a", "filesize": 1024 * 1024 * 5, "language": "ja", "tbr": 128.0}
STORYBOARD = {"format_id": "sb0", "vcodec": "none", "acodec": "none", "ext": "mhtml", "format_note": "storyboard"}


def test_format_list_is_best_first_and_hides_storyboards() -> None:
    rows = describe_formats([STORYBOARD, AUDIO_ONLY, VIDEO_ONLY])
    assert [row["格式ID"] for row in rows] == ["137", "140"]
    assert rows[0]["類型"] == "僅影像"
    assert rows[0]["大小"] == "50.00 MB" or rows[0]["大小"] == "50 MB"
    assert rows[1]["類型"] == "僅音訊"
    assert rows[1]["語言"] == "ja"
    assert rows[1]["解析度"] == ""


def test_selected_format_summary_adds_up_streams() -> None:
    label, size = describe_selected_format({"requested_formats": [VIDEO_ONLY, AUDIO_ONLY]})
    assert label == "1080p avc1 + mp4a"
    assert size == 1024 * 1024 * 55


def test_selected_single_file() -> None:
    label, size = describe_selected_format({"vcodec": "vp9", "acodec": "opus", "height": 2160, "fps": 60, "filesize_approx": 9})
    assert label == "2160p60 vp9 + opus"
    assert size == 9


def test_selected_format_names_hdr() -> None:
    label, _ = describe_selected_format({"vcodec": "vp9.2", "acodec": "none", "height": 1080, "dynamic_range": "HDR10"})
    assert label == "1080p vp9 HDR10"


def test_resolutions_use_the_short_side_for_vertical_videos() -> None:
    formats = [{"vcodec": "avc1", "width": 1080, "height": 1920}, {"vcodec": "avc1", "width": 720, "height": 1280}, AUDIO_ONLY]
    assert collect_resolutions(formats) == [1080, 720]


def test_audio_languages() -> None:
    assert collect_audio_languages([AUDIO_ONLY, {**AUDIO_ONLY, "language": "en"}, VIDEO_ONLY]) == ["en", "ja"]


# Formats that name no codecs: a direct link's file, which yt-dlp knows only by its extension, and archive.org's files,
# which have picture sizes as well. None is "not known"; "none" is "not there".
DIRECT_FILE = {"format_id": "mp4", "url": "https://a.example/clip.mp4", "ext": "mp4", "vcodec": None, "acodec": None, "dynamic_range": "SDR"}
ARCHIVE_ORG_FORMATS = [
    {"format_id": "0", "url": "https://archive.org/0.mp4", "ext": "mp4", "width": 321, "height": 240, "vcodec": None, "acodec": None, "filesize": 4340249, "format_note": "derivative"},
    {"format_id": "1", "url": "https://archive.org/1.mpg", "ext": "mpg", "width": 321, "height": 240, "vcodec": None, "acodec": None, "filesize": 10458000, "format_note": "original"},
    {"format_id": "2", "url": "https://archive.org/2.ogv", "ext": "ogv", "width": 400, "height": 304, "vcodec": None, "acodec": None, "filesize": 4062895, "format_note": "derivative"},
]  # fmt: skip


def test_a_direct_links_format_is_listed_with_what_is_known() -> None:
    assert describe_formats([DIRECT_FILE]) == [
        {"格式ID": "mp4", "類型": "影像", "解析度": "", "FPS": "", "動態範圍": "", "容器": "mp4", "影像編碼": "未知", "音訊編碼": "未知",
         "語言": "", "大小": "", "位元率": "", "備註": ""},
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("fmt", "kind", "video_codec", "audio_codec"),
    [
        # An audio file served as audio says it has no picture, but not which codec its sound is in.
        ({"format_id": "wav", "ext": "wav", "vcodec": "none", "acodec": None}, "僅音訊", "", "未知"),
        ({"format_id": "m4a", "ext": "m4a", "vcodec": None, "acodec": None}, "僅音訊", "", "未知"),
        ({"format_id": "mp3", "ext": "mp3", "vcodec": None, "acodec": "mp3"}, "僅音訊", "", "mp3"),
        # Nothing at all is known of a file without an extension.
        ({"format_id": "0", "ext": "unknown_video", "vcodec": None, "acodec": None}, "未知", "未知", "未知"),
        ({"format_id": "hls", "ext": "mp4", "vcodec": "avc1.4d401f", "acodec": None}, "影像", "avc1", "未知"),
    ],
)
def test_formats_without_codecs_say_what_they_hold(fmt: dict[str, Any], kind: str, video_codec: str, audio_codec: str) -> None:
    (row,) = describe_formats([fmt])
    assert (row["類型"], row["影像編碼"], row["音訊編碼"]) == (kind, video_codec, audio_codec)


def test_a_site_that_lists_only_picture_sizes_shows_every_file_as_a_video() -> None:
    rows = describe_formats(ARCHIVE_ORG_FORMATS)
    assert [row["格式ID"] for row in rows] == ["2", "1", "0"]
    assert all(row["類型"] == "影像" and row["影像編碼"] == "未知" for row in rows)
    assert rows[0]["容器"] == "ogv" and rows[0]["解析度"] == "400x304" and rows[0]["大小"]
    assert collect_resolutions(ARCHIVE_ORG_FORMATS) == [304, 240]


@pytest.mark.parametrize(
    ("info", "label", "size"),
    [
        ({**ARCHIVE_ORG_FORMATS[2], "resolution": "400x304"}, "304p ogv", 4062895),
        # Nothing else is known of a direct link's file, not even its size.
        (DIRECT_FILE, "mp4", 0),
        ({"vcodec": "none", "acodec": None, "ext": "wav"}, "wav", 0),
        ({"vcodec": None, "acodec": "mp3", "ext": "mp3"}, "mp3", 0),
    ],
)
def test_a_picked_file_without_codecs_is_named_by_its_picture_and_container(info: dict[str, Any], label: str, size: int) -> None:
    assert describe_selected_format(info) == (label, size)
    assert "None" not in label


def test_only_what_yt_dlp_says_makes_another_sites_entry_a_list() -> None:
    assert inspector.is_container_entry({"_type": "playlist", "id": "album"})
    assert inspector.is_container_entry({"id": "tab", "entries": []})
    assert inspector.is_container_entry({"_type": "url", "url": "https://www.youtube.com/playlist?list=PL1"})
    # Another site's links mean what that site says, so their shape tells nothing.
    assert not inspector.is_container_entry({"_type": "url", "url": "https://example.com/playlist?list=PL1"})
    assert not inspector.is_container_entry({"_type": "url", "ie_key": "VimeoChannel", "url": "https://vimeo.com/channels/staffpicks"})


def test_subtitle_tracks_hide_live_chat() -> None:
    rows = flatten_subtitle_tracks({"en": [{"ext": "srt", "name": "English"}], "live_chat": [{"ext": "json"}], "de": []})
    assert rows == [{"語言": "en", "名稱": "English", "格式": "srt"}]
    assert flatten_subtitle_tracks(None) == []


def test_details_line() -> None:
    details = format_video_details(
        {"duration_string": "19", "upload_date": "20050424", "view_count": 1000, "availability": "subscriber_only", "license": "Creative Commons Attribution license"}
    )
    assert details == ["長度 0:19", "上傳於 2005-04-24", "1,000 次觀看", "會員專屬", "Creative Commons 授權"]


def test_nested_channel_tabs_flatten() -> None:
    info = {"entries": [{"entries": [{"id": "a"}, None]}, {"id": "b"}]}
    assert [entry["id"] for entry in iter_video_entries(info)] == ["a", "b"]


def test_summary_lights() -> None:
    assert summarize_reports([])[0] == ""
    assert summarize_reports([{"error": "壞了"}])[0] == "red"
    assert summarize_reports([{"is_live": True, "error": ""}])[0] == "yellow"
    assert summarize_reports([{"error": "", "manual_rows": [], "auto_rows": []}])[0] == "yellow"
    assert summarize_reports([{"error": "", "manual_rows": [{"語言": "en"}]}])[0] == "green"
    assert summarize_reports([{"error": "", "is_playlist": True, "entries": [{"id": "a"}]}]) == ("green", "連結可用。")  # type: ignore[typeddict-item]


def test_csv_opens_correctly_in_excel_and_blocks_formulas() -> None:
    data = rows_to_csv([{"標題": "=HYPERLINK(\"http://evil\")", "數字": 5, "安全": "一般文字"}])
    assert data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8-sig")
    assert "'=HYPERLINK" in text
    assert "一般文字" in text
    assert rows_to_csv([]) == b"\xef\xbb\xbf"


def test_search_uses_only_youtube_and_returns_watch_links(monkeypatch: Any) -> None:
    class FakeYDL:
        opts: dict[str, Any] = {}

        def __init__(self, opts: dict[str, Any]) -> None:
            FakeYDL.opts = opts

        def __enter__(self) -> FakeYDL:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
            FakeYDL.opts["url"] = url
            return {"entries": [{"id": "abc123def45", "title": "T", "duration": 65, "view_count": 5, "uploader": "U", "thumbnails": [{"url": "http://thumb"}]}, {"title": "no id"}]}

    monkeypatch.setattr(inspector.yt_dlp, "YoutubeDL", FakeYDL)
    results = inspector.search_youtube("cats", 3, inspector.LoginSource())
    assert FakeYDL.opts["url"] == "ytsearch3:cats"
    assert FakeYDL.opts["allowed_extractors"] == YOUTUBE_EXTRACTORS
    assert results == [
        {
            "id": "abc123def45",
            "title": "T",
            "url": "https://www.youtube.com/watch?v=abc123def45",
            "channel": "U",
            "duration": "1:05",
            "views": 5,
            "thumbnail": "http://thumb",
        }
    ]


def test_seeding_counts_every_tab_of_a_channel(monkeypatch: Any) -> None:
    class FakeYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> FakeYDL:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
            return {"title": "C", "entries": [{"entries": [{"id": "v1"}, {"id": "v2"}]}, {"entries": [{"id": "s1"}, {"id": "s2"}]}]}

    monkeypatch.setattr(inspector.yt_dlp, "YoutubeDL", FakeYDL)
    assert inspector.list_recent_video_ids("u", 2, inspector.LoginSource()) == ("C", ["v1", "v2", "s1", "s2"])


# ---- inspect_link and the login checks, with the real YoutubeDL minus its network requests ----


class OfflineYDL(yt_dlp.YoutubeDL):
    """The real YoutubeDL, so names and format choices are real; only what YouTube would answer is made up."""

    answer: Any = None
    page = ""

    def extract_info(self, url: str, download: bool = True, *args: Any, **kwargs: Any) -> Any:
        answer = OfflineYDL.answer
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            return answer(self)
        return self.process_ie_result({"extractor": "youtube", "extractor_key": "Youtube", "webpage_url": url, **answer}, download=False)

    def urlopen(self, request: Any) -> Any:
        return io.BytesIO(OfflineYDL.page.encode("utf-8"))


@pytest.fixture
def offline_ydl(monkeypatch: pytest.MonkeyPatch) -> type[OfflineYDL]:
    monkeypatch.setattr(inspector.yt_dlp, "YoutubeDL", OfflineYDL)
    monkeypatch.setattr(inspector, "get_ffmpeg_status", lambda: (True, "ffmpeg"))
    return OfflineYDL


def link_options(**settings: Any) -> DownloadOptions:
    spec = JobSpec(url="https://youtu.be/abcdefghijk", settings=DownloadSettings(**settings), output_dir="out")
    return options_from_spec(spec, AccessLimits())


def stream(format_id: str, ext: str, vcodec: str, acodec: str, **extra: Any) -> dict[str, Any]:
    return {"format_id": format_id, "url": f"https://x/{format_id}", "ext": ext, "vcodec": vcodec, "acodec": acodec, "filesize": 1000, **extra}


PLAYABLE = {
    "id": "abcdefghijk",
    "title": "Song",
    "duration": 100,
    "formats": [
        stream("137", "mp4", "avc1", "none", height=1080, width=1920),
        stream("140", "m4a", "none", "mp4a.40.2"),
        stream("251", "webm", "none", "opus"),
    ],
}
PRIVATE = "[youtube] abcdefghijk: Private video. Sign in if you have been granted access to this video"


def unplayable(ydl: OfflineYDL) -> Any:
    # What YoutubeIE does when ignore_no_formats_error is set: the reason becomes a warning, and no formats remain.
    if not ydl.params.get("ignore_no_formats_error"):
        raise yt_dlp.utils.DownloadError(f"ERROR: {PRIVATE}")
    ydl.report_warning(PRIVATE)
    ydl.report_warning("No video formats found!")
    return {"id": "abcdefghijk", "title": "youtube video #abcdefghijk", "formats": []}


@pytest.mark.parametrize("media_type", ["video", "audio", "none"])
def test_a_video_that_cannot_be_played_is_reported_as_an_error(offline_ydl: type[OfflineYDL], media_type: str) -> None:
    offline_ydl.answer = unplayable
    report = inspector.inspect_link("https://youtu.be/abcdefghijk", link_options(media_type=media_type))
    assert "私人影片" in report["error"]
    assert summarize_reports([report])[0] == "red"


def test_no_formats_after_a_js_runtime_warning_explains_the_runtime(offline_ydl: type[OfflineYDL]) -> None:
    def without_runtime(ydl: OfflineYDL) -> Any:
        ydl.report_warning("[youtube] No supported JavaScript runtime could be found. Some formats may be missing.")
        ydl.report_warning("No video formats found!")
        return {"id": "abcdefghijk", "title": "Song", "formats": []}

    offline_ydl.answer = without_runtime
    report = inspector.inspect_link("https://youtu.be/abcdefghijk", link_options())
    assert "JavaScript" in report["error"] and "安裝 Deno" in report["error"]

    # With a runtime, what yt-dlp could not work out is its own to mend, by an update.
    def unsolved(ydl: OfflineYDL) -> Any:
        ydl.report_warning(
            "[youtube] abcdefghijk: n challenge solving failed: Some formats may be missing. "
            "Ensure you have a supported JavaScript runtime and challenge solver script distribution installed."
        )
        ydl.report_warning("No video formats found!")
        return {"id": "abcdefghijk", "title": "Song", "formats": []}

    offline_ydl.answer = unsolved
    report = inspector.inspect_link("https://youtu.be/abcdefghijk", link_options())
    assert "yt-dlp 太舊" in report["error"] and "檢查新版本" in report["error"] and "這台電腦目前沒有可用的" not in report["error"]
    # A video refused for its own reason keeps only that reason.
    offline_ydl.answer = unplayable
    assert "JavaScript" not in inspector.inspect_link("https://youtu.be/abcdefghijk", link_options())["error"]


def test_an_empty_list_is_not_called_usable() -> None:
    assert summarize_reports([{"error": "", "is_playlist": True, "entries": []}])[0] == "yellow"
    assert summarize_reports([{"error": "", "is_playlist": True, "entries": [{"id": "a"}]}]) == ("green", "連結可用。")  # type: ignore[typeddict-item]


def test_a_channel_root_lists_its_tabs(offline_ydl: type[OfflineYDL]) -> None:
    offline_ydl.answer = lambda ydl: {
        "id": "UC1", "title": "Channel", "playlist_count": 2,
        "entries": [{"id": "videos", "entries": [{"id": "v1", "title": "One"}]}, {"id": "shorts", "entries": [{"id": "s1", "title": "Two"}]}],
    }  # fmt: skip
    report = inspector.inspect_link("https://www.youtube.com/@channel", link_options())
    assert report["is_nested"] is True
    assert report["entry_count"] is None
    assert [entry["id"] for entry in report["entries"]] == ["v1", "s1"]


def test_a_channels_playlists_tab_lists_playlists_to_download_one_by_one(offline_ydl: type[OfflineYDL]) -> None:
    def playlist(number: int) -> dict[str, Any]:
        return {"_type": "url", "ie_key": "YoutubeTab", "id": f"PL{number}", "title": f"P{number}",
                "url": f"https://www.youtube.com/playlist?list=PL{number}"}  # fmt: skip

    offline_ydl.answer = lambda ydl: {"id": "UC1", "title": "C - Playlists", "playlist_count": 3, "entries": [playlist(n) for n in (1, 2, 3)]}
    report = inspector.inspect_link("https://www.youtube.com/@channel/playlists", link_options())
    # Picked rows are then queued as links of their own; as positions they would select videos of the first playlist.
    assert report["is_nested"] is True
    assert [entry["url"] for entry in report["entries"]][:2] == [
        "https://www.youtube.com/playlist?list=PL1",
        "https://www.youtube.com/playlist?list=PL2",
    ]


def test_a_plain_playlist_is_not_mistaken_for_a_list_of_lists(offline_ydl: type[OfflineYDL]) -> None:
    videos = [{"_type": "url", "ie_key": "Youtube", "id": f"video{n:06d}", "url": f"https://www.youtube.com/watch?v=video{n:06d}"} for n in (1, 2)]
    offline_ydl.answer = lambda ydl: {"id": "PL1", "title": "List", "playlist_count": 2, "entries": videos}
    report = inspector.inspect_link("https://www.youtube.com/playlist?list=PL1", link_options())
    assert report["is_nested"] is False
    # YouTube's videos keep their IDs wherever the list moves them, so they are picked by ID.
    assert report["entries_have_ids"] is True


def test_a_youtube_list_with_an_entry_without_an_id_is_picked_by_position(offline_ydl: type[OfflineYDL]) -> None:
    videos = [flat_video(1), {"_type": "url", "ie_key": "Youtube", "url": "https://www.youtube.com/watch?v=video000002"}]
    offline_ydl.answer = lambda ydl: {"id": "PL1", "title": "List", "playlist_count": 2, "entries": videos}
    report = inspector.inspect_link("https://www.youtube.com/playlist?list=PL1", link_options())
    assert report["entries_have_ids"] is False
    assert [entry["id"] for entry in report["entries"]] == ["video000001", ""]


def test_another_sites_list_keeps_each_entrys_own_link_and_is_picked_by_position(offline_ydl: type[OfflineYDL]) -> None:
    url = "https://vimeo.com/showcase/123"
    entries = [
        {"_type": "url", "ie_key": "Vimeo", "id": "111", "url": "https://vimeo.com/111", "title": "One"},
        # An 11-character ID, which a YouTube watch link could be made from by mistake.
        {"_type": "url", "ie_key": "Vimeo", "id": "abcdefghijk", "url": "https://vimeo.com/abcdefghijk", "title": "Two"},
        {"_type": "url", "ie_key": "Vimeo", "url": "https://vimeo.com/333", "title": "Three"},
        {"_type": "url", "ie_key": "VimeoAlbum", "url": "https://example.com/playlist?list=PL1", "title": "Four"},
    ]
    offline_ydl.answer = {
        "_type": "playlist", "id": "123", "title": "Showcase", "extractor": "vimeo:showcase", "extractor_key": "VimeoShowcase",
        "webpage_url": url, "entries": entries,
    }  # fmt: skip
    report = inspector.inspect_link(url, link_options(expand_playlist=True))
    assert report["error"] == "" and report["site"] == "Vimeo"
    rows = [(entry["index"], entry["id"], entry["url"]) for entry in report["entries"]]
    assert rows == [
        (1, "111", "https://vimeo.com/111"),
        (2, "abcdefghijk", "https://vimeo.com/abcdefghijk"),
        (3, "", "https://vimeo.com/333"),
        (4, "", "https://example.com/playlist?list=PL1"),
    ]
    assert not any("youtube" in str(entry["url"]) for entry in report["entries"])
    assert not any("youtube" in str(row["網址"]) for row in inspector.playlist_export_rows(report["entries"]))
    # Its IDs are its own and may change when the app keys them to their link, so the page picks by position.
    assert report["is_nested"] is False and report["entries_have_ids"] is False


def test_a_fully_read_entrys_link_is_its_page_rather_than_its_stream(offline_ydl: type[OfflineYDL]) -> None:
    url = "https://site.example/list"
    entry = {"id": "a1", "title": "A", "webpage_url": "https://site.example/v/a1", "url": "https://cdn.example/a1.mp4?token=x", "ext": "mp4"}
    offline_ydl.answer = {"_type": "playlist", "id": "list", "title": "List", "extractor_key": "Generic", "webpage_url": url, "entries": [entry]}
    report = inspector.inspect_link(url, link_options(expand_playlist=True))
    assert [entry["url"] for entry in report["entries"]] == ["https://site.example/v/a1"]


def archive_org_film(ydl: OfflineYDL) -> Any:
    url = "https://archive.org/details/oldfilm"
    formats = copy.deepcopy(ARCHIVE_ORG_FORMATS)
    info = {"id": "oldfilm", "title": "Old film", "extractor": "archive.org", "extractor_key": "ArchiveOrg", "webpage_url": url, "formats": formats}
    return ydl.process_ie_result(info, download=False)


def test_a_site_that_lists_no_codecs_gets_a_format_table_and_a_summary(offline_ydl: type[OfflineYDL]) -> None:
    offline_ydl.answer = archive_org_film
    report = inspector.inspect_link("https://archive.org/details/oldfilm", link_options())
    assert report["error"] == ""
    assert len(report["format_rows"]) == 3 and all(row["類型"] == "影像" for row in report["format_rows"])
    # One file, which names no codec. The Ogg copy is sharper, but MP4 is the container asked for and there is one.
    assert report["selected_format"] == "240p mp4" and report["selected_size"] == 4340249
    assert report["resolutions"] == [304, 240]
    assert report["output_name"] == "Old film.mp4"


def test_a_direct_link_without_a_list_of_formats_is_not_called_unplayable(offline_ydl: type[OfflineYDL]) -> None:
    # A file whose server did not say what it is: yt-dlp gives the result itself as its only format, with no list.
    url = "https://a.example/video"
    offline_ydl.answer = {"id": "video", "title": "video", "extractor": "generic", "extractor_key": "Generic", "url": url, "ext": "unknown_video", "direct": True}
    report = inspector.inspect_link(url, link_options())
    assert report["error"] == ""
    assert [(row["類型"], row["容器"], row["大小"]) for row in report["format_rows"]] == [("未知", "unknown_video", "")]
    assert report["selected_size"] == 0


def test_a_drm_protected_video_says_so_rather_than_that_it_has_no_formats(offline_ydl: type[OfflineYDL]) -> None:
    def protected(ydl: OfflineYDL) -> Any:
        # yt-dlp's words when the extractor dropped every format for DRM: the last one is then not "No video formats found!".
        ydl.report_warning("[vimeo] 76979871: This video is DRM protected")
        ydl.report_warning("This video is DRM protected")
        return {"id": "76979871", "title": "Film", "formats": []}

    offline_ydl.answer = protected
    report = inspector.inspect_link("https://vimeo.com/76979871", link_options())
    assert report["error"].startswith("此影片受 DRM 保護，無法下載")


def flat_video(number: int, **fields: Any) -> dict[str, Any]:
    video_id = f"video{number:06d}"
    return {"_type": "url", "ie_key": "Youtube", "id": video_id, "url": f"https://www.youtube.com/watch?v={video_id}", **fields}


def test_a_playlists_videos_export_to_csv_with_whatever_each_one_has(offline_ydl: type[OfflineYDL]) -> None:
    videos = [
        flat_video(1, title="第一集", duration=65, view_count=1234, channel="頻道", upload_date="20240102"),
        # A flat list rarely says when a video was uploaded; yt-dlp may give a timestamp instead.
        flat_video(2, title="=HYPERLINK(\"http://evil\")", uploader="上傳者", timestamp=1704240000),
        flat_video(3),
    ]
    offline_ydl.answer = lambda ydl: {"id": "PL1", "title": "List", "playlist_count": 3, "entries": videos}
    report = inspector.inspect_link("https://www.youtube.com/playlist?list=PL1", link_options())
    rows = inspector.playlist_export_rows(report["entries"])
    watch = "https://www.youtube.com/watch?v=video00000"
    assert rows == [
        {"標題": "第一集", "影片 ID": "video000001", "網址": f"{watch}1", "長度": "1:05", "上傳日期": "2024-01-02", "觀看數": 1234, "頻道": "頻道"},
        {"標題": "=HYPERLINK(\"http://evil\")", "影片 ID": "video000002", "網址": f"{watch}2", "長度": "", "上傳日期": "2024-01-03", "觀看數": "", "頻道": "上傳者"},
        {"標題": "video000003", "影片 ID": "video000003", "網址": f"{watch}3", "長度": "", "上傳日期": "", "觀看數": "", "頻道": ""},
    ]  # fmt: skip

    data = rows_to_csv(rows)
    assert data.startswith(b"\xef\xbb\xbf")
    lines = data.decode("utf-8-sig").splitlines()
    assert lines[0] == "標題,影片 ID,網址,長度,上傳日期,觀看數,頻道"
    assert lines[1] == f"第一集,video000001,{watch}1,1:05,2024-01-02,1234,頻道"
    # A title is a stranger's text, which a spreadsheet must not run as a formula.
    assert lines[2].startswith("\"'=HYPERLINK(")
    assert lines[3] == f"video000003,video000003,{watch}3,,,,"


def test_errors_during_inspection_are_explained(offline_ydl: type[OfflineYDL]) -> None:
    offline_ydl.answer = yt_dlp.utils.DownloadError("ERROR: [youtube] abcdefghijk: Sign in to confirm you are not a bot")
    report = inspector.inspect_link("https://youtu.be/abcdefghijk", link_options())
    assert "驗證身分" in report["error"]


def test_audio_preview_names_the_converted_file(offline_ydl: type[OfflineYDL]) -> None:
    offline_ydl.answer = PLAYABLE
    report = inspector.inspect_link("https://youtu.be/abcdefghijk", link_options(media_type="audio", audio_format="mp3"))
    assert report["output_name"] == "Song.mp3"


@pytest.mark.parametrize(("audio_format", "extension"), [("best", ".opus"), ("m4a", ".m4a"), ("opus", ".opus")])
def test_original_audio_preview_names_what_the_download_produces(offline_ydl: type[OfflineYDL], audio_format: str, extension: str) -> None:
    offline_ydl.answer = PLAYABLE
    report = inspector.inspect_link("https://youtu.be/abcdefghijk", link_options(media_type="audio", audio_format=audio_format))
    assert report["output_name"] == f"Song{extension}"


def test_sidecar_only_preview_promises_no_video(offline_ydl: type[OfflineYDL]) -> None:
    offline_ydl.answer = PLAYABLE
    report = inspector.inspect_link("https://youtu.be/abcdefghijk", link_options(media_type="none"))
    assert report["error"] == ""
    assert report["selected_format"] == ""
    assert report["selected_size"] == 0
    assert report["output_name"] == ""


def test_clip_preview_names_and_sizes_the_first_clip(offline_ydl: type[OfflineYDL]) -> None:
    offline_ydl.answer = PLAYABLE
    report = inspector.inspect_link("https://youtu.be/abcdefghijk", link_options(time_ranges="0:10-0:20, 0:50-"))
    assert report["output_name"] == "Song [10 秒起].mp4"
    # A tenth of the video, so about a tenth of the 2000 bytes the two streams take.
    assert report["selected_size"] == 200


def write_cookies(path: Path, names: list[str]) -> Path:
    lines = ["# Netscape HTTP Cookie File"]
    lines += [f".youtube.com\tTRUE\t/\tTRUE\t4102444800\t{name}\tvalue" for name in names]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_cookies_without_a_youtube_login_are_named(offline_ydl: type[OfflineYDL], tmp_path: Path) -> None:
    login = inspector.LoginSource(cookie_file=write_cookies(tmp_path / "cookies.txt", ["PREF"]))
    assert inspector.find_login_problem(login) == NO_LOGIN_COOKIES_MESSAGE


def test_a_login_youtube_no_longer_accepts_is_named(offline_ydl: type[OfflineYDL], tmp_path: Path) -> None:
    login = inspector.LoginSource(cookie_file=write_cookies(tmp_path / "cookies.txt", ["LOGIN_INFO", "SAPISID"]))
    assert inspector.find_login_problem(login) == ""
    offline_ydl.page = 'ytcfg.set({"LOGGED_IN":false});'
    assert inspector.check_youtube_login(login) == ("error", EXPIRED_LOGIN_MESSAGE)
    offline_ydl.page = 'ytcfg.set({"LOGGED_IN":true});'
    assert inspector.check_youtube_login(login)[0] == "success"


def test_comment_rows(offline_ydl: type[OfflineYDL]) -> None:
    offline_ydl.answer = lambda ydl: {
        "id": "abcdefghijk",
        "comments": [{"id": "c1", "author": "A", "text": "=1+1", "like_count": None, "_time_text": "1 天前"}],
    }
    rows = inspector.fetch_comments("https://youtu.be/abcdefghijk", inspector.LoginSource())
    assert rows == [{"作者": "A", "留言": "=1+1", "按讚數": 0, "時間": "1 天前", "網址": "https://www.youtube.com/watch?v=abcdefghijk&lc=c1"}]


def test_the_comments_page_and_the_csv_beside_a_download_share_their_columns(offline_ydl: type[OfflineYDL]) -> None:
    import videocap.sidecars as sidecars

    information = {
        "id": "abcdefghijk",
        "comments": [
            {"id": "c1", "author": "A", "text": "=1+1", "like_count": None, "_time_text": "1 天前"},
            {"id": "c2", "author": "@B", "text": "好", "like_count": 3, "time_text": "2 天前"},
        ],
    }
    offline_ydl.answer = lambda ydl: information
    rows = inspector.fetch_comments("https://youtu.be/abcdefghijk", inspector.LoginSource())
    assert inspector.rows_to_csv(rows) == inspector.rows_to_csv(sidecars.comment_rows(information))
    # One mapping for both, so a column added to the CSV beside a download reaches the 留言 page too.
    assert inspector.comment_rows is sidecars.comment_rows


def test_comments_keep_the_chosen_player_client_and_language(offline_ydl: type[OfflineYDL]) -> None:
    from videocap.options import network_options

    seen: list[Any] = []

    def answer(ydl: OfflineYDL) -> Any:
        seen.append(ydl.params["extractor_args"])
        return {"id": "abcdefghijk", "comments": []}

    offline_ydl.answer = answer
    network = network_options(DownloadSettings(player_client="tv", prefer_traditional_metadata=True), AccessLimits())
    inspector.fetch_comments("https://youtu.be/abcdefghijk", inspector.LoginSource(), limit=7, network=network)
    assert seen == [
        {"youtube": {"player_client": ["tv"], "lang": ["zh-TW"], "max_comments": ["7", "all", "all", "0"], "comment_sort": ["top"]}}
    ]


def test_inspection_uses_the_chosen_player_client(offline_ydl: type[OfflineYDL]) -> None:
    seen: list[Any] = []

    def answer(ydl: OfflineYDL) -> Any:
        seen.append(ydl.get_info_extractor("Youtube")._configuration_arg("player_client"))
        return ydl.process_ie_result({"extractor": "youtube", "extractor_key": "Youtube", **PLAYABLE}, download=False)

    offline_ydl.answer = answer
    report = inspector.inspect_link("https://youtu.be/abcdefghijk", link_options(player_client="web_embedded"))
    assert report["error"] == ""
    assert seen == [["web_embedded"]]


@pytest.mark.parametrize("other_sites", [False, True])
def test_inspection_reaches_other_sites_only_when_its_options_say_so(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, other_sites: bool) -> None:
    from videocap.options import DownloadOptions

    seen: dict[str, Any] = {}

    class FakeYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            seen.update(opts)

        def __enter__(self) -> FakeYDL:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def add_post_processor(self, *args: object, **kwargs: object) -> None:
            pass

        def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
            raise RuntimeError("nothing is fetched in this test")

    monkeypatch.setattr(inspector.yt_dlp, "YoutubeDL", FakeYDL)
    options = DownloadOptions(output_dir=tmp_path, output_template="%(title)s.%(ext)s", other_sites=other_sites)
    report = inspector.inspect_link("https://vimeo.com/76979871", options)
    assert report["error"]
    assert seen["allowed_extractors"] == (["default"] if other_sites else YOUTUBE_EXTRACTORS)
