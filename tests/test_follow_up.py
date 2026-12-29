"""The follow-up: what a provider offers for the links a search left as Google's own.

The runner asks for it right after a delivered search and times it apart from the search.
An adapter only says what to ask and reads the answers; these tests drive each adapter's
steps by hand with answers of the shape its provider documents. No test reaches a provider.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Generator
from typing import Any

import httpx
import pytest
from conftest import FakeProvider, fake_config, make_task, make_tasks, ok_body

from serp_bench import runner
from serp_bench.models import FollowUp, HttpRequest, OrganicResult, RawResponse, Record, Serp, Task
from serp_bench.provider import RETRY_AFTER_ERROR, absolute_google, pending
from serp_bench.records import RecordWriter
from serp_bench.report import render, summarise
from serp_bench.runner import RunContext, run_tasks
from serp_bench.summary import measure

CTX = RunContext("test-run", "cfg000000000", "test", 0)
GOTO = "https://www.google.com/goto?url=CAES"


def run(tmp_path, providers, tasks, **options) -> list[Record]:
    settings = {
        "timeout": 5.0,
        "interval": 0.01,
        "max_in_flight": 4,
        "max_requests_per_provider": 1000,
        "resolve_budget": 5.0,
    }
    settings.update(options)
    with RecordWriter(tmp_path / "records.jsonl.gz") as writer:
        return asyncio.run(
            run_tasks(tasks=tasks, providers=providers, writer=writer, ctx=CTX, **settings)
        )


def real(records):
    return [r for r in records if not r.warmup]


def page_with_redirects(request: httpx.Request, on_google: tuple[int, ...] = (3, 6, 9)) -> dict:
    """A page of ten results where those at `on_google` are Google's redirects."""
    asked = json.loads(request.content)
    body = ok_body(asked["q"], asked["gl"])
    for position in on_google:
        body["results"][position - 1]["url"] = f"{GOTO}{position}"
    return body


class Resolving(FakeProvider):
    """A fake whose second endpoint gives one address per call, in page order."""

    wait = 0.0
    per_round = 1

    def __init__(self, config, handler=None) -> None:
        super().__init__(config, handler or self.serve)
        self.asked: list[str] = []

    def serve(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/resolve":
            links = json.loads(request.content)["links"]
            self.asked.append(",".join(link[-1] for link in links))
            done = {
                link: f"https://site-{link[-1]}.example/page" for link in links[: self.per_round]
            }
            return httpx.Response(200, json={"resolved": done})
        return httpx.Response(200, json=page_with_redirects(request))

    def follow_up(self, task: Task, raw: RawResponse, serp: Serp):
        return self._steps(serp)

    def _steps(self, serp: Serp) -> Generator[FollowUp, list[RawResponse], None]:
        while left := pending(serp):
            request = HttpRequest(
                method="POST",
                url="https://fake.invalid/resolve",
                json_body={"links": [result.url for result in left]},
            )
            (answer,) = yield FollowUp(requests=[request], wait=self.wait)
            for result in left:
                result.url = answer.json()["resolved"].get(result.url, result.url)


def wrappers(results) -> list[int]:
    return [result.pos for result in results if result.wrapper]


# --- the runner ---------------------------------------------------------------------------------


def test_the_follow_up_resolves_the_links_and_is_timed_apart_from_the_search(tmp_path, specs):
    provider = Resolving(fake_config(specs))
    provider.wait = 0.05
    (record,) = real(run(tmp_path, [provider], make_tasks(1)))
    assert record.outcome == "delivered"
    # The page as it ended has every address; the page of the search is kept beside it.
    assert wrappers(record.results) == []
    assert record.results_search is not None and wrappers(record.results_search) == [3, 6, 9]
    assert [r.pos for r in record.results] == [r.pos for r in record.results_search]
    assert record.results[2].host == "site-3.example"
    # Three rounds, one link each, each after its wait: the follow-up has its own clock.
    assert provider.asked == ["3,6,9", "6,9", "9"]
    assert record.resolve_requests == 3
    assert record.resolve_ms is not None and record.resolve_ms >= 150
    assert record.total_ms is not None and record.total_ms < 150  # the search alone
    assert record.resolved_ms == record.total_ms + record.resolve_ms
    text = record.model_dump_json()
    assert "site-3.example/page" not in text and GOTO not in text  # hosts and hashes only


def test_a_page_with_nothing_left_to_resolve_has_no_follow_up(tmp_path, specs):
    def clean(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page_with_redirects(request, on_google=()))

    provider = Resolving(fake_config(specs), clean)
    (record,) = real(run(tmp_path, [provider], make_tasks(1)))
    assert (record.results_search, record.resolve_ms, record.resolve_requests) == (None, None, None)
    assert record.resolved_ms == record.total_ms and provider.asked == []


def test_a_provider_that_offers_nothing_keeps_its_page_as_it_came(tmp_path, specs):
    def redirects(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page_with_redirects(request))

    (record,) = real(run(tmp_path, [FakeProvider(fake_config(specs), redirects)], make_tasks(1)))
    assert wrappers(record.results) == [3, 6, 9]
    assert (record.results_search, record.resolve_ms) == (None, None)


def test_follow_ups_are_off_without_a_budget_and_never_follow_a_failed_search(tmp_path, specs):
    provider = Resolving(fake_config(specs))
    (record,) = real(run(tmp_path, [provider], make_tasks(1), resolve_budget=0.0))
    assert wrappers(record.results) == [3, 6, 9] and record.resolve_ms is None

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={})

    broken = Resolving(fake_config(specs), failing)
    (record,) = real(run(tmp_path / "b", [broken], make_tasks(1)))
    assert record.outcome == "http_5xx" and record.resolve_ms is None and broken.asked == []


def test_the_follow_up_stops_when_its_time_is_up_and_keeps_what_it_has(tmp_path, specs):
    provider = Resolving(fake_config(specs))
    provider.wait = 0.2  # the first round fits into 0.3 s, the second would end after it
    (record,) = real(run(tmp_path, [provider], make_tasks(1), resolve_budget=0.3))
    assert record.outcome == "delivered"
    assert wrappers(record.results) == [6, 9] and wrappers(record.results_search) == [3, 6, 9]
    assert record.resolve_requests == 1
    assert record.resolve_ms is not None and record.resolve_ms < 300


def test_a_follow_up_that_asks_without_waiting_is_stopped_by_the_guard(
    tmp_path, specs, monkeypatch
):
    """Not a limit of a follow-up, a guard against an adapter gone wrong: the same number
    for every provider, and what was resolved before it stays."""

    class Stuck(Resolving):
        def serve(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == "/resolve":
                return httpx.Response(200, json={"resolved": {}})  # never an address
            return httpx.Response(200, json=page_with_redirects(request))

    monkeypatch.setattr(runner, "MAX_FOLLOW_UP_REQUESTS", 7)
    (record,) = real(run(tmp_path, [Stuck(fake_config(specs))], make_tasks(1)))
    assert record.outcome == "delivered" and record.resolve_requests == 7
    assert wrappers(record.results) == [3, 6, 9]


def test_an_unreadable_follow_up_answer_ends_the_follow_up_not_the_run(tmp_path, specs):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/resolve":
            return httpx.Response(200, json=page_with_redirects(request))
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, json={"resolved": {f"{GOTO}3": "https://a.example/"}})
        return httpx.Response(200, json={"unexpected": True})  # no "resolved": KeyError

    (record,) = real(run(tmp_path, [Resolving(fake_config(specs), handler)], make_tasks(1)))
    assert record.outcome == "delivered" and wrappers(record.results) == [6, 9]
    assert record.resolve_requests == 2


def test_waiting_for_links_does_not_take_a_place_in_the_timetable(tmp_path, specs):
    """A provider is skipped (void) when too many of its searches are still in flight. A
    search that has answered is not in flight, however long its follow-up goes on."""
    provider = Resolving(fake_config(specs))
    provider.wait = 0.15  # each follow-up outlasts the whole timetable
    records = real(run(tmp_path, [provider], make_tasks(5), max_in_flight=1, interval=0.02))
    assert [r.outcome for r in records] == ["delivered"] * 5
    assert all(wrappers(r.results) == [] for r in records)


def test_not_before_counts_from_the_answer_of_the_search(tmp_path, specs):
    class Timed(Resolving):
        def _steps(self, serp):
            for moment, result in zip((0.05, 0.1, 0.15), pending(serp), strict=True):
                request = HttpRequest(
                    method="POST",
                    url="https://fake.invalid/resolve",
                    json_body={"links": [result.url]},
                )
                (answer,) = yield FollowUp(requests=[request], not_before=moment)
                result.url = answer.json()["resolved"][result.url]

    (record,) = real(run(tmp_path, [Timed(fake_config(specs))], make_tasks(1)))
    assert wrappers(record.results) == [] and record.resolve_requests == 3
    # The third link was due 0.15 s after the search, not 0.05 + 0.1 + 0.15 after it.
    assert record.resolve_ms is not None and 150 <= record.resolve_ms < 290


def test_a_control_repeat_has_its_follow_up_too_and_a_warmup_has_none(tmp_path, specs):
    provider = Resolving(fake_config(specs))
    records = run(tmp_path, [provider], make_tasks(1))
    warmup = next(r for r in records if r.warmup)
    assert warmup.resolve_ms is None and wrappers(warmup.results) == [3, 6, 9]


# --- what the report and the summary say ------------------------------------------------------


def test_the_report_and_the_summary_give_links_and_time_both_ways(tmp_path, specs):
    provider = Resolving(fake_config(specs))
    provider.wait = 0.03
    records = run(tmp_path, [provider], make_tasks(25))
    (report,) = summarise(records)
    assert (report.resolved_links.k, report.resolved_links.n) == (250, 250)
    assert (report.resolved_links_search.k, report.resolved_links_search.n) == (175, 250)
    assert (report.followed_up.k, report.follow_up_requests) == (25, 75)
    text = render(records)
    assert "250/250 = 100.0%" in text and "175/250 = 70.0%" in text

    figures = measure(real(records))
    assert figures["resolved"][:1] + figures["resolved"][3:] == [100.0, 250, 250]
    assert figures["resolved_search"][:1] + figures["resolved_search"][3:] == [70.0, 175, 250]
    assert figures["followed_up"][0] == 100.0
    assert figures["resolved_pages"][0] == 100.0  # the pages go on to step 3 as they ended
    # Two medians: the search alone, and the search with the follow-up for its links.
    assert figures["p50"][0] < 0.09 <= figures["p50_resolved"][0]


def test_without_a_follow_up_the_two_figures_are_the_same(tmp_path, specs):
    def clean(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page_with_redirects(request, on_google=()))

    records = real(run(tmp_path, [Resolving(fake_config(specs), clean)], make_tasks(25)))
    figures = measure(records)
    assert figures["resolved"] == figures["resolved_search"]
    assert figures["p50"] == figures["p50_resolved"] and figures["followed_up"][0] == 0.0


def test_records_written_before_the_follow_up_still_read_and_count(tmp_path, specs):
    """A record of methodology 0.2 has none of the new fields."""
    (record,) = real(run(tmp_path, [FakeProvider(fake_config(specs))], make_tasks(1)))
    old = record.model_dump(mode="json")
    for key in ("results_search", "resolve_ms", "resolve_requests"):
        del old[key]
    again = Record.model_validate(old)
    assert again.resolve_ms is None and again.resolved_ms == again.total_ms
    assert measure([again])["resolved"] == measure([again])["resolved_search"]


# --- each adapter's steps, on answers of the documented shape -----------------------------------


def answer(body: Any, status: int = 200) -> RawResponse:
    return RawResponse(
        status=status, headers={}, body=json.dumps(body).encode(), ttfb_ms=1.0, total_ms=1.0
    )


def serp_of(*urls: str) -> Serp:
    return Serp(
        organic=[
            OrganicResult(position=i, url=url, title=f"Result {i}")
            for i, url in enumerate(urls, start=1)
        ]
    )


def drive(steps, answers: list[list[RawResponse]]) -> list[FollowUp]:
    """Send `answers` to an adapter's steps, round by round. Returns the rounds it asked."""
    rounds = [next(steps)]
    for batch in answers:
        try:
            rounds.append(steps.send(batch))
        except StopIteration:
            return rounds
    steps.close()
    return rounds


def test_helpers_for_adapters():
    serp = serp_of("https://a.example/", "/goto?url=CAES1", f"{GOTO}2", "https://share.google/x")
    assert [result.position for result in pending(serp)] == [2, 3, 4]
    assert absolute_google("/goto?url=CAES1") == "https://www.google.com/goto?url=CAES1"
    assert absolute_google(f"{GOTO}2") == f"{GOTO}2"


def test_scrapebeaver_polls_resolve_until_the_links_are_there(specs):
    provider = specs["scrapebeaver"].create({"SCRAPEBEAVER_API_KEY": "secret-value"})
    search = answer(
        {
            "search_metadata": {
                "id": "search-1",
                "resolve_status": "pending",
                "resolve_after": 4,
                "links_pending": 2,
            },
            "organic_results": [],
        }
    )
    serp = serp_of("https://a.example/", f"{GOTO}2", f"{GOTO}3")
    steps = provider.follow_up(make_task(), search, serp)

    def links(*pairs: tuple[int, str | None]) -> list[dict]:
        return [{"position": n, "link": f"{GOTO}{n}", "url": url} for n, url in pairs]

    partly = {"status": "pending", "retry_after": 7}
    partly["links"] = links((2, "https://b.example/"), (3, None))
    done = {"status": "complete", "retry_after": None, "links": links((3, "https://c.example/"))}
    # In between, the endpoint's own limit (429): it is asked again.
    rounds = drive(steps, [[answer(partly)], [answer({}, status=429)], [answer(done)]])
    assert [result.url for result in serp.organic] == [
        "https://a.example/",
        "https://b.example/",
        "https://c.example/",
    ]
    first = rounds[0].requests[0]
    assert (first.method, first.url) == ("GET", "https://api.scrapebeaver.com/v1/resolve/search-1")
    assert first.headers == {"X-API-Key": "secret-value"}
    assert [r.wait for r in rounds] == [4.0, 7.0, 5.0]  # as the answers say; 5 s after a refusal
    assert len(rounds) == 3  # complete: nothing more is asked


def test_scrapebeaver_starts_the_resolve_itself_when_the_search_did_not(specs):
    provider = specs["scrapebeaver"].create({"SCRAPEBEAVER_API_KEY": "secret-value"})
    serp = serp_of(f"{GOTO}1")
    steps = provider.follow_up(make_task(), answer({"search_metadata": {"id": "s-2"}}), serp)
    first = next(steps).requests[0]
    assert (first.method, first.url, first.json_body) == (
        "POST",
        "https://api.scrapebeaver.com/v1/resolve",
        {"id": "s-2"},
    )
    # A search with no id has nothing to ask for.
    assert provider.follow_up(make_task(), answer({"search_metadata": {}}), serp) is None


def test_serper_sends_the_answer_back_to_resolve_and_again_after_retry_after(specs):
    provider = specs["serper"].create({"SERPER_API_KEY": "secret-value"})
    page = {
        "searchParameters": {"q": "coffee"},
        "organic": [
            {"position": 1, "title": "A", "link": "https://a.example/"},
            {"position": 2, "title": "B", "link": f"{GOTO}2"},
            {"position": 3, "title": "C", "link": f"{GOTO}3"},
        ],
    }
    serp = provider.parse(answer(page))
    half = json.loads(json.dumps(page))
    half["organic"][1]["link"] = "https://b.example/"
    half["retryAfter"] = 12
    whole = json.loads(json.dumps(half))
    whole["organic"][2]["link"] = "https://c.example/"
    del whole["retryAfter"]
    steps = provider.follow_up(make_task(), answer(page), serp)
    rounds = drive(steps, [[answer(half)], [answer(whole)]])
    assert [result.url for result in pending(serp)] == []
    assert serp.organic[2].url == "https://c.example/"
    first, second = (r.requests[0] for r in rounds)
    assert (first.method, first.url) == ("POST", "https://google.serper.dev/resolve")
    assert first.headers == {"X-API-KEY": "secret-value"}
    assert first.json_body == page and second.json_body == half  # what came back goes in again
    assert [r.wait for r in rounds] == [0.0, 12.0]


def test_dataforseo_converts_the_links_its_search_left(specs):
    env = {"DATAFORSEO_LOGIN": "login-value", "DATAFORSEO_PASSWORD": "secret-value"}
    provider = specs["dataforseo"].create(env)
    serp = serp_of("https://a.example/", f"{GOTO}2", f"{GOTO}3")
    steps = provider.follow_up(make_task(), answer({"tasks": [{}]}), serp)

    def converted(**urls: str | None) -> RawResponse:
        items = [{"goto": f"{GOTO}{n[1:]}", "url": url} for n, url in urls.items()]
        return answer({"status_code": 20000, "tasks": [{"status_code": 20000, "result": items}]})

    rounds = drive(
        steps,
        [[converted(p2="https://b.example/", p3=None)], [converted(p3="https://c.example/")]],
    )
    assert pending(serp) == [] and serp.organic[1].url == "https://b.example/"
    first, second = (r.requests[0] for r in rounds)
    assert (first.method, first.url) == (
        "POST",
        "https://api.dataforseo.com/v3/appendix/goto_url_converter",
    )
    assert first.headers["Authorization"] == "Basic bG9naW4tdmFsdWU6c2VjcmV0LXZhbHVl"
    assert first.json_body == [{"goto_urls": [f"{GOTO}2", f"{GOTO}3"]}]
    assert second.json_body == [{"goto_urls": [f"{GOTO}3"]}]  # only what is still missing
    assert [r.wait for r in rounds] == [0.0, 20.0]


def test_scrapedo_asks_its_link_endpoint_for_one_link_at_a_time(specs):
    provider = specs["scrapedo"].create({"SCRAPEDO_TOKEN": "secret-value"})
    serp = serp_of("https://a.example/", "/goto?url=CAES2", f"{GOTO}3")
    steps = provider.follow_up(make_task(), answer({"organic_results": []}), serp)
    failed = answer({"error": "resolve failed"}, status=502)
    rounds = drive(
        steps,
        [
            [answer({"url": "x", "destination": "https://b.example/", "credits_used": 0})],
            [failed],  # Google is not ready with this one: it waits for the next pass
            [answer({"url": "x", "destination": "https://c.example/", "credits_used": 0})],
        ],
    )
    assert [result.url for result in serp.organic][1:] == [
        "https://b.example/",
        "https://c.example/",
    ]
    assert all(len(r.requests) == 1 for r in rounds)
    first = rounds[0].requests[0]
    assert (first.method, first.url) == ("GET", "https://api.scrape.do/plugin/google/goto")
    # A relative redirect is sent whole: the endpoint refuses `/goto?url=...` as it is.
    assert first.params == {
        "token": "secret-value",
        "url": "https://www.google.com/goto?url=CAES2",
    }
    assert [r.wait for r in rounds] == [0.0, 0.0, 30.0]  # the second pass, half a minute on
    assert "secret-value" not in str(provider.loggable(first))


def test_cloro_asks_its_goto_endpoint_for_every_link_left_side_by_side(specs):
    provider = specs["cloro"].create({"CLORO_API_KEY": "secret-value"})
    results = [
        {
            "position": 1,
            "title": "Resolved",
            "link": "https://a.example/",
            "redirectLink": f"{GOTO}1",
        },
        {"position": 2, "title": "Empty", "link": "", "redirectLink": f"{GOTO}2"},
        {"position": 3, "title": "Missing", "redirectLink": f"{GOTO}3"},
        {"position": 4, "title": "Still Google's", "link": f"{GOTO}4", "redirectLink": f"{GOTO}4"},
        {"position": 5, "title": "Plain", "link": "https://e.example/"},
    ]
    search = answer({"success": True, "result": {"organicResults": results}})
    serp = provider.parse(search)
    assert [result.position for result in pending(serp)] == [2, 3, 4]
    steps = provider.follow_up(make_task(), search, serp)
    refused = answer({"success": False, "error": {"code": "RATE_LIMIT_EXCEEDED"}}, status=429)
    not_yet = answer({"success": False, "error": {"message": "goto did not answer"}}, status=502)
    rounds = drive(
        steps,
        [
            [answer({"url": "https://b.example/"}), not_yet, refused],
            [not_yet, answer({"url": "https://d.example/"})],
            [answer({"url": "https://c.example/"})],
        ],
    )
    assert [result.url for result in serp.organic] == [
        "https://a.example/",
        "https://b.example/",
        "https://c.example/",
        "https://d.example/",
        "https://e.example/",
    ]
    assert [len(r.requests) for r in rounds] == [3, 2, 1]  # only the links still left
    assert [r.wait for r in rounds] == [0.0, RETRY_AFTER_ERROR, RETRY_AFTER_ERROR]
    first = rounds[0].requests[0]
    assert (first.method, first.url) == ("POST", "https://api.cloro.dev/v1/monitor/google/goto")
    assert first.headers == {"Authorization": "Bearer secret-value"}
    assert [r.json_body for r in rounds[0].requests] == [{"url": f"{GOTO}{n}"} for n in (2, 3, 4)]
    assert "secret-value" not in str(provider.loggable(first))


def test_scrapingdog_follows_each_results_ready_made_call_when_it_is_due(specs):
    provider = specs["scrapingdog"].create({"SCRAPINGDOG_API_KEY": "secret-value"})
    call = "https://api.scrapingdog.com/google_goto?api_key=secret-value&url=LINK{n}&retry_at=1"
    items = [
        {"rank": 1, "title": "A", "link": "https://a.example/"},
        {"rank": 2, "title": "B", "link": f"{GOTO}2", "google_goto_link": call.format(n=2),
         "retry_after_seconds": 13},
        {"rank": 3, "title": "C", "link": f"{GOTO}3", "google_goto_link": call.format(n=3),
         "retry_after_seconds": 5},
        # A call that points anywhere but at the API's own endpoint is not followed.
        {"rank": 4, "title": "D", "link": f"{GOTO}4",
         "google_goto_link": "https://elsewhere.example/google_goto?url=x"},
    ]  # fmt: skip
    search = answer({"organic_results": items})
    serp = provider.parse(search)
    queued = {"will_resolve_in_seconds": 9, "next_link": "/goto?url=NEXT", "link_tried": "x"}
    steps = provider.follow_up(make_task(), search, serp)
    rounds = drive(
        steps,
        [
            [answer({"url": "https://c.example/", "link_tried": "x"})],
            [answer({"success": False, "message": "not ready", "remaining_seconds": 2})],
            [answer(queued)],
            [answer({"url": "https://b.example/", "link_tried": "x"})],
        ],
    )  # fmt: skip
    assert [result.url for result in serp.organic] == [
        "https://a.example/",
        "https://b.example/",
        "https://c.example/",
        f"{GOTO}4",
    ]
    urls = [r.requests[0].url for r in rounds]
    # In the order Google frees them: rank 3 first (5 s), then rank 2 (13 s).
    assert urls[:3] == [call.format(n=3), call.format(n=2), call.format(n=2)]
    assert urls[3] == (
        "https://api.scrapingdog.com/google_goto?api_key=secret-value&url=%2Fgoto%3Furl%3DNEXT"
    )
    assert [(r.not_before, r.wait) for r in rounds] == [
        (6.0, 0.0),
        (14.0, 0.0),
        (14.0, 3.0),  # asked too early: the seconds the answer names, and one more
        (14.0, 10.0),  # queued by Google: its next link, after the wait it names
    ]
    assert "secret-value" not in str(provider.loggable(rounds[0].requests[0]))


@pytest.mark.parametrize("provider_id", ["brightdata", "scrapingbee", "oxylabs", "serpapi"])
def test_a_provider_with_no_second_endpoint_has_no_follow_up(specs, provider_id):
    env = dict.fromkeys(specs[provider_id].config.auth.env, "secret-value")
    provider = specs[provider_id].create(env)
    assert provider.follow_up(make_task(), answer({}), serp_of(f"{GOTO}1")) is None


def test_what_each_provider_offers_for_the_links_is_declared(specs):
    offers = {pid: spec.config.capabilities.link_resolution for pid, spec in specs.items()}
    assert {pid for pid, offer in offers.items() if "endpoint" in offer} == {
        "scrapebeaver",
        "serper",
        "dataforseo",
        "scrapedo",
        "scrapingdog",
        "cloro",
    }
    assert offers["brightdata"] == "option"
    for pid in ("scrapingbee", "oxylabs", "serpapi", "decodo", "scraperapi"):
        assert offers[pid] == "none"


# --- one rule for every adapter: no count of its own, and an error is asked again ----------------


def _scrapebeaver(specs):
    provider = specs["scrapebeaver"].create({"SCRAPEBEAVER_API_KEY": "secret-value"})
    meta = {"id": "s-1", "resolve_status": "pending", "resolve_after": 0}
    serp = serp_of(f"{GOTO}1")
    steps = provider.follow_up(make_task(), answer({"search_metadata": meta}), serp)
    waiting = {"status": "pending", "retry_after": 3, "links": [{"link": f"{GOTO}1", "url": None}]}
    done = {"status": "complete", "retry_after": None}
    done["links"] = [{"link": f"{GOTO}1", "url": "https://a.example/"}]
    return serp, steps, answer(waiting), answer(done)


def _serper(specs):
    provider = specs["serper"].create({"SERPER_API_KEY": "secret-value"})
    page = {"organic": [{"position": 1, "title": "A", "link": f"{GOTO}1"}]}
    serp = provider.parse(answer(page))
    done = {"organic": [{"position": 1, "title": "A", "link": "https://a.example/"}]}
    steps = provider.follow_up(make_task(), answer(page), serp)
    return serp, steps, answer(page | {"retryAfter": 4}), answer(done)


def _scrapedo(specs):
    provider = specs["scrapedo"].create({"SCRAPEDO_TOKEN": "secret-value"})
    serp = serp_of(f"{GOTO}1")
    steps = provider.follow_up(make_task(), answer({"organic_results": []}), serp)
    return (
        serp,
        steps,
        answer({"error": "resolve failed"}, status=502),
        answer({"destination": "https://a.example/"}),
    )


def _scrapingdog(specs):
    provider = specs["scrapingdog"].create({"SCRAPINGDOG_API_KEY": "secret-value"})
    call = "https://api.scrapingdog.com/google_goto?api_key=secret-value&url=LINK1"
    item = {"rank": 1, "title": "A", "link": f"{GOTO}1", "google_goto_link": call}
    search = answer({"organic_results": [item | {"retry_after_seconds": 1}]})
    serp = provider.parse(search)
    steps = provider.follow_up(make_task(), search, serp)
    waiting = answer({"success": False, "message": "not ready", "remaining_seconds": 2})
    return serp, steps, waiting, answer({"url": "https://a.example/"})


def _dataforseo(specs):
    env = {"DATAFORSEO_LOGIN": "login-value", "DATAFORSEO_PASSWORD": "secret-value"}
    provider = specs["dataforseo"].create(env)
    serp = serp_of(f"{GOTO}1")
    steps = provider.follow_up(make_task(), answer({"tasks": [{}]}), serp)

    def converted(url: str | None) -> RawResponse:
        task = {"status_code": 20000, "result": [{"goto": f"{GOTO}1", "url": url}]}
        return answer({"status_code": 20000, "tasks": [task]})

    return serp, steps, converted(None), converted("https://a.example/")


def _cloro(specs):
    provider = specs["cloro"].create({"CLORO_API_KEY": "secret-value"})
    item = {"position": 1, "title": "A", "link": "", "redirectLink": f"{GOTO}1"}
    search = answer({"success": True, "result": {"organicResults": [item]}})
    serp = provider.parse(search)
    steps = provider.follow_up(make_task(), search, serp)
    error = {"code": "BAD_GATEWAY", "message": "goto did not answer a redirect"}
    waiting = answer({"success": False, "error": error}, status=502)
    return serp, steps, waiting, answer({"url": "https://a.example/"})


TWO_STEP = {
    "cloro": _cloro,
    "scrapebeaver": _scrapebeaver,
    "serper": _serper,
    "scrapedo": _scrapedo,
    "scrapingdog": _scrapingdog,
    "dataforseo": _dataforseo,
}


@pytest.mark.parametrize("provider_id", sorted(TWO_STEP))
def test_no_adapter_stops_asking_on_a_count_of_its_own(specs, provider_id):
    """A link that is not ready is asked for again for as long as the endpoint keeps
    saying so: 300 times here, far past any number an adapter once stopped at. Only the
    links, the endpoint's own "finished" or the run's time end a follow-up."""
    serp, steps, waiting, done = TWO_STEP[provider_id](specs)
    rounds = drive(steps, [[waiting]] * 300 + [[done]])
    assert len(rounds) == 301  # every "not ready" was followed by one more request
    assert pending(serp) == [] and serp.organic[0].url == "https://a.example/"
    assert all(r.wait >= 1 or r.not_before >= 1 for r in rounds[1:])  # and never at once


@pytest.mark.parametrize("provider_id", sorted(TWO_STEP))
@pytest.mark.parametrize("failure", ["status", "nothing"])
def test_an_error_answer_is_asked_again_by_every_adapter(specs, provider_id, failure):
    """A fault of the endpoint is no verdict on a link. Every adapter asks again, after a
    wait, and takes the address when it comes."""
    serp, steps, _, done = TWO_STEP[provider_id](specs)
    broken = (
        answer({"message": "internal error"}, status=500)
        if failure == "status"
        else RawResponse(error="timeout", error_detail="TimeoutError", total_ms=1.0)
    )
    rounds = drive(steps, [[broken], [broken], [done]])
    assert pending(serp) == [] and serp.organic[0].url == "https://a.example/"
    assert len(rounds) == 3
    assert all(r.wait >= RETRY_AFTER_ERROR for r in rounds[1:])
