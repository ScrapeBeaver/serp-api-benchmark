"""Serper: POST /search, then POST /resolve for the links still on Google.

The API documentation is behind a login (https://serper.dev/). The request and the
response below are the ones its dashboard shows; what a live call returned is recorded in
`fixtures/`. The links and /resolve: https://serper.dev/google-links
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from serp_bench.models import (
    VOID_AUTH_OR_CREDITS,
    Echo,
    FollowUp,
    HttpRequest,
    OrganicResult,
    RawResponse,
    Serp,
    Task,
)
from serp_bench.provider import RETRY_AFTER_ERROR, Provider, pending

API_KEY = "SERPER_API_KEY"
OUT_OF_CREDITS = "Not enough credits"  # the `message` of an account with nothing left


class Serper(Provider):
    def build_request(self, task: Task) -> HttpRequest:
        body: dict[str, object] = {
            "q": task.query,
            "gl": task.country.lower(),
            "hl": task.locale.split("-")[0].lower(),
        }
        if self.two_step:
            # Real addresses in place of Google's redirects, as far as the search can give
            # them. The documented default; sent all the same, so the request does not
            # depend on what the default is.
            body["resolveLinks"] = True
        if task.page > 1:
            body["page"] = task.page
        if task.location:
            body["location"] = task.location  # the place by name, as Google spells it
        if task.time_range == "week":
            body["tbs"] = "qdr:w"
        return HttpRequest(
            method="POST",
            url=f"{self.base_url}/search",
            headers={"X-API-KEY": self.secret(API_KEY)},
            json_body=body,
        )

    def parse(self, raw: RawResponse) -> Serp:
        data = raw.json()
        organic = [
            OrganicResult(
                position=int(item["position"]),
                url=item["link"],
                title=item["title"],
                snippet=item.get("snippet"),
            )
            for item in data["organic"]
        ]
        used = data.get("searchParameters") or {}
        return Serp(
            organic=organic,
            echo=Echo(query=used.get("q"), country=used.get("gl"), locale=used.get("hl")),
        )

    def follow_up(
        self, task: Task, raw: RawResponse, serp: Serp
    ) -> Generator[FollowUp, list[RawResponse], None] | None:
        """POST /resolve: the search's answer goes in and comes back with real addresses.
        0 credits. Links that are not ready stay Google's, and the answer says when to send
        it again (`retryAfter`)."""
        return self._resolve(serp, raw.json())

    def _resolve(self, serp: Serp, page: Any) -> Generator[FollowUp, list[RawResponse], None]:
        headers = {"X-API-KEY": self.secret(API_KEY)}
        wait = 0.0
        # Asked until the answer names no `retryAfter`, or the run's time is up.
        while True:
            request = HttpRequest(
                method="POST", url=f"{self.base_url}/resolve", headers=headers, json_body=page
            )
            (answer,) = yield FollowUp(requests=[request], wait=wait)
            if answer.error or answer.status != 200:
                wait = RETRY_AFTER_ERROR
                continue
            page = answer.json()
            real = {int(item["position"]): item["link"] for item in page.get("organic") or []}
            for result in serp.organic:
                if result.position in real:
                    result.url = real[result.position]
            if not pending(serp) or page.get("retryAfter") is None:
                return
            wait = max(1.0, float(page["retryAfter"]))

    def own_fault(self, raw: RawResponse) -> str | None:
        """An account with no credits left is answered with HTTP 400, the status of a bad
        request, and `{"message": "Not enough credits"}`. That is our account, not the
        service; any other 400 stays a failure."""
        if raw.status != 400:
            return None
        try:
            message = raw.json().get("message")
        except (ValueError, AttributeError):
            return None
        return VOID_AUTH_OR_CREDITS if message == OUT_OF_CREDITS else None

    def billed_units(self, raw: RawResponse) -> float | None:
        """The `credits` field of the answer, when it is there."""
        credits = raw.json().get("credits")
        return None if credits is None else float(credits)
