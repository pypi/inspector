import pretend
import pytest
import requests

import inspector.main
import inspector.utilities


@pytest.mark.parametrize(
    "text,encoding",
    [
        # UTF-8 (most common)
        ("Hello, World!", "utf-8"),
        # Windows CP1252 with trademark symbol
        ("Windows™ text", "cp1252"),
        # Shift_JIS - Japanese
        ("こんにちは世界", "shift_jis"),
        # EUC-KR - Korean
        ("안녕하세요", "euc-kr"),
        # Big5 - Traditional Chinese
        ("繁體中文", "big5"),
        # CP1251 - Russian/Cyrillic
        ("Привет мир", "cp1251"),
    ],
)
def test_decode_with_fallback_various_encodings(text, encoding):
    """Test decoding bytes with various text encodings that work correctly.

    These 6 encodings decode correctly with the current ordering and heuristics.
    """
    content = text.encode(encoding)
    result = inspector.main.decode_with_fallback(content)
    assert result == text


@pytest.mark.parametrize(
    "text,encoding,decoded_by",
    [
        ("你好世界", "gbk", "big5 or euc-kr"),
        ("中文测试", "gb2312", "shift_jis (rejected) then euc-kr"),
        ("Héllo Wörld", "iso-8859-1", "big5 (rejected) then cp1251"),
        ("Cześć świat", "iso-8859-2", "big5 (rejected) then cp1251"),
    ],
)
def test_decode_with_fallback_misdetected_encodings(text, encoding, decoded_by):
    """Test encodings that still get misdetected despite improved heuristics.

    These encodings are misdetected by earlier encodings in the `common_encodings` list.
    Improved heuristics help but can't solve all cases without breaking others.

    Tried cross-Asian heuristics that reject some misdetections (e.g., shift_jis
    with excessive half-width katakana, Asian encodings with ASCII+CJK mix),
    but ordering remains a fundamental trade-off:
    no order works perfectly for all encodings.
    """
    content = text.encode(encoding)
    result = inspector.main.decode_with_fallback(content)
    # Should decode to something (not None), but won't match original
    assert result is not None
    assert isinstance(result, str)
    assert len(result) > 0
    # Verify it's actually different (misdetected)
    assert result != text


@pytest.mark.parametrize(
    "description,binary_data",
    [
        (
            "Random binary with null bytes",
            bytes([0xFF, 0xFE, 0x00, 0x00, 0x01, 0x02, 0x03]),
        ),
        ("Null bytes only", bytes([0x00] * 10)),
        ("Low control characters", bytes([0x01, 0x02, 0x03, 0x04, 0x05])),
        ("JPEG header", bytes([0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10])),
    ],
)
def test_decode_with_fallback_binary(description, binary_data):
    """Test that binary data with many control characters returns None.

    Binary data should be rejected by our heuristics even though some
    encodings (like UTF-8 for ASCII control chars, or cp1251 for high bytes)
    can technically decode them.
    """
    result = inspector.main.decode_with_fallback(binary_data)
    assert result is None


def test_versions(monkeypatch):
    stub_json = {"releases": {"0.5.1e": None}}
    stub_response = pretend.stub(
        status_code=200,
        json=lambda: stub_json,
    )
    get = pretend.call_recorder(lambda a: stub_response)
    monkeypatch.setattr(
        inspector.main, "requests_session", lambda: pretend.stub(get=get)
    )

    render_template = pretend.call_recorder(lambda *a, **kw: None)
    monkeypatch.setattr(inspector.main, "render_template", render_template)

    inspector.main.versions("foo")

    assert get.calls == [pretend.call("https://pypi.org/pypi/foo/json")]
    assert render_template.calls == [
        pretend.call(
            "releases.html",
            releases={"0.5.1e": None},
            h2="foo",
            h2_link="/project/foo",
            h2_paren="View this project on PyPI",
            h2_paren_link="https://pypi.org/project/foo",
        )
    ]


DIST = "/project/foo/1.0/packages/ab/cd/ef/foo-1.0-py3-none-any.whl/"

PYPI_FAILURES = [
    pytest.param(pretend.raiser(requests.ConnectionError("reset")), id="connection"),
    pytest.param(
        pretend.raiser(requests.exceptions.ChunkedEncodingError("reset")),
        id="chunked",
    ),
    pytest.param(lambda url: pretend.stub(status_code=503), id="503-response"),
]


def _stub_pypi(monkeypatch, get):
    monkeypatch.setattr(
        inspector.main, "requests_session", lambda: pretend.stub(get=get)
    )


@pytest.mark.parametrize("get", PYPI_FAILURES)
@pytest.mark.parametrize("path", [DIST, DIST + "six.py"])
def test_pypi_unavailable_labels(monkeypatch, path, get):
    _stub_pypi(monkeypatch, get)
    dist = pretend.stub(namelist=lambda: ["six.py"], contents=lambda f: b"x = 1\n")
    monkeypatch.setattr(inspector.main, "_get_dist", lambda *a: dist)
    monkeypatch.setattr(inspector.main, "basic_details", lambda *a: [])
    render_template = pretend.call_recorder(lambda *a, **kw: "")
    monkeypatch.setattr(inspector.main, "render_template", render_template)

    resp = inspector.main.app.test_client().get(path)

    assert resp.status_code == 200
    (call,) = render_template.calls
    assert call.kwargs["h2_paren"] == "⚠️ PyPI unavailable"
    assert call.kwargs["h3_paren"] == "⚠️ PyPI unavailable"


@pytest.mark.parametrize("get", PYPI_FAILURES)
@pytest.mark.parametrize("path", ["/project/foo/", "/project/foo/1.0/"])
def test_pypi_unavailable_page(monkeypatch, path, get):
    _stub_pypi(monkeypatch, get)

    resp = inspector.main.app.test_client().get(path)

    assert resp.status_code == 503
    assert "PYPI UNAVAILABLE" in resp.text


def test_pypi_failure_logged_escaped(monkeypatch, caplog):
    _stub_pypi(monkeypatch, pretend.raiser(requests.ConnectionError("reset")))

    inspector.main.app.test_client().get("/project/foo/1%0d%0aFAKE/")

    (record,) = caplog.records
    assert record.levelname == "WARNING"
    assert "\r" not in record.getMessage()
    assert "1\\r\\nFAKE" in record.getMessage()


@pytest.mark.parametrize(
    "url,total,respect_retry_after",
    [
        ("https://pypi.org/pypi/foo/json", 1, False),
        ("https://files.pythonhosted.org/packages/ab/cd/ef/foo.whl", 0, True),
        ("https://pypi.org.example.com/pypi/foo/json", 0, True),
    ],
)
def test_requests_session_retries_only_pypi(url, total, respect_retry_after):
    retries = inspector.utilities.requests_session().get_adapter(url).max_retries
    assert retries.total == total
    assert retries.respect_retry_after_header is respect_retry_after


@pytest.mark.parametrize(
    "path,rate",
    [
        ("/", 0.1),
        ("/project/foo/", 0.1),
        ("/project/foo/1.0/", 0.1),
        (DIST, 0.1),
        (DIST + "six.py", 0.02),
        (DIST + "pkg/", 0.02),
        (DIST + "pkg/mod.py", 0.02),
        ("/_health/", 0),
        ("/robots.txt", 0),
        ("/static/style.css", 0),
        # Redirects to the trailing-slash URL
        ("/project/foo", 0),
        # Not found
        ("/wp-login.php", 0),
        ("", 0),
        ("/project/" + "a/" * 2000, 0),
    ],
)
def test_traces_sampler(path, rate):
    assert inspector.main.traces_sampler({"wsgi_environ": {"PATH_INFO": path}}) == rate


@pytest.mark.parametrize(
    "sampling_context",
    [{}, {"wsgi_environ": None}, {"wsgi_environ": {}}],
)
def test_traces_sampler_without_path(sampling_context):
    assert inspector.main.traces_sampler(sampling_context) == 0


def test_traces_sampler_ignores_incoming_traces():
    environ = {
        "PATH_INFO": DIST + "six.py",
        "HTTP_SENTRY_TRACE": "0123456789abcdef0123456789abcdef-0123456789abcdef-1",
        "HTTP_BAGGAGE": "sentry-sample_rand=0.0",
    }
    assert inspector.main.traces_sampler({"wsgi_environ": environ}) == 0


def test_traces_sample_rates_are_valid():
    endpoints = set(inspector.main.app.view_functions)
    for endpoint, rate in inspector.main.TRACES_SAMPLE_RATES.items():
        assert endpoint in endpoints
        assert 0 < rate <= 1
