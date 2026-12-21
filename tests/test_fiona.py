"""Fiona client and search, against the example responses from the xAPI spec."""

import json
import re
from pathlib import Path

import httpx
import pytest

from cardprint.fiona import (
    FionaAuthError,
    FionaClient,
    FionaNotFound,
    PeopleIndex,
    PersonKind,
    PersonRef,
    normalize,
)

EXAMPLES = json.loads((Path(__file__).parent / "fixtures" / "fiona_examples.json").read_text())
BASE = "https://test-xapi.fiona-online.net/api"
PHOTO_BYTES = b"\x89PNG fake"

# spec path template -> regex over the request path
ROUTES = [
    (re.compile(r"^/api/" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(p.lstrip("/"))) + "$"), p)
    for p in EXAMPLES
]


def make_handler(calls, overrides=None):
    overrides = overrides or {}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.host.endswith("amazonaws.com"):
            assert "x-apikey" not in request.headers, "API key must not be sent to S3"
            return httpx.Response(200, content=PHOTO_BYTES)
        if request.headers.get("x-apikey") != "secret":
            return httpx.Response(401)
        path = request.url.raw_path.decode().split("?")[0]
        if path in overrides:
            return overrides[path]
        for rx, template in ROUTES:
            if rx.match(path):
                return httpx.Response(200, json=EXAMPLES[template])
        return httpx.Response(404)

    return handler


@pytest.fixture
def calls():
    return []


@pytest.fixture
def client(calls):
    with FionaClient(BASE, "secret", transport=httpx.MockTransport(make_handler(calls))) as c:
        yield c


def test_sources_and_index(client):
    sources = client.list_sources()
    kinds = {s.kind for s in sources}
    assert kinds == {PersonKind.ACCREDITATION, PersonKind.VOLUNTEER}

    index = PeopleIndex()
    index.refresh(client, sources)
    assert not index.errors
    assert len(index) > 0
    assert index.search("roland")[0].ref.name == "Roland van Almere"
    assert index.search("joe")[0].ref.kind is PersonKind.VOLUNTEER


def test_search_ranking_and_kinds():
    refs = [
        PersonRef(PersonKind.ACCREDITATION, "a1", "Roland van Almere"),
        PersonRef(PersonKind.ACCREDITATION, "a2", "Jan Klaassen"),
        PersonRef(PersonKind.VOLUNTEER, "v1", "Joe Cole"),
        PersonRef(PersonKind.VOLUNTEER, "v2", "Ørjan Nåvik-Ståle"),
    ]
    idx = PeopleIndex(refs)
    assert [h.ref.id for h in idx.search("joe cole")] == ["v1"]
    assert idx.search("jo col")[0].ref.id == "v1"  # word prefixes
    assert idx.search("almere")[0].ref.id == "a1"
    assert idx.search("orjan stale")[0].ref.id == "v2"  # accents/ø folded
    assert idx.search("klasen")[0].ref.id == "a2"  # typo tolerance
    assert idx.search("jan", kind=PersonKind.VOLUNTEER)[0].ref.id == "v2"
    assert idx.search("zzzz") == []
    assert idx.search("") == []


def test_search_by_id():
    uid = "6b21d6ac-8f7b-4d91-a48c-b726052f7e70"
    idx = PeopleIndex([PersonRef(PersonKind.VOLUNTEER, uid, "Joe Cole")])
    assert idx.search(uid.upper())[0].ref.name == "Joe Cole"


def test_normalize():
    assert normalize("  Ørjan Nåvik-Ståle ") == "orjan navik stale"
    assert normalize("Æsa Müller") == "aesa muller"


def test_volunteer_card_holder(client):
    h = client.get_card_holder((PersonKind.VOLUNTEER, "10ebd43e-9f05-4f82-a04b-db3fee781056"))
    assert h.kind is PersonKind.VOLUNTEER
    assert h.name == "Farola Sheep"
    assert h.role == "Box office"
    assert h.badge_type == "Crew"
    assert h.edition == "Vrijwilligers 2022"
    assert h.person_id == "6bca9b32-c1b9-4171-987b-8321c614cc1b"
    assert h.photo and h.photo.original_file_name == "Farola.png"


def test_accreditation_card_holder(client):
    h = client.get_card_holder(PersonRef(PersonKind.ACCREDITATION, "801029f7-8810-4033-ba48-b2fc8c91f392", "x"))
    assert h.kind is PersonKind.ACCREDITATION
    assert h.organisation == "testbedrijf"
    assert h.badge_type == "Industry badge"  # first approved badge
    assert h.ref_code == "UTFNuTv9w3KB0Uzhw6B4NLKeQXUsth0mblSQ0AdTRK4"  # badge code, not the voucher code
    assert h.voucher_code == "46BJCKPGJ3"
    assert len(h.badges) >= 1
    assert h.photo is not None


def test_photo_download_encodes_token(client, calls):
    h = client.get_card_holder((PersonKind.VOLUNTEER, "10ebd43e-9f05-4f82-a04b-db3fee781056"))
    assert client.get_photo(h) == PHOTO_BYTES
    attachment_call = next(c for c in calls if "/attachment/" in c.url.raw_path.decode())
    raw = attachment_call.url.raw_path.decode()
    assert raw.endswith("/attachment/" + h.photo.token.replace("/", "%2F").replace("+", "%2B").replace("=", "%3D"))


def test_attachment_url_text_plain(calls):
    url = "https://bucket.s3.eu-central-1.amazonaws.com/a.png?sig=1"
    overrides = {"/api/attachment/tok": httpx.Response(200, text=url, headers={"content-type": "text/plain"})}
    with FionaClient(BASE, "secret", transport=httpx.MockTransport(make_handler(calls, overrides))) as c:
        assert c.get_attachment_url("tok") == url


def test_errors(calls):
    with FionaClient(BASE, "wrong", transport=httpx.MockTransport(make_handler(calls))) as c:
        with pytest.raises(FionaAuthError):
            c.list_guestbooks()
    with FionaClient(BASE, "secret", transport=httpx.MockTransport(make_handler(calls))) as c:
        with pytest.raises(FionaNotFound):
            c._get_json("/nope")


def test_refresh_keeps_good_sources_when_one_fails(calls):
    overrides = {"/api/volunteeredition/11712b2b-e1a5-445a-814a-f1cbef06f5a8/volunteers": httpx.Response(500)}
    with FionaClient(BASE, "secret", transport=httpx.MockTransport(make_handler(calls, overrides))) as c:
        idx = PeopleIndex()
        idx.refresh(c)
        assert idx.errors
        assert idx.search("roland")


ACC_ID = "801029f7-8810-4033-ba48-b2fc8c91f392"
BADGE_ID = "e497ab0a-eddf-479d-a732-4509c1122424"  # the approved badge in the fixture


def test_accreditation_codes_come_from_badge_on_id(calls):
    one = {**EXAMPLES["/accreditation/{accreditationId}/badges"][0], "Code": "FROM-BADGE", "VoucherCode": "V-BADGE"}
    overrides = {f"/api/accreditation/{ACC_ID}/badge/{BADGE_ID}": httpx.Response(200, json=one)}
    with FionaClient(BASE, "secret", transport=httpx.MockTransport(make_handler(calls, overrides))) as c:
        h = c.get_card_holder((PersonKind.ACCREDITATION, ACC_ID))
    assert (h.ref_code, h.badge_type) == ("FROM-BADGE", "Industry badge")
    assert any(r.url.path.endswith(f"/badge/{BADGE_ID}") for r in calls)


def test_accreditation_falls_back_to_badge_list(calls):
    overrides = {f"/api/accreditation/{ACC_ID}/badge/{BADGE_ID}": httpx.Response(500)}
    with FionaClient(BASE, "secret", transport=httpx.MockTransport(make_handler(calls, overrides))) as c:
        h = c.get_card_holder((PersonKind.ACCREDITATION, ACC_ID))
    assert h.ref_code == "UTFNuTv9w3KB0Uzhw6B4NLKeQXUsth0mblSQ0AdTRK4"


def test_volunteer_codes(calls):
    vid = "10ebd43e-9f05-4f82-a04b-db3fee781056"
    vol = {**EXAMPLES["/volunteer/{volunteerId}"], "VoucherCode": "VOL-VOUCHER", "QrCodeOnBadge": "VOL-QR"}
    overrides = {f"/api/volunteer/{vid}": httpx.Response(200, json=vol)}
    with FionaClient(BASE, "secret", transport=httpx.MockTransport(make_handler(calls, overrides))) as c:
        h = c.get_card_holder((PersonKind.VOLUNTEER, vid))
    assert (h.qr_code, h.ref_code) == ("VOL-QR", "VOL-VOUCHER")


def test_accreditation_qr_is_qr_code_on_badge(calls):
    acc = {**EXAMPLES["/accreditation/{accreditationId}"], "QrCodeOnBadge": "ACC-QR"}
    overrides = {f"/api/accreditation/{ACC_ID}": httpx.Response(200, json=acc)}
    with FionaClient(BASE, "secret", transport=httpx.MockTransport(make_handler(calls, overrides))) as c:
        h = c.get_card_holder((PersonKind.ACCREDITATION, ACC_ID))
    assert (h.qr_code, h.ref_code) == ("ACC-QR", "UTFNuTv9w3KB0Uzhw6B4NLKeQXUsth0mblSQ0AdTRK4")
