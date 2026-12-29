"""SSRF guard: the four ways out of the box.

Every case here is a URL an attacker would type. The tests are table-driven on
purpose — the guard is a set of classifications, and a new classification is a new
row, not a new test file.
"""

from __future__ import annotations

import pytest

from tracelab_server.core import ssrf


@pytest.mark.parametrize(
    ("address", "reason"),
    [
        # v4: the boring ones
        ("127.0.0.1", "loopback_address"),
        ("127.255.255.254", "loopback_address"),
        ("10.1.2.3", "private_address"),
        ("172.16.0.1", "private_address"),
        ("192.168.1.1", "private_address"),
        ("169.254.169.254", "link_local_address"),  # cloud metadata
        ("0.0.0.0", "unspecified_address"),
        ("224.0.0.1", "multicast_address"),
        ("255.255.255.255", "reserved_address"),
        ("100.100.100.200", "reserved_address"),  # Aliyun metadata
        ("192.0.0.8", "reserved_address"),
        ("198.18.0.1", "reserved_address"),
        # v4 written the way a checker does not expect
        ("2130706433", "loopback_address"),  # 127.0.0.1 as one integer
        ("0x7f000001", "loopback_address"),  # ... in hex
        ("017700000001", "loopback_address"),  # ... in octal
        ("127.1", "loopback_address"),  # ... short form
        ("0x0a000001", "private_address"),  # 10.0.0.1 in hex
        # v6, including forms that smuggle a v4 address
        ("::1", "loopback_address"),
        ("fe80::1", "link_local_address"),
        ("fc00::1", "private_address"),
        ("fd00:ec2::254", "private_address"),  # AWS metadata over v6
        ("::ffff:127.0.0.1", "loopback_address"),  # v4-mapped loopback
        ("::ffff:169.254.169.254", "link_local_address"),
        ("64:ff9b::7f00:1", "loopback_address"),  # NAT64 of 127.0.0.1
        ("2002:7f00:0001::", "loopback_address"),  # 6to4 of 127.0.0.1
        ("2001:db8::1", "reserved_address"),
        ("::", "unspecified_address"),
        # public addresses are not refused
        ("93.184.216.34", None),
        ("8.8.8.8", None),
        ("2606:4700:4700::1111", None),
        # not an address at all
        ("example.com", "not_an_address"),
        ("", "not_an_address"),
    ],
)
def test_classify_ip(address: str, reason: str | None) -> None:
    assert ssrf.classify_ip(address) == reason


def test_metadata_hostnames_are_refused_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hostile DNS answer must not be able to reach metadata by name.

    The resolver here returns a *public* address, so only the name denylist stands
    between the caller and the metadata service. It has to be enough on its own.
    """

    def resolver(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    with pytest.raises(ssrf.SsrfError) as caught:
        ssrf.resolve_and_check(
            "http://metadata.google.internal/computeMetadata/v1/", resolver=resolver
        )
    assert caught.value.reason == "metadata_endpoint"


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "ftp://example.com/x",
        "jar://http://example.com!/",
        "data:text/plain,hello",
    ],
)
def test_only_http_and_https_are_dialled(url: str) -> None:
    with pytest.raises(ssrf.SsrfError) as caught:
        ssrf.resolve_and_check(url)
    assert caught.value.reason == "scheme_not_allowed"


def test_userinfo_in_the_url_is_refused() -> None:
    with pytest.raises(ssrf.SsrfError) as caught:
        ssrf.resolve_and_check("http://user:pass@93.184.216.34/")
    assert caught.value.reason == "credentials_in_url"


def test_one_bad_address_in_a_record_set_refuses_the_whole_host() -> None:
    """DNS with both a public and a private answer is an attack, not a typo."""

    def resolver(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34", "127.0.0.1"]

    with pytest.raises(ssrf.SsrfError) as caught:
        ssrf.resolve_and_check("http://mixed.example/", resolver=resolver)
    assert caught.value.reason == "loopback_address"


def test_unresolvable_host_is_refused_rather_than_attempted() -> None:
    def resolver(_host: str, _port: int) -> list[str]:
        return []

    with pytest.raises(ssrf.SsrfError) as caught:
        ssrf.resolve_and_check("http://nope.invalid/", resolver=resolver)
    assert caught.value.reason == "unresolvable_host"


def test_resolved_target_pins_the_address_and_keeps_the_name() -> None:
    def resolver(host: str, _port: int) -> list[str]:
        assert host == "api.example.test"
        return ["93.184.216.34"]

    resolved = ssrf.resolve_and_check("https://api.example.test/v1/run?x=1", resolver=resolver)
    assert resolved.ip == "93.184.216.34"
    assert resolved.connect_url == "https://93.184.216.34/v1/run?x=1"
    # The name the operator typed, so TLS verification and virtual hosting both
    # still work against the real hostname.
    assert resolved.host_header == "api.example.test"


def test_non_default_port_is_kept_in_both_url_and_host_header() -> None:
    def resolver(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    resolved = ssrf.resolve_and_check("http://api.example.test:8080/x", resolver=resolver)
    assert resolved.connect_url == "http://93.184.216.34:8080/x"
    assert resolved.host_header == "api.example.test:8080"


def test_allowlist_admits_a_development_host() -> None:
    resolved = ssrf.resolve_and_check("http://127.0.0.1:8811/run", allowlist=["127.0.0.1:8811"])
    assert resolved.ip == "127.0.0.1"
    assert resolved.connect_url == "http://127.0.0.1:8811/run"


def test_allowlist_is_host_and_port_specific() -> None:
    """Permitting the demo agent's port must not permit every port on loopback."""
    with pytest.raises(ssrf.SsrfError) as caught:
        ssrf.resolve_and_check("http://127.0.0.1:9999/run", allowlist=["127.0.0.1:8811"])
    assert caught.value.reason == "loopback_address"


def test_allow_private_admits_loopback_but_never_metadata() -> None:
    assert ssrf.resolve_and_check("http://127.0.0.1/x", allow_private=True).ip == "127.0.0.1"
    assert ssrf.resolve_and_check("http://10.0.0.5/x", allow_private=True).ip == "10.0.0.5"
    with pytest.raises(ssrf.SsrfError) as caught:
        ssrf.resolve_and_check("http://169.254.169.254/latest/meta-data/", allow_private=True)
    assert caught.value.reason == "link_local_address"


def test_allowlist_does_not_relax_the_scheme_rule() -> None:
    with pytest.raises(ssrf.SsrfError) as caught:
        ssrf.resolve_and_check("file:///etc/passwd", allowlist=["localhost"])
    assert caught.value.reason == "scheme_not_allowed"


def test_redirect_target_is_validated_before_it_is_followed() -> None:
    resolved = ssrf.check_redirect(
        "/v1/other", base_url="https://api.example.test/x", resolver=lambda *_: ["93.184.216.34"]
    )
    assert resolved.host == "api.example.test"
    with pytest.raises(ssrf.SsrfError) as caught:
        ssrf.check_redirect(
            "http://169.254.169.254/latest/meta-data/", base_url="https://api.example.test/x"
        )
    assert caught.value.reason == "link_local_address"


def test_rebinding_cannot_happen_because_the_name_is_resolved_once() -> None:
    """The point of pinning: a second answer never gets a say.

    The resolver counts its calls and answers differently each time — public
    first, loopback second, which is exactly how a rebinding attack is served.
    Validation must consume one answer and hand the address on, so the caller has
    nothing left to look up.
    """
    answers = iter([["93.184.216.34"], ["127.0.0.1"]])
    calls = {"n": 0}

    def resolver(_host: str, _port: int) -> list[str]:
        calls["n"] += 1
        return next(answers, ["127.0.0.1"])

    resolved = ssrf.resolve_and_check("http://rebind.example/", resolver=resolver)
    assert calls["n"] == 1
    assert resolved.ip == "93.184.216.34"
    assert "rebind.example" in resolved.host_header


def test_allowlist_from_parses_the_environment_variable() -> None:
    assert ssrf.allowlist_from("127.0.0.1:8811, localhost ,,") == [
        "127.0.0.1:8811",
        "localhost",
    ]
