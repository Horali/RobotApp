"""check_g2g reads user 0's own tunnel only (2026-12-02: the old global grep for "vpn" always matched
the "VpnNetworkProvider:0" entry, so G2G's check could never pass)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from robotapp import leakcheck  # noqa: E402

PROVIDERS = "13: VpnNetworkProvider:12\n4: VpnNetworkProvider:0\n"
SPACE_TUNNEL = "NetworkAgentInfo{... TRANSPORT_VPN ... OwnerUid: 1210123 ...}\n"
OWNER_TUNNEL = "NetworkAgentInfo{... TRANSPORT_VPN ... OwnerUid: 10123 ...}\n"


class Phone:
    def __init__(self, connectivity, always_on=""):
        self.connectivity = connectivity
        self.always_on = always_on

    def shell(self, command, timeout=60):
        return self.connectivity

    def settings_get(self, namespace, key, user):
        return self.always_on if key == "always_on_vpn_app" else "0"

    def timezone(self):
        return "Asia/Jakarta"

    def prop(self, name):
        return "ABSENT"


def _check(monkeypatch, phone):
    monkeypatch.setattr(leakcheck, "read_trace", lambda *a: ("1.2.3.4", "ID", ""))
    return leakcheck.check_g2g(phone, screen=None)


def test_provider_lines_and_a_space_tunnel_do_not_fail_g2g(monkeypatch):
    result = _check(monkeypatch, Phone(PROVIDERS + SPACE_TUNNEL, always_on="null"))
    assert result.ok, result.problems


def test_a_tunnel_in_the_owner_user_fails(monkeypatch):
    result = _check(monkeypatch, Phone(PROVIDERS + OWNER_TUNNEL))
    assert not result.ok and "a VPN is up in the owner user" in result.problems


def test_an_always_on_vpn_app_in_the_owner_user_fails(monkeypatch):
    result = _check(monkeypatch, Phone(PROVIDERS, always_on="io.nekohasekai.sfa"))
    assert not result.ok


def test_ocr_look_alike_digits_in_the_country_code():
    import time
    text = f"ip=158.140.171.113 ts={int(time.time())}.OOO colo=CGK loc=1D tls=TLSv1.3"
    assert leakcheck._parse_trace(text) == ("158.140.171.113", "ID")
    assert leakcheck._parse_trace(f"ip=1.2.3.4 ts={int(time.time())} loc=U5") == ("1.2.3.4", "US")
