"""Scrape.do: GET /plugin/google/search (ready-made Google Search API), parsed JSON, then
GET /plugin/google/goto for each link still on Google.

Documentation:
https://scrape.do/documentation/google-scraper-api/search/search/
https://scrape.do/documentation/google-scraper-api/goto/
"""

from __future__ import annotations

from collections.abc import Generator

from serp_bench.ai_overview import read as read_ai_overview
from serp_bench.models import (
    Device,
    Echo,
    FollowUp,
    HttpRequest,
    OrganicResult,
    RawResponse,
    Serp,
    Task,
)
from serp_bench.provider import Provider, absolute_google, pending

TOKEN = "SCRAPEDO_TOKEN"
# How many times the links still unresolved are gone through: enough to fill the time the
# benchmark gives a follow-up (`resolve_budget_seconds`), which is what ends it.
GOTO_PASSES = 12
GOTO_WAIT = 30.0  # seconds between two passes: Google hands a page's links out over time
COST_HEADER = "scrape.do-request-cost"
REQUEST_ID_HEADER = "scrape.do-request-id"

# `search_information.organic_results_state`, Google's note about the result set.
_EXACT = "results for exact spelling"
_SUBSTITUTED = "empty showing"  # nothing for the query as asked; results for something close


def _header(raw: RawResponse, name: str) -> str | None:
    for key, value in raw.headers.items():
        if key.lower() == name:
            return value
    return None


class ScrapeDo(Provider):
    def build_request(self, task: Task) -> HttpRequest:
        params = {
            # The token travels in the address: the API documents no header for it. The
            # runner logs requests through `loggable`, which removes it.
            "token": self.secret(TOKEN),
            "q": task.query,
            "gl": task.country.lower(),
            "hl": task.locale.split("-")[0].lower(),
            # The cache is on by default and would answer a repeated search from memory for
            # six hours. The benchmark measures a search, so it is switched off.
            "cache": "false",
            # Scrape.do offers two ways to the addresses behind Google's redirect links: this
            # option of the search, and the link endpoint (`follow_up`). They do not add up:
            # a link the search has tried itself is refused by the endpoint afterwards
            # ("resolve failed": 0 of 34 links over five searches on 2026-12-14), while the
            # links of a search sent without the option all resolved there (7 of 7). The
            # option alone resolved one or two links of a page. So the search leaves the
            # links as Google gave them, and every one of them goes to the endpoint.
            # Under a methodology with no follow-up the option stays on, as it was then.
            "resolveGoto": "false" if self.two_step else "true",
        }
        if task.device is Device.mobile:
            params["device"] = "mobile"
        if task.page > 1:
            params["start"] = str((task.page - 1) * 10)  # an offset in steps of 10
        if task.location:
            params["location"] = task.location  # the canonical name; encoded on their side
        if task.time_range == "week":
            params["time_period"] = "last_week"
        return HttpRequest(method="GET", url=f"{self.base_url}/plugin/google/search", params=params)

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
        asked = data.get("search_parameters") or {}
        state = str(
            (data.get("search_information") or {}).get("organic_results_state") or ""
        ).lower()
        return Serp(
            organic=organic,
            ai_overview=read_ai_overview(data.get("ai_overview")),
            provider_request_id=_header(raw, REQUEST_ID_HEADER),
            echo=Echo(query=asked.get("q"), country=asked.get("gl"), locale=asked.get("hl")),
            substituted=True if _SUBSTITUTED in state else False if state == _EXACT else None,
        )

    def follow_up(
        self, task: Task, raw: RawResponse, serp: Serp
    ) -> Generator[FollowUp, list[RawResponse], None] | None:
        """GET /plugin/google/goto, one link per request, 0 credits. A link Google is not
        ready to give answers 502 and is asked for again on the next pass."""
        return self._resolve(serp)

    def _resolve(self, serp: Serp) -> Generator[FollowUp, list[RawResponse], None]:
        wait = 0.0
        for _ in range(GOTO_PASSES):
            left = pending(serp)
            if not left:
                return
            # One after another: "send only one request for each link at a time", and the
            # links of one page share Google's queue.
            for result in left:
                request = HttpRequest(
                    method="GET",
                    url=f"{self.base_url}/plugin/google/goto",
                    params={"token": self.secret(TOKEN), "url": absolute_google(result.url)},
                )
                (answer,) = yield FollowUp(requests=[request], wait=wait)
                wait = 0.0
                if answer.error or answer.status != 200:
                    continue
                destination = answer.json().get("destination")
                if destination:
                    result.url = destination
            wait = GOTO_WAIT

    def billed_units(self, raw: RawResponse) -> float | None:
        """Credits charged, from the `Scrape.do-Request-Cost` header, when it is there."""
        value = _header(raw, COST_HEADER)
        try:
            return None if value is None else float(value)
        except ValueError:
            return None
