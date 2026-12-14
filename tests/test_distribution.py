import io
import zipfile

import pytest

from inspector.distribution import ZipDistribution
from inspector.errors import BadFileError


@pytest.mark.parametrize(
    ("name", "in_data", "payload"),
    [
        pytest.param("stored.py", False, b"XXXX", id="bad-local-header"),
        pytest.param("stored.py", True, b"!", id="bad-crc"),
        pytest.param("deflated.py", True, b"\xff", id="bad-deflate-data"),
        pytest.param("stored.py", True, None, id="truncated-data"),
    ],
)
def test_zip_damaged_member_raises_bad_file_error(name, in_data, payload):
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("good.py", "x = 1\n")
        z.writestr("stored.py", "y = 2\n" * 50)
        z.writestr("deflated.py", "z = 3\n" * 50, zipfile.ZIP_DEFLATED)
    dist = ZipDistribution(f)

    f.seek(dist.zipfile.getinfo(name).header_offset + (30 + len(name)) * in_data)
    if payload is None:
        f.truncate(f.tell() + 1)
    else:
        f.write(payload)

    with pytest.raises(BadFileError):
        dist.contents(name)
    assert dist.contents("good.py") == b"x = 1\n"
