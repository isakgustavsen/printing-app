"""HTTP client for the Fiona Online xAPI (read side, people only).

Spec: https://docs.fiona-online.net/xapi/openapi.json
Base URL is per organisation, e.g. ``https://<org>-xapi.fiona-online.net/api``.
Auth is an API key sent in the ``X-ApiKey`` header.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

import httpx

from .models import AccreditationBadge, Attachment, CardHolder, PersonKind, PersonRef, Source, _get, primary_badge


class FionaError(Exception):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class FionaNotFound(FionaError):
    pass


class FionaAuthError(FionaError):
    pass


def _seg(value: str) -> str:
    """Encode one path segment. Attachment tokens are base64 and may contain '/' or '+'."""
    return quote(str(value), safe="")


class FionaClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers={"X-ApiKey": api_key, "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
        )
        # Photos come from pre-signed S3 URLs: fetch them without our API key.
        self._download = httpx.Client(timeout=timeout, transport=transport, follow_redirects=True)

    def close(self) -> None:
        self._http.close()
        self._download.close()

    def __enter__(self) -> FionaClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- low level ---------------------------------------------------------

    def _get_json(self, path: str) -> Any:
        try:
            resp = self._http.get(path.lstrip("/"))
        except httpx.HTTPError as e:
            raise FionaError(f"Could not reach Fiona: {e}") from e
        if resp.status_code in (401, 403):
            raise FionaAuthError("Fiona rejected the API key", resp.status_code)
        if resp.status_code == 404:
            raise FionaNotFound(f"Not found in Fiona: {path}", 404)
        if resp.status_code >= 400:
            raise FionaError(f"Fiona returned {resp.status_code} for {path}: {resp.text[:300]}", resp.status_code)
        try:
            return resp.json()
        except json.JSONDecodeError:
            # Some endpoints are documented as text/plain; return the body as-is.
            return resp.text

    # -- sources (where people are listed) ---------------------------------

    def list_guestbooks(self) -> list[dict[str, Any]]:
        return self._get_json("/guestbooks")

    def get_guestbook(self, guestbook_id: str) -> dict[str, Any]:
        return self._get_json(f"/guestbook/{_seg(guestbook_id)}")

    def list_volunteer_editions(self) -> list[dict[str, Any]]:
        return self._get_json("/volunteereditions")

    def get_volunteer_edition(self, edition_id: str) -> dict[str, Any]:
        return self._get_json(f"/volunteeredition/{_seg(edition_id)}")

    def list_sources(self, *, active_only: bool = True) -> list[Source]:
        """All guestbooks and volunteer editions.

        The list endpoints don't include ``isActive``, so with
        ``active_only`` each one is fetched by id to check it.
        """
        sources: list[Source] = []
        for gb in self.list_guestbooks():
            gid = str(_get(gb, "id"))
            if active_only and not _get(self.get_guestbook(gid), "isActive", True):
                continue
            sources.append(Source(PersonKind.ACCREDITATION, gid, str(_get(gb, "description") or "")))
        for ve in self.list_volunteer_editions():
            vid = str(_get(ve, "id"))
            if active_only and not _get(self.get_volunteer_edition(vid), "isActive", True):
                continue
            sources.append(Source(PersonKind.VOLUNTEER, vid, str(_get(ve, "description") or "")))
        return sources

    # -- people lists (used to build the local search index) ---------------

    def list_accreditations(self, guestbook_id: str, source: Source | None = None) -> list[PersonRef]:
        items = self._get_json(f"/guestbook/{_seg(guestbook_id)}/accreditations")
        return [PersonRef.from_list_item(PersonKind.ACCREDITATION, i, source) for i in items]

    def list_volunteers(self, edition_id: str, source: Source | None = None) -> list[PersonRef]:
        items = self._get_json(f"/volunteeredition/{_seg(edition_id)}/volunteers")
        return [PersonRef.from_list_item(PersonKind.VOLUNTEER, i, source) for i in items]

    def list_people(self, source: Source) -> list[PersonRef]:
        if source.kind is PersonKind.VOLUNTEER:
            return self.list_volunteers(source.id, source)
        return self.list_accreditations(source.id, source)

    # -- details on id ------------------------------------------------------

    def get_volunteer(self, volunteer_id: str) -> dict[str, Any]:
        return self._get_json(f"/volunteer/{_seg(volunteer_id)}")

    def get_accreditation(self, accreditation_id: str) -> dict[str, Any]:
        return self._get_json(f"/accreditation/{_seg(accreditation_id)}")

    def get_accreditation_badges(self, accreditation_id: str) -> list[AccreditationBadge]:
        items = self._get_json(f"/accreditation/{_seg(accreditation_id)}/badges")
        return [AccreditationBadge.parse(i) for i in items]

    def get_accreditation_badge(self, accreditation_id: str, badge_id: str) -> AccreditationBadge:
        """One badge ("Badge on id"), with its Code (QR code and printed code) and VoucherCode."""
        return AccreditationBadge.parse(
            self._get_json(f"/accreditation/{_seg(accreditation_id)}/badge/{_seg(badge_id)}")
        )

    def get_person(self, person_id: str) -> dict[str, Any]:
        return self._get_json(f"/person/{_seg(person_id)}")

    def get_card_holder(self, ref: PersonRef | tuple[PersonKind, str]) -> CardHolder:
        """Fetch the details for one search result, normalised for printing."""
        kind, pid = (ref.kind, ref.id) if isinstance(ref, PersonRef) else ref
        if kind is PersonKind.VOLUNTEER:
            return CardHolder.from_volunteer(self.get_volunteer(pid))
        data = self.get_accreditation(pid)
        badges = self.get_accreditation_badges(pid)
        primary = primary_badge(badges)
        if primary is not None:
            # The codes on the card come from the badge itself ("Badge on id").
            # If that request fails, the list entry has the same fields.
            try:
                fresh = self.get_accreditation_badge(pid, primary.id)
            except FionaError:
                fresh = None
            if fresh is not None:
                badges = [fresh if b is primary else b for b in badges]
        return CardHolder.from_accreditation(data, badges)

    # -- photos -------------------------------------------------------------

    def get_attachment_url(self, token: str) -> str:
        """Exchange an attachment token for a temporary download URL (valid ~15 minutes)."""
        body = self._get_json(f"/attachment/{_seg(token)}")
        if isinstance(body, dict):
            url = _get(body, "accessUrl")
        else:
            text = str(body).strip()
            try:
                url = _get(json.loads(text), "accessUrl")
            except (json.JSONDecodeError, AttributeError):
                url = text.strip('"')
        if not url or not str(url).startswith("http"):
            raise FionaError(f"Unexpected attachment response: {str(body)[:200]}")
        return str(url)

    def download_attachment(self, attachment: Attachment) -> bytes:
        url = self.get_attachment_url(attachment.token)
        try:
            resp = self._download.get(url)
            resp.raise_for_status()
        except httpx.HTTPError as e:
            raise FionaError(f"Could not download attachment: {e}") from e
        return resp.content

    def get_photo(self, holder: CardHolder) -> bytes | None:
        return self.download_attachment(holder.photo) if holder.photo else None
