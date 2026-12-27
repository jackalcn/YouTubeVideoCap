from __future__ import annotations

import shutil
import os
import functools
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterator

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

has_ffmpeg = shutil.which("ffmpeg") is not None
needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg, reason="ffmpeg is not installed")


@pytest.fixture(autouse=True)
def isolated_engine(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The engine purges old download and cookie folders in the temp folder, so no test may use the real one. The
    engine is also shared by the whole process, so each test starts with a new one."""
    import videocap.services as services_module

    temp_dir = tmp_path_factory.mktemp("temp")
    monkeypatch.setattr(tempfile, "tempdir", str(temp_dir))
    monkeypatch.setattr(services_module, "CLOUD_OUTPUT_ROOT", temp_dir / "youtube-downloader-files")
    yield
    services_module.reset_shared_services()


@pytest.fixture(autouse=True)
def no_impersonation(monkeypatch: pytest.MonkeyPatch) -> None:
    """curl-cffi may or may not be installed where the tests run, and that must not change what a test sees: none has
    模擬瀏覽器 unless it asks for it, with the browser fixture of fake_browser.py."""
    import videocap.impersonation as impersonation

    monkeypatch.setattr(impersonation, "_kept", ())
    monkeypatch.setattr(impersonation, "_problem", "")
    monkeypatch.setattr(impersonation, "_unsupported", "")
    monkeypatch.setattr(impersonation, "installed_version", lambda: "")


@pytest.fixture(autouse=True)
def no_passed_checks(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A site whose check was passed in a browser stays passed until the app ends, and the window of the last check is
    remembered: no test may leave either for the next."""
    import videocap.verification as verification

    verification.verified_sites.clear()
    monkeypatch.setattr(verification, "_current", None)
    yield
    verification.verified_sites.clear()


@pytest.fixture(autouse=True)
def nothing_found_by_a_browser(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """What a browser found in a page is remembered for later, and so is the last search in one: no test may leave either
    for the next."""
    import videocap.browser_search as browser_search
    import videocap.page_streams as page_streams

    page_streams.found_by_browser.clear()
    monkeypatch.setattr(browser_search, "_current", None)
    yield
    page_streams.found_by_browser.clear()


@pytest.fixture(autouse=True)
def no_name_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    """A page's search looks up the names of the hosts the page leads to, to see whether one is of this machine's own
    network (videocap.page_streams.StreamSearch.inside). No test asks a real resolver: every name resolves to nothing
    unless a test says what it resolves to."""
    import videocap.page_streams as page_streams

    monkeypatch.setattr(page_streams, "resolved_addresses", lambda host: ())


@pytest.fixture(autouse=True)
def no_real_recycle_bin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests delete only their own temp files, which the library already removes for good; this keeps the real
    recycle bin out of it even when pytest's temp folder is moved somewhere else."""
    import videocap.library as library

    monkeypatch.setattr(library, "send_to_trash", None, raising=False)


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A real 6-second video with sound, generated once for the whole test run."""
    if not has_ffmpeg:
        pytest.skip("ffmpeg is not installed")
    path = tmp_path_factory.mktemp("media") / "sample video's [test].mp4"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=6:size=320x240:rate=15",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
    )
    return path


@pytest.fixture(scope="session")
def sample_subtitle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("subs") / "sample's sub, [zh].srt"
    path.write_text(
        "1\n00:00:00,500 --> 00:00:02,000\n第一行字幕\n\n2\n00:00:02,500 --> 00:00:05,000\nsecond line\n",
        encoding="utf-8",
    )
    return path


@functools.lru_cache(maxsize=1)
def shortcuts_can_be_saved() -> bool:
    """Whether this Windows session can save the app's own Startup shortcut. It does exactly what the autostart tests
    do, against temporary folders: GitHub's Windows runners answer "Value does not fall within the expected range" to
    that Save, so the tests are skipped there rather than failing on the runner's shell."""
    if sys.platform != "win32":
        return False
    import videocap.environment as environment

    saved = os.environ.get("APPDATA")
    with tempfile.TemporaryDirectory(prefix="vc-lnk-") as folder:
        base = Path(folder)
        app_dir = base / "app"
        (app_dir / ".venv" / "Scripts").mkdir(parents=True)
        (app_dir / ".venv" / "Scripts" / "pythonw.exe").write_bytes(b"")
        os.environ["APPDATA"] = str(base / "AppData")
        try:
            return environment.enable_autostart(app_dir) == "" and environment.autostart_shortcut().exists()
        except Exception:
            return False
        finally:
            if saved is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = saved


needs_shortcuts = pytest.mark.skipif(not shortcuts_can_be_saved(), reason="this Windows session cannot save shortcuts")
