import hashlib
from pathlib import Path

import pytest

from scripts.verify_wheel import check_version, record_digest


def test_tag_must_match_package():
    check_version("1.2.3", "refs/heads/main")
    check_version("1.2.3", "refs/tags/v1.2.3")
    with pytest.raises(ValueError, match="tag"):
        check_version("1.2.3", "refs/tags/v1.2.4")


def test_checksum_sidecar(tmp_path: Path):
    wheel = tmp_path / "test.whl"
    wheel.write_bytes(b"wheel")
    record_digest(wheel)
    digest = hashlib.sha256(b"wheel").hexdigest()
    assert (tmp_path / "test.whl.sha256").read_text() == f"{digest}  test.whl\n"
