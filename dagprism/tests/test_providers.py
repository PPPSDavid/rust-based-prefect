import os
from pathlib import Path

import pytest
from dagprism.adapters.providers import (
    FilesystemSourceProvider,
    InMemorySourceProvider,
    SourceError,
)


def test_sources_are_read_as_utf8_with_a_byte_budget(tmp_path: Path) -> None:
    sources = {"pkg/task.py": "# π\r\n", "empty.py": ""}
    (tmp_path / "pkg").mkdir()
    for path, source in sources.items():
        (tmp_path / path).write_bytes(source.encode())
    for provider in (
        InMemorySourceProvider(sources),
        FilesystemSourceProvider(str(tmp_path)),
    ):
        assert provider.read_source("pkg/task.py", 6) == "# π\r\n"
        assert provider.read_source("empty.py", 0) == ""
        assert provider.read_source("unknown/task.py", 20) is None
        with pytest.raises(SourceError) as exc:
            provider.read_source("pkg/task.py", 5)
        assert exc.value.code == "ANALYSIS_LIMIT_EXCEEDED"


@pytest.mark.parametrize(
    "path",
    [
        "",
        ".py",
        "a.py/",
        "a.txt",
        "/a.py",
        "C:/a.py",
        "a\\b.py",
        "a\0.py",
        "../a.py",
        "./a.py",
        "a/../b.py",
        "a//b.py",
        "a/./b.py",
    ],
)
def test_rejects_unsafe_paths(path: str, tmp_path: Path) -> None:
    for provider in (
        InMemorySourceProvider({path: ""}),
        FilesystemSourceProvider(tmp_path),
    ):
        with pytest.raises(SourceError) as exc:
            provider.read_source(path, 100)
        assert exc.value.code == "UNSAFE_SOURCE_PATH"


def test_filesystem_rejects_links_and_special_files(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "outside.py").write_text("secret")
    (root / "link.py").symlink_to(tmp_path / "outside.py")
    (root / "package").symlink_to(tmp_path, target_is_directory=True)
    (root / "dir.py").mkdir()
    os.mkfifo(root / "fifo.py")
    provider = FilesystemSourceProvider(root)
    for path in ("link.py", "package/outside.py", "dir.py", "fifo.py"):
        with pytest.raises(SourceError) as exc:
            provider.read_source(path, 100)
        assert exc.value.code == "UNSAFE_SOURCE_PATH"


def test_bad_encoding_has_a_stable_error(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_bytes(b"\xff")
    for provider in (
        InMemorySourceProvider({"bad.py": "\ud800"}),
        FilesystemSourceProvider(tmp_path),
    ):
        with pytest.raises(SourceError) as exc:
            provider.read_source("bad.py", 10)
        assert exc.value.code == "SOURCE_READ_ERROR"
