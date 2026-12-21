"""Scrapingdog: GET /google (Google Search API, standard search), then the Google Goto
API for each link still on Google.

Documentation:
https://www.scrapingdog.com/documentation/google-search-api/
https://www.scrapingdog.com/documentation/google-goto-api/
"""

from __future__ import annotations

from collections.abc import Generator
from urllib.parse import parse_qs, urlencode, urlparse

from serp_bench.ai_overview import read as read_ai_overview
from serp_bench.models import (
    Echo,
    FollowUp,
    HttpRequest,
    OrganicResult,
    RawResponse,
    Serp,
    Task,
)
from serp_bench.provider import RETRY_AFTER_ERROR, Provider, pending
from serp_bench.uule import uule

API_KEY = "SCRAPINGDOG_API_KEY"

# `search_information.organic_results_state`, Google's note about the result set.
_EXACT = "results for exact spelling"
_SUBSTITUTED = "empty showing"  # nothing for the query as asked; results for something close


class Scrapingdog(Provider):
    def build_request(self, task: Task) -> HttpRequest:
        params = {
            # The key travels in the address: the API documents no header for it. The runner
            # logs requests through `loggable`, which removes it.
            "api_key": self.secret(API_KEY),
            "query": task.query,
            "country": task.country.lower(),
            "language": task.locale.split("-")[0].lower(),  # a language, not a locale: "en", "de"
            "page": str(task.page - 1),  # the first page is 0
            "advance_search": "false",  # the standard search, 5 credits
        }
        if task.device.value == "mobile":
            params["mob_search"] = "true"  # documented at 10 credits
        if task.location:
            params["uule"] = uule(task.location)
        if task.time_range == "week":
            params["tbs"] = "qdr:w"
        return HttpRequest(method="GET", url=f"{self.base_url}/google", params=params)

    def follow_up(
        self, task: Task, raw: RawResponse, serp: Serp
    ) -> Generator[FollowUp, list[RawResponse], None] | None:
        """The Google Goto API, 0 credits. A result whose link is Google's carries a
        ready-made call to it (`google_goto_link`) and the seconds after which Google will
        answer it (`retry_after_seconds`): the links of a page come free one after another,
        about eight seconds apart."""
        items = {int(item["rank"]): item for item in raw.json()["organic_results"]}
        return self._resolve(serp, items)

    def _resolve(
        self, serp: Serp, items: dict[int, dict]
    ) -> Generator[FollowUp, list[RawResponse], None]:
        # Only a call to the API's own endpoint is followed, whatever the answer holds.
        endpoint = f"{self.base_url}/google_goto?"
        calls = []
        for result in pending(serp):
            item = items.get(result.position) or {}
            link = item.get("google_goto_link")
            if isinstance(link, str) and link.startswith(endpoint):
                calls.append((float(item.get("retry_after_seconds") or 0), result, link))
        calls.sort(key=lambda call: call[0])
        wait = 0.0
        # Each link is asked for when Google frees it. One whose answer is no verdict (an
        # error, or neither an address nor a wait) is put back and asked for again after
        # the others have had their turn, until every link has its address or the run's
        # time is up.
        while calls:
            again = []
            for ready, result, link in calls:
                while True:
                    request = HttpRequest(method="GET", url=link)
                    # One second past the moment the answer names: asking early is refused.
                    (answer,) = yield FollowUp(requests=[request], not_before=ready + 1, wait=wait)
                    wait = 0.0
                    data = {} if answer.error or answer.status != 200 else answer.json()
                    if data.get("url"):
                        result.url = data["url"]
                        break
                    if data.get("remaining_seconds") is not None:  # asked before it was ready
                        wait = float(data["remaining_seconds"]) + 1
                    elif data.get("next_link"):  # Google queued it: its next link, after the wait
                        query = urlencode(
                            {"api_key": self.secret(API_KEY), "url": data["next_link"]}
                        )
                        link = f"{endpoint}{query}"
                        wait = float(data.get("will_resolve_in_seconds") or 5) + 1
                    else:
                        again.append((ready, result, link))
                        wait = RETRY_AFTER_ERROR
                        break
            calls = again

    def parse(self, raw: RawResponse) -> Serp:
        data = raw.json()
        organic = [
            OrganicResult(
                position=int(item["rank"]),
                url=item["link"],
                title=item["title"],
                snippet=item.get("snippet"),
                displayed_url=item.get("displayed_link"),
            )
            for item in data["organic_results"]
        ]
        info = data.get("search_information") or {}
        # `query_displayed` is the query after Google's spelling correction, so it is not
        # what was asked. The Google address the response reports is.
        used = parse_qs(urlparse(info.get("url") or "").query)
        state = str(info.get("organic_results_state") or "").lower()
        return Serp(
            organic=organic,
            ai_overview=read_ai_overview(data.get("ai_overview")),
            echo=Echo(
                query=(used.get("q") or [None])[0],
                country=(used.get("gl") or [None])[0],
                locale=(used.get("hl") or [None])[0],
            ),
            substituted=True if _SUBSTITUTED in state else False if state == _EXACT else None,
        )
