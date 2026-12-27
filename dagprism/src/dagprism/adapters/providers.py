"""Explicit, bounded Python source lookup without import machinery."""

import errno
import os
import stat
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Protocol


class SourceError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class SourceProvider(Protocol):
    def read_source(self, path: str, max_bytes: int) -> str | None:
        """Return UTF-8 source, None if absent, or raise SourceError."""
        ...


def _validate(path: str, max_bytes: int) -> None:
    name = PurePosixPath(path)
    if (
        name.is_absolute()
        or name.suffix != ".py"
        or str(name) != path
        or ".." in name.parts
        or any(c in path for c in ("\\", ":", "\0"))
    ):
        raise SourceError("UNSAFE_SOURCE_PATH")
    if max_bytes < 0:
        raise SourceError("ANALYSIS_LIMIT_EXCEEDED")


class InMemorySourceProvider:
    def __init__(self, sources: Mapping[str, str]) -> None:
        self._sources = sources

    def read_source(self, path: str, max_bytes: int) -> str | None:
        _validate(path, max_bytes)
        source = self._sources.get(path)
        if source is None:
            return None
        try:
            if len(source) > max_bytes or len(source.encode()) > max_bytes:
                raise SourceError("ANALYSIS_LIMIT_EXCEEDED")
        except UnicodeError as exc:
            raise SourceError("SOURCE_READ_ERROR") from exc
        return source


class FilesystemSourceProvider:
    """Read regular files below a trusted root using POSIX directory descriptors."""

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).absolute()

    def read_source(self, path: str, max_bytes: int) -> str | None:
        _validate(path, max_bytes)
        if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
            raise SourceError("SOURCE_READ_ERROR")
        try:
            return self._read(path, max_bytes)
        except FileNotFoundError:
            return None
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                raise SourceError("UNSAFE_SOURCE_PATH") from exc
            raise SourceError("SOURCE_READ_ERROR") from exc
        except ValueError as exc:
            raise SourceError("SOURCE_READ_ERROR") from exc

    def _read(self, path: str, max_bytes: int) -> str:
        *parents, filename = path.split("/")
        flags = os.O_RDONLY | os.O_NOFOLLOW
        directory = os.open(self._root, flags | os.O_DIRECTORY)
        try:
            for part in parents:
                child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
                os.close(directory)
                directory = child
            info = os.stat(filename, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise SourceError("UNSAFE_SOURCE_PATH")
            fd = os.open(filename, flags | os.O_NONBLOCK, dir_fd=directory)
        finally:
            os.close(directory)
        try:
            # Recheck the opened descriptor in case the entry was replaced.
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise SourceError("UNSAFE_SOURCE_PATH")
            if info.st_size > max_bytes:
                raise SourceError("ANALYSIS_LIMIT_EXCEEDED")
            data = bytearray()
            while chunk := os.read(fd, min(65536, max_bytes + 1 - len(data))):
                data.extend(chunk)
                if len(data) > max_bytes:
                    raise SourceError("ANALYSIS_LIMIT_EXCEEDED")
            return data.decode()
        finally:
            os.close(fd)
