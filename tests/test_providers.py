"""Every provider folder is held to the same contract. Nothing here names a provider:
adding a folder adds its tests."""

from __future__ import annotations

import base64
import json
import shutil

import pytest
from conftest import PROVIDERS_DIR, ROOT, make_task

from serp_bench.fixtures import (
    DUMMY_SECRET,
    check_fixture,
    dummy_env,
    fixtures_of,
    load_fixture,
)
from serp_bench.models import Device, RawResponse
from serp_bench.provider import (
    Provider,
    ProviderConfigError,
    discover,
    load_adapter_class,
    load_spec,
)
from serp_bench.validate import void_reason

SPECS = discover(PROVIDERS_DIR)
FIXTURES = [(spec, path) for spec in SPECS.values() for path in fixtures_of(spec)]


def test_discovery_finds_provider_folders_and_skips_the_template():
    assert {"mock", "scrapebeaver"} <= set(SPECS)
    assert not any(provider_id.startswith("_") for provider_id in SPECS)
    for spec in SPECS.values():
        assert issubclass(spec.adapter_class, Provider)
        assert spec.config.id == spec.folder.name


def test_the_template_is_a_valid_provider_folder():
    spec = load_spec(PROVIDERS_DIR / "_template")
    provider = spec.create(dummy_env(spec))
    request = provider.build_request(make_task())
    assert request.url.startswith("https://")


def test_a_new_folder_is_picked_up_without_touching_the_package(tmp_path):
    target = tmp_path / "providers" / "newcomer"
    shutil.copytree(PROVIDERS_DIR / "_template", target)
    config = target / "provider.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace("id: example ", "id: newcomer "), "utf-8"
    )
    specs = discover(tmp_path / "providers")
    assert list(specs) == ["newcomer"]
    assert specs["newcomer"].create({"EXAMPLE_API_KEY": "k"}).id == "newcomer"


def test_folder_and_id_must_match(tmp_path):
    target = tmp_path / "providers" / "other"
    shutil.copytree(PROVIDERS_DIR / "mock", target)
    with pytest.raises(ProviderConfigError, match="must match"):
        discover(tmp_path / "providers")


def test_an_adapter_must_define_exactly_one_provider(tmp_path):
    target = tmp_path / "providers" / "mock"
    shutil.copytree(PROVIDERS_DIR / "mock", target)
    adapter = target / "adapter.py"
    adapter.write_text(
        adapter.read_text(encoding="utf-8") + "\n\nclass Second(Mock):\n    pass\n", "utf-8"
    )
    with pytest.raises(ProviderConfigError, match="exactly one Provider subclass, found 2"):
        discover(tmp_path / "providers")


@pytest.mark.parametrize("spec", SPECS.values(), ids=list(SPECS))
def test_a_provider_with_a_key_ships_fixtures(spec):
    if not spec.config.auth.env:
        pytest.skip("offline provider")
    paths = fixtures_of(spec)
    assert paths, "at least one fixture"
    outcomes = {load_fixture(path).expect["outcome"] for path in paths}
    assert "delivered" in outcomes, "one fixture must be a delivered answer"
    assert len(outcomes) > 1, "and one must be something else"


@pytest.mark.parametrize(
    ("spec", "path"), FIXTURES, ids=[f"{s.config.id}/{p.name}" for s, p in FIXTURES]
)
def test_the_adapter_reads_its_fixture_as_expected(spec, path):
    fixture = load_fixture(path)
    assert fixture.source, "a fixture says where it comes from"
    assert check_fixture(spec.create(dummy_env(spec)), fixture) == []


@pytest.mark.parametrize("spec", SPECS.values(), ids=list(SPECS))
def test_requests_can_be_built_for_every_declared_capability(spec):
    provider = spec.create(dummy_env(spec))
    caps = spec.config.capabilities
    tasks = [make_task()]
    if caps.mobile is True:
        tasks.append(make_task(device=Device.mobile))
    if caps.pagination is True:
        tasks.append(make_task(page=2))
    if caps.city_location is True:
        tasks.append(make_task(location="Austin,Texas,United States"))
    for task in tasks:
        request = provider.build_request(task)
        assert request.method in ("GET", "POST")
        assert request.url.startswith(("https://", "http://"))


@pytest.mark.parametrize("spec", SPECS.values(), ids=list(SPECS))
def test_no_secret_survives_into_the_loggable_request(spec):
    provider = spec.create(dummy_env(spec))
    request = provider.build_request(make_task())
    sent = json.dumps(request.model_dump(), default=str)
    shown = json.dumps(provider.loggable(request), default=str)
    assert DUMMY_SECRET not in shown
    # A secret can travel encoded: HTTP Basic is base64 of login:password. Neither the
    # secret nor its encoded form may be shown.
    authorization = request.headers.get("Authorization", "")
    if authorization.startswith("Basic "):
        encoded = authorization.removeprefix("Basic ")
        sent += " " + base64.b64decode(encoded).decode()
        assert encoded not in shown
    if spec.config.auth.env:
        assert DUMMY_SECRET in sent, "the test must be able to see the secret it guards"
        assert "***" in shown


@pytest.mark.parametrize("spec", SPECS.values(), ids=list(SPECS))
def test_a_missing_key_is_reported_not_guessed(spec):
    provider = spec.create({})
    assert provider.missing_env == spec.config.auth.env


def test_a_variable_may_list_the_keys_of_several_accounts(specs):
    spec = specs["brightdata"]  # two variables: a key and a zone
    env = {"BRIGHTDATA_API_KEY": "key-one, key-two", "BRIGHTDATA_ZONE": "zone-one,zone-two"}
    provider = spec.create(env)
    assert (provider.accounts, provider.account, provider.env_problem) == (2, 0, None)
    assert (provider.secret("BRIGHTDATA_API_KEY"), provider.secret("BRIGHTDATA_ZONE")) == (
        "key-one",
        "zone-one",
    )
    # every request in flight may report the same account: only the first report moves on
    assert provider.next_account(after=0) is True
    assert provider.next_account(after=0) is False
    assert (provider.secret("BRIGHTDATA_API_KEY"), provider.secret("BRIGHTDATA_ZONE")) == (
        "key-two",
        "zone-two",
    )
    assert provider.next_account(after=1) is False  # the last account stays
    # the keys of every account are kept out of anything printed, not only the one in use
    assert provider.redact("key-one key-two zone-one zone-two") == "*** *** *** ***"


def test_one_key_is_one_account(specs):
    provider = specs["serper"].create({"SERPER_API_KEY": "only"})
    assert (provider.accounts, provider.env_problem) == (1, None)
    assert provider.next_account(after=0) is False and provider.secret("SERPER_API_KEY") == "only"


def test_variables_that_list_different_numbers_of_accounts_are_a_problem(specs):
    env = {"BRIGHTDATA_API_KEY": "key-one,key-two", "BRIGHTDATA_ZONE": "zone-one"}
    problem = specs["brightdata"].create(env).env_problem
    assert "BRIGHTDATA_API_KEY lists 2" in problem and "BRIGHTDATA_ZONE lists 1" in problem
    assert "key-one" not in problem and "zone-one" not in problem  # it names no value


def test_a_secret_that_was_not_declared_cannot_be_read(specs):
    provider = specs["scrapebeaver"].create({"SCRAPEBEAVER_API_KEY": "k", "OTHER": "x"})
    with pytest.raises(KeyError, match="not declared"):
        provider.secret("OTHER")


def test_the_base_url_can_be_overridden_from_the_environment(specs):
    env = {"SCRAPEBEAVER_API_KEY": "k", "SCRAPEBEAVER_BASE_URL": "http://127.0.0.1:9/"}
    provider = specs["scrapebeaver"].create(env)
    assert provider.build_request(make_task()).url == "http://127.0.0.1:9/v1/search/light"


def test_scrapebeaver_request_shape(specs):
    provider = specs["scrapebeaver"].create({"SCRAPEBEAVER_API_KEY": "k"})
    body = provider.build_request(make_task(country="gb", locale="en-GB")).json_body
    assert body == {
        "query": "coffee shops london",
        "country": "GB",
        "locale": "en-GB",
        "device": "desktop",
        "resolve_links": True,  # the links the page cannot give at once come from /v1/resolve
    }
    paged = provider.build_request(make_task(page=3, device=Device.mobile)).json_body
    assert (paged["start"], paged["device"]) == (20, "mobile")
    placed = provider.build_request(make_task(location="Austin,Texas,United States")).json_body
    # The example in the provider's documentation.
    assert placed["uule"] == "w+CAIQICIaQXVzdGluLFRleGFzLFVuaXRlZCBTdGF0ZXM"


def test_the_shipped_tree_has_no_stray_provider_files():
    for folder in PROVIDERS_DIR.iterdir():
        if folder.name == "_examples":  # contracts only: one <id>.yaml each, no adapter
            assert all(path.suffix == ".yaml" for path in folder.iterdir()), folder
            continue
        if folder.is_dir() and not folder.name.startswith("."):
            assert (folder / "provider.yaml").is_file(), folder
            assert (folder / "adapter.py").is_file(), folder
    assert (ROOT / "providers" / "README.md").is_file()


# --- an adapter is a translator: it measures nothing ----------------------------------------

ADAPTER_METHODS = {
    "build_request",
    "parse",
    "classify_error",
    "own_fault",
    "billed_units",
    "follow_up",
}
MEASURING_MODULES = ("runner", "validate", "stats", "report", "metrics", "pricing", "records")


def _adapter_folders():
    return [
        folder
        for folder in sorted(PROVIDERS_DIR.iterdir())
        if folder.is_dir() and (folder / "adapter.py").is_file()
    ]


@pytest.mark.parametrize("folder", _adapter_folders(), ids=lambda folder: folder.name)
def test_an_adapter_overrides_only_the_translation_methods(folder):
    """Every number is computed by shared code. An adapter that overrode `supports`,
    `redact` or anything else of the base class could tilt the result for one provider."""
    cls = load_adapter_class(folder, folder.name.lstrip("_"))
    own = {
        name
        for name, value in vars(cls).items()
        if callable(value) and not name.startswith("_") and hasattr(Provider, name)
    }
    allowed = ADAPTER_METHODS | ({"transport"} if folder.name == "mock" else set())
    assert own <= allowed, f"{folder.name} overrides {sorted(own - allowed)}"


@pytest.mark.parametrize("folder", _adapter_folders(), ids=lambda folder: folder.name)
def test_an_adapter_does_not_import_the_code_that_measures(folder):
    source = (folder / "adapter.py").read_text(encoding="utf-8")
    for module in MEASURING_MODULES:
        assert f"serp_bench.{module}" not in source, f"{folder.name} imports serp_bench.{module}"
        assert f"from serp_bench import {module}" not in source
    for clock in ("import time", "from time", "perf_counter", "monotonic"):
        assert clock not in source, f"{folder.name} reads a clock: {clock}"


def test_an_adapter_can_void_a_request_only_for_our_own_key_or_credit(specs):
    class Generous(type(specs["mock"].create({}))):
        def own_fault(self, raw):
            return "provider_was_having_a_bad_day"

    provider = Generous(specs["mock"].config, {})
    raw = RawResponse(status=500, headers={}, body=b"{}", ttfb_ms=1.0, total_ms=1.0)
    assert void_reason(provider, raw) is None


def test_decodo_builds_the_documented_request(specs):
    provider = specs["decodo"].create({"DECODO_API_KEY": "secret-value"})
    request = provider.build_request(make_task(country="gb", locale="en-GB"))
    assert (request.method, request.url) == ("POST", "https://data.decodo.com/v1/search")
    assert request.headers["Authorization"] == "Bearer secret-value"
    assert request.json_body == {"query": "coffee shops london", "geo": "GB", "locale": "en-GB"}
    paged = provider.build_request(make_task(page=3)).json_body
    assert paged["page"] == 3
    placed = provider.build_request(make_task(location="Austin,Texas,United States")).json_body
    assert placed["uule"] == "w+CAIQICIaQXVzdGluLFRleGFzLFVuaXRlZCBTdGF0ZXM"
    # The endpoint has no device parameter: a phone search is not sent to it at all.
    assert not provider.supports(make_task(device=Device.mobile))
    assert "secret-value" not in str(provider.loggable(request))


def test_a_recorded_decodo_page_has_one_unresolved_link(specs):
    """The live response of 2026-11-12: nine results, of which the fifth is Google's own
    /goto redirect. The page is delivered (step 1) and not resolved (step 2)."""
    from serp_bench.fixtures import load_fixture
    from serp_bench.validate import result_refs

    fixture = load_fixture(PROVIDERS_DIR / "decodo" / "fixtures" / "success.json")
    provider = specs["decodo"].create({"DECODO_API_KEY": "k"})
    refs = result_refs(provider.parse(fixture.raw))
    assert len(refs) == 9
    assert [ref.pos for ref in refs if ref.wrapper] == [5]
    assert all(ref.well_formed for ref in refs)


def test_scrapingbee_builds_the_documented_request(specs):
    provider = specs["scrapingbee"].create({"SCRAPINGBEE_API_KEY": "secret-value"})
    request = provider.build_request(make_task(country="GB", locale="en-GB"))
    assert (request.method, request.url) == ("GET", "https://app.scrapingbee.com/api/v1/google")
    # The key travels in a header, never in the address, where it could end up in a log.
    assert request.headers["Authorization"] == "Bearer secret-value"
    assert "secret-value" not in request.url and "api_key" not in request.params
    assert request.params == {
        "search": "coffee shops london",
        "country_code": "gb",
        "device": "desktop",
        "extra_params": "locale=en-GB",
    }
    paged = provider.build_request(make_task(page=2, device=Device.mobile)).params
    assert (paged["page"], paged["device"]) == ("2", "mobile")
    assert "secret-value" not in str(provider.loggable(request))


def test_scrapingbee_reads_the_charge_and_the_query_it_used(specs):
    from serp_bench.fixtures import load_fixture

    fixture = load_fixture(PROVIDERS_DIR / "scrapingbee" / "fixtures" / "success.json")
    provider = specs["scrapingbee"].create({"SCRAPINGBEE_API_KEY": "k"})
    assert provider.billed_units(fixture.raw) == 10.0
    echo = provider.parse(fixture.raw).echo
    # The response names neither; both are read from the Google address it reports.
    assert (echo.query, echo.country, echo.locale) == ("best running shoes", "us", "en")


def test_scrapingbee_passes_on_the_request_id_and_the_substitution_flag(specs):
    from serp_bench.fixtures import load_fixture

    provider = specs["scrapingbee"].create({"SCRAPINGBEE_API_KEY": "k"})
    folder = PROVIDERS_DIR / "scrapingbee" / "fixtures"
    ordinary = provider.parse(load_fixture(folder / "success.json").raw)
    assert ordinary.provider_request_id == "00000000-0000-4000-8000-000000000001"
    assert ordinary.substituted is False
    # Google found nothing for the phrase and showed something else: the provider says so.
    assert provider.parse(load_fixture(folder / "substituted_results.json").raw).substituted is True


def test_scrapingdog_builds_the_documented_request(specs):
    provider = specs["scrapingdog"].create({"SCRAPINGDOG_API_KEY": "secret-value"})
    request = provider.build_request(make_task(country="GB", locale="en-GB"))
    assert (request.method, request.url) == ("GET", "https://api.scrapingdog.com/google")
    assert request.params == {
        "api_key": "secret-value",
        "query": "coffee shops london",
        "country": "gb",
        "language": "en",
        "page": "0",  # the first page is 0
        "advance_search": "false",
    }
    paged = provider.build_request(make_task(page=3, device=Device.mobile)).params
    assert (paged["page"], paged["mob_search"]) == ("2", "true")
    placed = provider.build_request(make_task(location="Austin,Texas,United States")).params
    assert placed["uule"] == "w+CAIQICIaQXVzdGluLFRleGFzLFVuaXRlZCBTdGF0ZXM"
    # The key has to travel in the address here, so what is logged must not carry it.
    assert "secret-value" not in str(provider.loggable(request))


def test_scrapingdog_reads_googles_note_about_the_result_set(specs):
    from serp_bench.fixtures import load_fixture

    provider = specs["scrapingdog"].create({"SCRAPINGDOG_API_KEY": "k"})
    folder = PROVIDERS_DIR / "scrapingdog" / "fixtures"
    ordinary = provider.parse(load_fixture(folder / "success.json").raw)
    assert ordinary.substituted is False
    # The live response reports no Google address, so it does not say which query it used.
    assert ordinary.echo.query is None
    assert provider.parse(load_fixture(folder / "substituted_results.json").raw).substituted is True


def test_a_recorded_scrapingdog_page_has_one_unresolved_link(specs):
    """The live response of 2026-11-12: nine results, of which the second is Google's own
    /url redirect. The page is delivered (step 1) and not resolved (step 2)."""
    from serp_bench.fixtures import load_fixture
    from serp_bench.validate import result_refs

    fixture = load_fixture(PROVIDERS_DIR / "scrapingdog" / "fixtures" / "success.json")
    provider = specs["scrapingdog"].create({"SCRAPINGDOG_API_KEY": "k"})
    refs = result_refs(provider.parse(fixture.raw))
    assert len(refs) == 9
    assert [ref.pos for ref in refs if ref.wrapper] == [2]


def test_brightdata_builds_the_documented_request(specs):
    env = {"BRIGHTDATA_API_KEY": "secret-value", "BRIGHTDATA_ZONE": "zone-name"}
    provider = specs["brightdata"].create(env)
    request = provider.build_request(make_task(country="GB", locale="en-GB"))
    assert (request.method, request.url) == ("POST", "https://api.brightdata.com/request")
    assert request.headers["Authorization"] == "Bearer secret-value"
    # The search itself is a Google address, with the query first and parsed JSON asked for.
    assert request.json_body == {
        "zone": "zone-name",
        "url": "https://www.google.com/search?q=coffee+shops+london&gl=gb&hl=en&brd_json=1",
        "format": "raw",
        # Every result's address instead of Google's redirect, not only the first two.
        "headers": {"x-unblock-resolve-links": "all"},
    }
    phone = provider.build_request(make_task(device=Device.mobile)).json_body["url"]
    assert phone.endswith("&brd_json=1&brd_mobile=1")
    third = provider.build_request(make_task(page=3)).json_body["url"]
    assert third.endswith("&start=20")
    placed = provider.build_request(make_task(location="Austin,Texas,United States"))
    assert placed.json_body["url"].endswith("&uule=Austin%2CTexas%2CUnited+States")
    # Neither the key nor the zone of the account can end up in a log.
    logged = str(provider.loggable(request))
    assert "secret-value" not in logged and "zone-name" not in logged


def test_brightdata_reads_what_was_billed_from_the_debug_header(specs):
    env = {"BRIGHTDATA_API_KEY": "k", "BRIGHTDATA_ZONE": "z"}
    provider = specs["brightdata"].create(env)

    def answer(**headers):
        return RawResponse(status=200, headers=headers, body=b"{}", ttfb_ms=1.0, total_ms=1.0)

    assert provider.billed_units(answer(**{"X-Brd-Debug": "req_id=1; billed=true"})) == 1.0
    assert provider.billed_units(answer(**{"x-brd-debug": "billed=false"})) == 0.0
    assert provider.billed_units(answer()) is None


def test_serper_builds_its_request(specs):
    provider = specs["serper"].create({"SERPER_API_KEY": "secret-value"})
    request = provider.build_request(make_task(country="GB", locale="en-GB"))
    assert (request.method, request.url) == ("POST", "https://google.serper.dev/search")
    # The key travels in a header, never in the address or the body.
    assert request.headers["X-API-KEY"] == "secret-value"
    assert request.json_body == {
        "q": "coffee shops london",
        "gl": "gb",
        "hl": "en",
        "resolveLinks": True,
    }
    assert provider.build_request(make_task(page=3)).json_body["page"] == 3
    placed = provider.build_request(make_task(location="Austin,Texas,United States")).json_body
    assert placed["location"] == "Austin,Texas,United States"
    assert "secret-value" not in str(provider.loggable(request))


def test_oxylabs_builds_the_documented_request(specs):
    provider = specs["oxylabs"].create({"OXYLABS_API_KEY": "secret-value"})
    request = provider.build_request(make_task(country="GB", locale="en-GB"))
    assert (request.method, request.url) == (
        "POST",
        "https://webapi.oxylabs.io/v1/scrape/google/search",
    )
    assert request.headers["Authorization"] == "Bearer secret-value"
    assert request.json_body == {
        "query": "coffee shops london",
        "location": "GB",
        "locale": "en_GB",
        "output": ["json"],
    }
    assert provider.build_request(make_task(device=Device.mobile)).json_body["device"] == "mobile"
    assert provider.build_request(make_task(page=3)).json_body["start_page"] == 3
    # The endpoint takes a country only: a search for a city is not sent to it at all.
    assert not provider.supports(make_task(location="Austin,Texas,United States"))
    assert "secret-value" not in str(provider.loggable(request))


def test_dataforseo_builds_the_documented_request(specs):
    env = {"DATAFORSEO_LOGIN": "login-value", "DATAFORSEO_PASSWORD": "secret-value"}
    provider = specs["dataforseo"].create(env)
    request = provider.build_request(make_task(country="GB", locale="en-GB"))
    assert (request.method, request.url) == (
        "POST",
        "https://api.dataforseo.com/v3/serp/google/organic/live/regular",
    )
    # HTTP Basic of login:password; one task in the array.
    assert request.headers["Authorization"] == "Basic bG9naW4tdmFsdWU6c2VjcmV0LXZhbHVl"
    assert request.json_body == [
        {
            "keyword": "coffee shops london",
            "language_code": "en",
            "location_code": 2826,
            "resolve_goto_urls": True,  # the addresses behind Google's redirects, in the search
        }
    ]
    phone = provider.build_request(make_task(device=Device.mobile)).json_body[0]
    assert phone["device"] == "mobile"
    # A later page is asked for through the depth: the first three pages for page 3.
    assert provider.build_request(make_task(page=3)).json_body[0]["depth"] == 30
    placed = provider.build_request(make_task(location="Austin,Texas,United States"))
    assert placed.json_body[0]["location_name"] == "Austin,Texas,United States"
    assert "location_code" not in placed.json_body[0]
    logged = str(provider.loggable(request))
    assert "secret-value" not in logged and "bG9naW4tdmFsdWU6c2VjcmV0LXZhbHVl" not in logged


def test_dataforseo_keeps_only_the_page_that_was_asked_for(specs):
    """Depth 20 returns pages 1 and 2 together; a task for page 2 is its second page."""
    env = {"DATAFORSEO_LOGIN": "l", "DATAFORSEO_PASSWORD": "p"}
    provider = specs["dataforseo"].create(env)
    items = [
        {
            "type": "organic",
            "rank_group": n,
            "page": 1 if n <= 10 else 2,
            "url": f"https://site{n}.example/",
            "title": f"Result {n}",
        }
        for n in range(1, 21)
    ] + [{"type": "paid", "rank_group": 1, "page": 2, "url": "https://ad.example/", "title": "Ad"}]
    body = {
        "status_code": 20000,
        "tasks": [{
            "id": "t", "status_code": 20000, "cost": 0.004, "data": {"depth": 20},
            "result": [{"keyword": "q", "location_code": 2840, "language_code": "en",
                        "spell": {"keyword": "other", "type": "showing_results_for"},
                        "items": items}],
        }],
    }  # fmt: skip
    answer = RawResponse(
        status=200, headers={}, body=json.dumps(body).encode(), ttfb_ms=1.0, total_ms=1.0
    )
    serp = provider.parse(answer)
    assert [r.position for r in serp.organic] == list(range(11, 21))
    assert serp.substituted is True and serp.echo.country == "US"
    assert provider.billed_units(answer) == 0.004


def test_scrapedo_builds_the_documented_request(specs):
    provider = specs["scrapedo"].create({"SCRAPEDO_TOKEN": "secret-value"})
    request = provider.build_request(make_task(country="GB", locale="en-GB"))
    assert (request.method, request.url) == ("GET", "https://api.scrape.do/plugin/google/search")
    assert request.params == {
        "token": "secret-value",
        "q": "coffee shops london",
        "gl": "gb",
        "hl": "en",
        "cache": "false",  # a fresh search, not a remembered one
        # The links stay as Google gave them: each goes to the link endpoint afterwards,
        # which refuses a link the search has already tried.
        "resolveGoto": "false",
    }
    paged = provider.build_request(make_task(page=3, device=Device.mobile)).params
    assert (paged["start"], paged["device"]) == ("20", "mobile")
    placed = provider.build_request(make_task(location="Austin,Texas,United States")).params
    assert placed["location"] == "Austin,Texas,United States"
    # The token is in the address, so the address is never logged as it is.
    assert "secret-value" not in str(provider.loggable(request))


def test_scraperapi_builds_the_documented_request(specs):
    provider = specs["scraperapi"].create({"SCRAPERAPI_API_KEY": "secret-value"})
    request = provider.build_request(make_task(country="GB", locale="en-GB"))
    assert (request.method, request.url) == (
        "GET",
        "https://api.scraperapi.com/structured/google/search",
    )
    assert request.params == {
        "api_key": "secret-value",
        "query": "coffee shops london",
        "gl": "gb",  # Google's own country; `country_code` is left unset
        "hl": "en",
    }
    assert provider.build_request(make_task(page=3)).params["start"] == "20"
    placed = provider.build_request(make_task(location="Austin,Texas,United States")).params
    assert placed["uule"].startswith("w+CAIQICI")
    # No device parameter is documented, so a mobile search is not asked of it at all.
    assert not provider.supports(make_task(device=Device.mobile))
    assert "secret-value" not in str(provider.loggable(request))


def test_serpapi_builds_the_documented_request(specs):
    provider = specs["serpapi"].create({"SERPAPI_API_KEY": "secret-value"})
    request = provider.build_request(make_task(country="GB", locale="en-GB"))
    assert (request.method, request.url) == ("GET", "https://serpapi.com/search")
    assert request.params == {
        "api_key": "secret-value",
        "engine": "google",
        "q": "coffee shops london",
        "gl": "gb",
        "hl": "en",
        "no_cache": "true",  # a fresh search, not a remembered one
    }
    paged = provider.build_request(make_task(page=2, device=Device.mobile)).params
    assert (paged["start"], paged["device"]) == ("10", "mobile")
    placed = provider.build_request(make_task(location="Austin,Texas,United States")).params
    assert placed["location"] == "Austin,Texas,United States"
    assert "secret-value" not in str(provider.loggable(request))


def test_cloro_builds_the_documented_request(specs):
    provider = specs["cloro"].create({"CLORO_API_KEY": "secret-value"})
    request = provider.build_request(make_task(locale="en-GB"))
    assert (request.method, request.url) == ("POST", "https://api.cloro.dev/v1/monitor/google")
    assert request.headers == {"Authorization": "Bearer secret-value"}
    assert request.json_body == {"query": "coffee shops london", "country": "GB", "hl": "en"}
    place = "Austin,Texas,United States"
    placed = provider.build_request(make_task(location=place, device=Device.mobile)).json_body
    assert (placed["location"], placed["device"]) == (place, "mobile")
    assert "secret-value" not in str(provider.loggable(request))


def test_cloro_asks_for_one_later_page_as_a_google_address(specs):
    """The standard request has `pages`, which returns pages 1 to N together. One later page
    on its own is documented for a Google address with `start`, which then owns the query,
    the country and the language."""
    provider = specs["cloro"].create({"CLORO_API_KEY": "secret-value"})
    body = provider.build_request(make_task(page=3, device=Device.mobile)).json_body
    assert set(body) == {"url", "device"}
    assert body["url"] == "https://www.google.com/search?q=coffee+shops+london&gl=gb&hl=en&start=20"
    placed = provider.build_request(make_task(page=2, location="Austin,Texas,United States"))
    assert "uule=" in placed.json_body["url"] and "location" not in placed.json_body


def test_cloro_gives_googles_own_link_where_the_destination_was_not_resolved(specs):
    provider = specs["cloro"].create({"CLORO_API_KEY": "secret-value"})
    redirect = "https://www.google.com/goto?url=CAESaAHrOzAV"
    results = [
        {
            "position": 1,
            "title": "Resolved",
            "link": "https://a.example/page",
            "redirectLink": redirect,
        },
        {"position": 2, "title": "Not resolved", "link": "", "redirectLink": redirect},
        {"position": 3, "title": "Plain", "link": "https://b.example/"},
    ]
    body = {"success": True, "result": {"organicResults": results}}
    serp = provider.parse(RawResponse(status=200, body=json.dumps(body).encode()))
    assert [r.url for r in serp.organic] == [
        "https://a.example/page",
        redirect,
        "https://b.example/",
    ]
    assert serp.ai_overview is None  # a paid add-on, not asked for


# --- features: the past week, and a place ------------------------------------------------------

AUSTIN = "Austin,Texas,United States"
# Where each provider's own past-week parameter goes, and what it is, as its documentation
# names it. Decodo documents none for the endpoint that is measured.
PAST_WEEK = {
    "brightdata": ("json_body", "url", "tbs=qdr%3Aw"),
    "cloro": ("json_body", "url", "tbs=qdr%3Aw"),
    "dataforseo": ("json_body", "search_param", "&tbs=qdr:w"),
    "oxylabs": ("json_body", "tbs", "qdr:w"),
    "scrapebeaver": ("json_body", "time_range", "week"),
    "scrapedo": ("params", "time_period", "last_week"),
    "scraperapi": ("params", "tbs", "w"),
    "scrapingbee": ("params", "date_range", "past_week"),
    "scrapingdog": ("params", "tbs", "qdr:w"),
    "serpapi": ("params", "tbs", "qdr:w"),
    "serper": ("json_body", "tbs", "qdr:w"),
}


def _keyed(spec):
    return spec.create({name: f"secret-{name}" for name in spec.config.auth.env})


@pytest.mark.parametrize("provider_id", sorted(PAST_WEEK))
def test_a_search_for_the_past_week_carries_the_providers_own_parameter(specs, provider_id):
    place, key, value = PAST_WEEK[provider_id]
    provider = _keyed(specs[provider_id])
    assert provider.config.capabilities.time_filter is True

    def sent(task):
        holder = getattr(provider.build_request(task), place)
        holder = holder[0] if isinstance(holder, list) else holder
        return holder.get(key)

    filtered, plain = sent(make_task(time_range="week")), sent(make_task())
    if provider_id in ("brightdata", "cloro"):  # the parameter goes inside Google's own address
        assert value in filtered and value not in (plain or "")
    else:
        assert filtered == value and plain is None


def test_a_provider_that_offers_no_time_filter_is_not_asked_for_one(specs):
    decodo = _keyed(specs["decodo"])
    assert decodo.config.capabilities.time_filter is False
    assert not decodo.supports(make_task(time_range="week"))
    assert decodo.supports(make_task())
    assert all(
        _keyed(specs[provider_id]).supports(make_task(time_range="week"))
        for provider_id in PAST_WEEK
    )


def test_scrapingbee_takes_a_place_as_a_point_and_a_radius(specs):
    provider = _keyed(specs["scrapingbee"])
    assert provider.config.capabilities.city_location is True
    placed = make_task(location=AUSTIN, coordinates=(30.2672, -97.7431))
    params = provider.build_request(placed).params
    assert (params["latitude"], params["longitude"], params["radius"]) == (
        "30.2672",
        "-97.7431",
        "20000",
    )
    assert provider.supports(placed)
    # the name alone cannot be asked for here, so such a task is not sent
    assert not provider.supports(make_task(location=AUSTIN))
    assert "latitude" not in provider.build_request(make_task()).params


def test_only_a_provider_that_takes_coordinates_needs_them(specs):
    """The rule is in the shared code and switched on by the provider's configuration:
    an adapter does not decide what it is sent."""
    named_only = make_task(location=AUSTIN)
    for provider_id in ("scrapebeaver", "serpapi", "serper", "brightdata"):
        assert _keyed(specs[provider_id]).supports(named_only), provider_id
    assert not _keyed(specs["oxylabs"]).supports(named_only)  # declares no city at all


def test_a_day_of_an_earlier_methodology_is_sent_that_methodology_s_request(specs):
    """Before 0.3 no provider was asked to resolve links beyond what it did by itself, apart
    from Scrape.do's option. A run of such a day (`two_step` off) sends exactly that."""
    sent = {}
    for name in ("scrapebeaver", "serper", "dataforseo", "scrapedo", "brightdata"):
        provider = _keyed(specs[name])
        provider.two_step = False
        request = provider.build_request(make_task())
        sent[name] = request.json_body if request.json_body is not None else request.params
    assert "resolve_links" not in sent["scrapebeaver"]
    assert "resolveLinks" not in sent["serper"]
    assert "resolve_goto_urls" not in sent["dataforseo"][0]
    assert sent["scrapedo"]["resolveGoto"] == "true"
    assert "headers" not in sent["brightdata"]
