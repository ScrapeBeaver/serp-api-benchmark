"""ScrapeBeaver: POST /v1/search/light, then /v1/resolve for the links still on Google.

Documentation:
https://scrapebeaver.com/docs/google-search/request-and-response
https://scrapebeaver.com/docs/resolve-links
"""

from __future__ import annotations

from collections.abc import Generator

from serp_bench.ai_overview import read as read_ai_overview
from serp_bench.models import (
    VOID_AUTH_OR_CREDITS,
    Echo,
    FailureClass,
    FollowUp,
    HttpRequest,
    OrganicResult,
    RawResponse,
    Serp,
    Task,
)
from serp_bench.provider import RETRY_AFTER_ERROR, Provider, pending
from serp_bench.uule import uule

API_KEY = "SCRAPEBEAVER_API_KEY"


class ScrapeBeaver(Provider):
    def build_request(self, task: Task) -> HttpRequest:
        body: dict[str, object] = {
            "query": task.query,
            "country": task.country.upper(),
            "locale": task.locale,
            "device": task.device.value,
        }
        if self.two_step:
            # The links the page cannot give at once are resolved after the answer, at no
            # charge, and collected from /v1/resolve (`follow_up`).
            body["resolve_links"] = True
        if task.page > 1:
            body["start"] = (task.page - 1) * 10  # 0 is page 1, 10 is page 2
        if task.location:
            body["uule"] = uule(task.location)
        if task.time_range == "week":
            body["time_range"] = "week"
        return HttpRequest(
            method="POST",
            url=f"{self.base_url}/v1/search/light",
            headers={"X-API-Key": self.secret(API_KEY)},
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
                displayed_url=item.get("displayed_link"),
            )
            for item in data["organic_results"]
        ]
        used = data.get("search_parameters") or {}
        return Serp(
            organic=organic,
            ai_overview=read_ai_overview(data.get("ai_overview")),
            provider_request_id=(data.get("search_metadata") or {}).get("id"),
            echo=Echo(query=used.get("q"), country=used.get("gl"), locale=used.get("hl")),
        )

    def follow_up(
        self, task: Task, raw: RawResponse, serp: Serp
    ) -> Generator[FollowUp, list[RawResponse], None] | None:
        """GET /v1/resolve/{id} until the links of the search are there, the endpoint says it
        has finished, or the run's time for a follow-up is up. Free of charge."""
        meta = raw.json().get("search_metadata") or {}
        return self._resolve(serp, str(meta["id"]), meta) if meta.get("id") else None

    def _resolve(
        self, serp: Serp, search_id: str, meta: dict
    ) -> Generator[FollowUp, list[RawResponse], None]:
        headers = {"X-API-Key": self.secret(API_KEY)}
        poll = HttpRequest(
            method="GET", url=f"{self.base_url}/v1/resolve/{search_id}", headers=headers
        )
        start = HttpRequest(
            method="POST",
            url=f"{self.base_url}/v1/resolve",
            headers=headers,
            json_body={"id": search_id},
        )
        # A search that is resolving its links says so (`resolve_status`) and when to ask
        # (`resolve_after`). One that says nothing has not started: POST starts it.
        request = poll if meta.get("resolve_status") else start
        wait = float(meta.get("resolve_after") or 0)
        # The endpoint frees the links of a page one after another, some seven seconds
        # apart: a page with ten links on Google takes more than a minute. It is asked until
        # it says it has finished (`retry_after: null`) or the run's time is up.
        while True:
            (answer,) = yield FollowUp(requests=[request], wait=wait)
            if answer.error or answer.status != 200:
                wait = RETRY_AFTER_ERROR  # the endpoint's own limit, or a hiccup
                continue
            request = poll
            data = answer.json()
            # Each link of the page: Google's redirect and, once known, the address behind it.
            real = {link["link"]: link.get("url") for link in data.get("links") or []}
            for result in serp.organic:
                if real.get(result.url):
                    result.url = real[result.url]
            if not pending(serp) or data.get("retry_after") is None:
                return
            wait = max(1.0, float(data["retry_after"]))

    def classify_error(self, raw: RawResponse) -> FailureClass | None:
        """A failed search keeps the full envelope and says so in three places."""
        data = raw.json()
        status = (data.get("search_metadata") or {}).get("status")
        if data.get("error") or status == "Failed" or data.get("organic_success") is False:
            return FailureClass.provider_error
        return None

    def own_fault(self, raw: RawResponse) -> str | None:
        """429 with `limit: monthly` means the account's monthly searches are used up.
        That is our account, not the service; the other 429s (concurrency, rate) stay
        failures, because a run never exceeds the documented limits."""
        if raw.status != 429:
            return None
        try:
            limit = raw.json().get("limit")
        except (ValueError, AttributeError):
            return None
        return VOID_AUTH_OR_CREDITS if limit == "monthly" else None

    def billed_units(self, raw: RawResponse) -> float | None:
        """One search is billed exactly when `organic_success` is true."""
        success = raw.json().get("organic_success")
        if success is None:
            return None
        return 1.0 if success else 0.0
