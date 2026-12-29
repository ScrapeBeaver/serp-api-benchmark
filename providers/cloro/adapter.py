"""cloro: POST /v1/monitor/google, the synchronous Google Search endpoint, then
POST /v1/monitor/google/goto for the links still on Google.

Documentation:
https://cloro.dev/docs/api-reference/endpoint/monitor-google.md
https://cloro.dev/docs/api-reference/endpoint/google/organic-results.md
https://cloro.dev/docs/api-reference/endpoint/google/resolve-goto.md
https://cloro.dev/docs/guides/error-handling.md
"""

from __future__ import annotations

from collections.abc import Generator
from urllib.parse import urlencode

from serp_bench.models import (
    Device,
    FailureClass,
    FollowUp,
    HttpRequest,
    OrganicResult,
    RawResponse,
    Serp,
    Task,
)
from serp_bench.provider import RETRY_AFTER_ERROR, Provider, absolute_google, pending
from serp_bench.uule import uule

API_KEY = "CLORO_API_KEY"
CHARGED_HEADER = "x-credits-charged"  # "reports the exact charge" of a synchronous request
GOOGLE_SEARCH = "https://www.google.com/search"


class Cloro(Provider):
    def build_request(self, task: Task) -> HttpRequest:
        language = task.locale.split("-")[0].lower()
        if task.page > 1 or task.time_range:
            # The standard request has no field for one later page on its own (`pages` returns
            # pages 1 to N together) and none for a time filter. Both are documented for a
            # Google address sent as `url`: `start` is "the usual shape if you drive pagination
            # yourself", and `tbs` is "applied as written". The address then owns the query,
            # the country, the language and the place, so nothing is sent beside it.
            address = {"q": task.query, "gl": task.country.lower(), "hl": language}
            if task.page > 1:
                address["start"] = str((task.page - 1) * 10)
            if task.time_range == "week":
                address["tbs"] = "qdr:w"
            if task.location:
                address["uule"] = uule(task.location)
            body: dict[str, object] = {"url": f"{GOOGLE_SEARCH}?{urlencode(address)}"}
        else:
            body = {"query": task.query, "country": task.country.upper(), "hl": language}
            if task.location:
                body["location"] = task.location  # Google's canonical name, as it is
        if task.device is Device.mobile:
            body["device"] = "mobile"
        return HttpRequest(
            method="POST",
            url=f"{self.base_url}/v1/monitor/google",
            headers={"Authorization": f"Bearer {self.secret(API_KEY)}"},
            json_body=body,
        )

    def parse(self, raw: RawResponse) -> Serp:
        data = raw.json()
        organic = [
            OrganicResult(
                position=int(item["position"]),
                # `link` is the destination. A redirect cloro could not resolve "can come back
                # unresolved": `link` is then "empty, missing, or a google.com/goto URL", with
                # Google's own link beside it as `redirectLink`. That link is then the address
                # the answer gives for the result, and what `follow_up` asks about.
                url=item.get("link") or item.get("redirectLink") or "",
                title=item["title"],
                snippet=item.get("snippet"),
                displayed_url=item.get("displayedLink"),
            )
            for item in data["result"]["organicResults"]
        ]
        # The AI Overview is a paid add-on (`include.aioverview`) and is not asked for, so the
        # answer has no such block. The response does not say what query or country it used.
        return Serp(organic=organic)

    def follow_up(
        self, task: Task, raw: RawResponse, serp: Serp
    ) -> Generator[FollowUp, list[RawResponse], None] | None:
        """POST /v1/monitor/google/goto: one of Google's redirects goes in, the address it
        points to comes back. 0.1 credits for a link that is answered, nothing for a call
        that fails. "Most links resolve in less than 1 second. Some take up to 5 minutes",
        and the call stays open that long. The endpoint has its own limit (500 requests a
        second) and takes none of the plan's concurrent requests, so the links of a page
        are asked for side by side."""
        return self._resolve(serp)

    def _resolve(self, serp: Serp) -> Generator[FollowUp, list[RawResponse], None]:
        request_for = {
            result.position: HttpRequest(
                method="POST",
                url=f"{self.base_url}/v1/monitor/google/goto",
                headers={"Authorization": f"Bearer {self.secret(API_KEY)}"},
                json_body={"url": absolute_google(result.url)},
            )
            for result in pending(serp)
        }
        left = pending(serp)
        wait = 0.0
        # A link whose answer is no verdict (502 "goto did not answer a redirect", any other
        # status, nothing at all) is asked for again with the others that are left, until
        # every link has its address or the run's time is up.
        while left:
            answers = yield FollowUp(
                requests=[request_for[result.position] for result in left], wait=wait
            )
            again = []
            for result, answer in zip(left, answers, strict=True):
                data = {} if answer.error or answer.status != 200 else answer.json()
                if data.get("url"):
                    result.url = data["url"]
                else:
                    again.append(result)
            left = again
            wait = RETRY_AFTER_ERROR

    def classify_error(self, raw: RawResponse) -> FailureClass | None:
        """A failure comes with its own HTTP status and `success: false`. A 200 that says
        `success: false` is not documented; if it comes, it is the provider's error."""
        if raw.json().get("success") is False:
            return FailureClass.provider_error
        return None

    def billed_units(self, raw: RawResponse) -> float | None:
        """Credits charged, from the `X-Credits-Charged` header, when it is there."""
        for name, value in raw.headers.items():
            if name.lower() == CHARGED_HEADER:
                try:
                    return float(value)
                except ValueError:
                    return None
        return None
