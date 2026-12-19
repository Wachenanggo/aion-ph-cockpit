"""Philippine region configuration and +63 phone normalization."""
from __future__ import annotations

import pytest

from app._vendor.gac_connect.const import REGIONS
from app._vendor.gac_connect.errors import LoginError
from app._vendor.gac_connect.phone import local_mobile
from app.errors import AppError
from app.services.gac_service import GacService
from tests.conftest import make_settings


def test_ph_region_hosts_and_calling_code():
    ph = REGIONS["PH"]
    assert ph["main"] == "sg-app-api.gac-international.com"
    assert ph["iov"] == "sea-public-iov-sdk-access.gac-international.com"
    assert ph["tel"] == "+63"
    assert ph["tz"] == "Asia/Manila"
    assert ph["listed"] is True          # offered in GAC's own country picker
    assert ph["supported"] is False      # upstream has not confirmed PH with a real car
    assert ph["profile"] == "intl"


def test_ph_shares_singapore_backend_with_thailand():
    # Thailand's original AION Cockpit used the same backend pair; PH differs only by
    # calling code, region header and time zone.
    th = REGIONS["TH"]
    assert (th["main"], th["iov"]) == (REGIONS["PH"]["main"], REGIONS["PH"]["iov"])
    assert th["tel"] == "+66"


@pytest.mark.parametrize("raw", [
    "09171234567", "9171234567", "+639171234567", "00639171234567",
    "0917 123 4567", "+63 917 123 4567", "(0917) 123-4567", "+63-917-123-4567",
])
def test_ph_local_mobile_variants(raw):
    assert local_mobile(raw, "+63") == "9171234567"


@pytest.mark.parametrize("raw", ["+669171234567", "+19171234567"])
def test_foreign_prefix_rejected(raw):
    with pytest.raises(LoginError, match="country code does not match"):
        local_mobile(raw, "+63")


@pytest.mark.parametrize("raw", ["", "abc", "0917-ABC-4567", "++639171234567", "0"])
def test_invalid_numbers_rejected(raw):
    with pytest.raises(LoginError):
        local_mobile(raw, "+63")


@pytest.fixture
def svc():
    return GacService(make_settings(), lambda: None)


@pytest.mark.parametrize("raw", ["09171234567", "+63 917 123 4567", "9998887777"])
def test_app_accepts_ph_mobiles(svc, raw):
    local, e164 = svc.normalize_phone("PH", raw)
    assert len(local) == 10 and local.startswith("9")
    assert e164 == "+63" + local


@pytest.mark.parametrize("raw", [
    "0281234567",      # Metro Manila landline
    "091712345",       # too short
    "091712345678",    # too long
    "+66812345678",    # Thai number
    "x" * 40,          # oversize
])
def test_app_rejects_non_ph_mobiles(svc, raw):
    with pytest.raises(AppError) as exc:
        svc.normalize_phone("PH", raw)
    assert exc.value.code == "invalid_phone"


def test_region_not_allowed(svc):
    with pytest.raises(AppError) as exc:
        svc.normalize_phone("TH", "0812345678")
    assert exc.value.code == "invalid_region"
