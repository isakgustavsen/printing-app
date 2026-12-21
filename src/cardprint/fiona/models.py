"""Typed views of the Fiona xAPI responses we use for printing cards.

The xAPI is inconsistent about key casing: some endpoints return
PascalCase (``NameOnBadge``, ``Person.Description``), others camelCase
(``description``, ``id``). ``_get`` looks keys up case-insensitively so
the parsers work with either.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class PersonKind(str, Enum):
    VOLUNTEER = "volunteer"
    ACCREDITATION = "accreditation"


def _get(data: dict[str, Any] | None, key: str, default: Any = None) -> Any:
    if not data:
        return default
    if key in data:
        return data[key]
    lowered = key.lower()
    for k, v in data.items():
        if k.lower() == lowered:
            return v
    return default


def _ref_name(data: dict[str, Any] | None, key: str) -> str | None:
    """Description of a Reference2/LookupValue field, or None if empty or '-'."""
    desc = _get(_get(data, key) or {}, "description")
    if desc is None or str(desc).strip() in ("", "-"):
        return None
    return str(desc)


def _ref_id(data: dict[str, Any] | None, key: str) -> str | None:
    return _get(_get(data, key) or {}, "id")


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass(frozen=True)
class Source:
    """A list a person can be found in: a guestbook or a volunteer edition."""

    kind: PersonKind
    id: str
    name: str


@dataclass(frozen=True)
class PersonRef:
    """One row from a list endpoint: enough to show in search results."""

    kind: PersonKind
    id: str
    name: str
    source: Source | None = None

    @classmethod
    def from_list_item(cls, kind: PersonKind, item: dict[str, Any], source: Source | None = None) -> PersonRef:
        return cls(kind=kind, id=str(_get(item, "id")), name=str(_get(item, "description") or ""), source=source)


@dataclass(frozen=True)
class Attachment:
    id: str | None
    title: str | None
    original_file_name: str | None
    type: str | None
    token: str  # the attachment "Value"; exchange via GET /attachment/{token}

    @classmethod
    def parse(cls, data: dict[str, Any] | None) -> Attachment | None:
        token = _get(data, "value")
        if not data or not token:
            return None
        return cls(
            id=_get(data, "id"),
            title=_get(data, "title"),
            original_file_name=_get(data, "originalFileName"),
            type=_ref_name(data, "type"),
            token=str(token),
        )


@dataclass(frozen=True)
class AccreditationBadge:
    id: str
    badge_type: str | None  # GuestbookBadge, e.g. "Industry badge"
    variant: str | None  # ProductVariant, e.g. "Regular"
    status: str | None  # e.g. "Approved"
    code: str | None
    voucher_code: str | None

    @classmethod
    def parse(cls, data: dict[str, Any]) -> AccreditationBadge:
        return cls(
            id=str(_get(data, "id")),
            badge_type=_ref_name(data, "GuestbookBadge"),
            variant=_ref_name(data, "ProductVariant"),
            status=_ref_name(data, "Status"),
            code=_get(data, "Code"),
            voucher_code=_get(data, "VoucherCode"),
        )


def primary_badge(badges: list[AccreditationBadge]) -> AccreditationBadge | None:
    """The badge that goes on the card: the first approved one, else the first."""
    return next((b for b in badges if (b.status or "").lower() == "approved"), badges[0] if badges else None)


@dataclass
class CardHolder:
    """Everything about one person that might go on a printed card.

    Built from either a volunteer or an accreditation detail response.
    ``raw`` keeps the full response so templates can reach any field.
    """

    kind: PersonKind
    id: str
    name: str
    person_id: str | None = None
    organisation: str | None = None  # CompanyOnBadge (accreditation)
    role: str | None = None  # AssignedPosition (volunteer) / ProfessionOnBadge (accreditation)
    badge_type: str | None = None  # Badge (volunteer) / GuestbookBadge (accreditation badge)
    status: str | None = None
    edition: str | None = None  # VolunteerEdition / Guestbook name
    qr_code: str | None = None  # QrCodeOnBadge (volunteer) / badge Code (accreditation)
    voucher_code: str | None = None
    ref_code: str | None = None  # printed in the code box on the back: badge Code / volunteer VoucherCode
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    photo: Attachment | None = None
    badges: list[AccreditationBadge] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_volunteer(cls, data: dict[str, Any]) -> CardHolder:
        return cls(
            kind=PersonKind.VOLUNTEER,
            id=str(_get(data, "Id")),
            name=_ref_name(data, "Person") or "",
            person_id=_ref_id(data, "Person"),
            role=_ref_name(data, "AssignedPosition"),
            badge_type=_ref_name(data, "Badge"),
            status=_ref_name(data, "Status"),
            edition=_ref_name(data, "VolunteerEdition"),
            # Volunteers have no badge record: the voucher code is both the QR code and the printed code.
            qr_code=_get(data, "VoucherCode"),
            voucher_code=_get(data, "VoucherCode"),
            ref_code=_get(data, "VoucherCode"),
            photo=Attachment.parse(_get(data, "FavoriteImageAttachment")),
            raw=data,
        )

    @classmethod
    def from_accreditation(cls, data: dict[str, Any], badges: list[AccreditationBadge] | None = None) -> CardHolder:
        badges = badges or []
        primary = primary_badge(badges)
        return cls(
            kind=PersonKind.ACCREDITATION,
            id=str(_get(data, "Id")),
            name=_get(data, "NameOnBadge") or _ref_name(data, "Person") or "",
            person_id=_ref_id(data, "Person"),
            organisation=_get(data, "CompanyOnBadge") or _ref_name(data, "EmployerCompany"),
            role=_get(data, "ProfessionOnBadge"),
            badge_type=primary.badge_type if primary else None,
            status=_ref_name(data, "Status"),
            edition=_ref_name(data, "Guestbook"),
            qr_code=primary.code if primary else None,
            voucher_code=primary.voucher_code if primary else None,
            ref_code=primary.code if primary else None,  # the badge code, as in the QR code
            valid_from=_parse_dt(_get(data, "AvailabilityStartsOn")),
            valid_until=_parse_dt(_get(data, "AvailabilityEndsOn")),
            photo=Attachment.parse(_get(data, "FavoriteImageAttachment")),
            badges=badges,
            raw=data,
        )
