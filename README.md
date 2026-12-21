# serp-bench

A reproducible comparison of Google SERP APIs: the same searches, sent to every provider
within the same three minutes, timed the same way, with every request kept on record so
that any number can be recomputed by anyone.

**Who runs it.** This comparison is run by [ScrapeBeaver](https://scrapebeaver.com), which
is one of the providers measured. It is a reproducible comparison, not an independent
benchmark, and it does not call itself one. What it offers instead of independence is
openness: the code, the configuration, the queries and the per-request records are all
here, the rules are mechanical, and a provider can correct its own adapter by pull
request (see [Right of reply](#right-of-reply)).

## Status

This is an early version. It is honest about what it does and does not measure yet.

Measured today:

- **Delivery**: did a usable answer come back on the first attempt (step 1, below).
- **Latency**: how long it took, and what share of requests were answered within 5, 10
  and 30 seconds.
- **Resolved links**: what share of the result links point at the destination, not at a
  Google redirect (step 2). Pages where every link does are counted next to it.
- **Declared prices**: what a provider's own pricing page says a request costs, as a
  machine-readable contract with sources and dates.
- **Poisoned results**: pages that are not Google's real results for the query (step 3,
  below). For now a page is judged by whether it matches the other providers' pages of the
  same minute; the history check that confirms a mismatch needs several days of runs.
- **AI Overview**: how often the answer to an ordinary search carries the text of Google's
  AI Overview, on the searches that had one. Counted apart from the three steps: see
  "AI Overview" below.

Specified, not built yet:

- usable answers (passed all three steps) as the headline figure: it waits for step 3 to
  have a history behind it and a manual audit of the detector;
- statistics across runs: cluster-aware intervals, paired comparisons;
- the published data set.

Until those exist there are no results here, and nothing in this repository ranks anyone.

## How a run works

1. **The plan.** `bench.yaml` says which providers are measured, when, and how many
   requests of each kind. The planner turns a date and a run number into an ordered list
   of tasks. It is deterministic: the same inputs give the same list on any machine.
2. **A warm-up.** Each provider gets one request first, so that measured requests can
   reuse an open connection. It is recorded and never counted.
3. **A fixed timetable, one provider after another.** Every task has its place in the
   timetable, a tick, and ticks are 15 seconds apart. The providers stand in an order
   drawn anew for every run, from the date and the run number alone. The task of tick *n*
   is sent to the provider in place *k* at *t0 + (n + k) × interval*. So each provider
   receives one task every 15 seconds, a task has reached all eleven within two and a half
   minutes, no two providers ask Google for the same search in the same second, and over
   the runs no provider is always first. Earlier answers are not waited for: a slow
   provider does not slow the timetable down, so its slow period is measured in full
   instead of being quietly skipped. How late each request left compared with the
   timetable is recorded, and so is the provider's place in the order. (Until 2026-11-25
   every provider received a task at the same instant.)
4. **Pages in order, repeats on time.** One core search of the run is turned page by page:
   pages 2 to 5 follow its first page in order, 315 seconds apart (75 until 2026-12-14), so
   the next page is never asked for while the one before may still be on its way. Five searches of the run are
   asked again from the same provider exactly five minutes after the first time (see
   [Repeatability](#repeatability)). After the last task, a first page of the main table
   that matched no other provider's page is asked for once more from the same provider (a
   control repeat, step 3). It is recorded and never counted, and it cannot slow a
   measured request down because it is sent after them.
5. **One attempt.** No retries, no redirects followed. What a single call returns is what
   is measured; a provider's own retries inside that call are part of its answer.
6. **One clock.** The runner times every provider the same way: from sending the request
   to the response headers, and to the last byte of the body. The time limit is 300
   seconds (60 until 2026-12-14).
7. **Then the links, on a clock of their own.** Where a delivered page still has links
   that point at Google's own redirect (`/goto?url=...`) and the provider offers something
   for them (a second endpoint, or the same answer asked for again once Google has let go
   of the links), the runner asks for it right away, as the provider documents it, for at
   most 300 seconds. The adapter says what to ask and reads the answers; the runner sends
   and times them. The search's outcome and its time stay the search's own: the follow-up
   is recorded beside them (`resolve_ms`, `resolve_requests`, and the page as the search
   returned it in `results_search`). A provider that offers nothing gets no follow-up, and
   a page with nothing left to resolve needs none. Since 2026-12-15.

   A follow-up ends in three ways only, and they are the same for every provider: every
   link has its address; the provider's endpoint says it has finished, where it says such
   a thing; or the 300 seconds are up. No adapter stops asking on a count of its own, and
   an answer that is no verdict on a link (nothing came back, a status other than 200,
   "not ready yet") is asked again: after the wait the endpoint names, or five seconds
   later. Until 2026-12-21 each adapter had a count: ScrapeBeaver's stopped after 20
   polls, about a minute, which left the last one to three links of a page with ten
   links on Google unresolved; Serper's after 6 requests, DataForSEO's after 4,
   Scrapingdog's gave a link up at its first error. Those pages stay in the records as
   they were measured.
8. **A record per request.** One line of JSON per (task, provider), written as the run
   goes. Everything reported is computed from those lines.

### Void: our problems are not a provider's failures

A request is **void** when the problem is ours: our key is invalid or out of credit
(HTTP 401, 402, 403, or the provider's own way of saying so), the provider does not offer
what the task needs, too many of our own requests to it were still in flight, or the run
was aborted. Void requests are counted, shown in the report, and left out of every share.
The rule is mechanical and lives in one function (`validate.void_reason`); a run excludes
nothing by hand.

When a run did not recognise such an answer, the requests are in the records as failures
of the provider. They are put right with a **correction**: an entry under `corrections`
in [`bench.yaml`](bench.yaml) that names the provider, the stretch of time, the HTTP
status the requests came back with, and what happened. The stored records are not
rewritten; the figures read the named requests as void from then on. Every correction is
a public commit, and the list in that file is all of them.

## AI Overview

Whether a provider's answer to an ordinary search carries Google's AI Overview. It is not
one of the three steps and does not make an answer usable or not.

- **What is asked.** Nothing more than the search itself: the same request as every other
  measurement, with the provider's default settings. Several providers return the overview
  through a second request, an option or another product, often at a price
  (`capabilities.ai_overview_more` in each `provider.yaml`); that path is not sent, so the
  figure says what a customer gets for the price of one search.
- **What counts.** The overview's own text. An adapter only points at the block; the
  shared code (`src/serp_bench/ai_overview.py`) counts its characters and leaves out the
  list of sources, addresses, tokens and ids. Less than 200 characters is a first line or
  a token, not the overview.
- **Which searches.** Google shows an overview for some searches and not for others, and
  one answer cannot tell which. A search is taken to have had one when at least two
  providers returned its text for the same task of the same run.
- **The figure.** Answers that carried the text ÷ this provider's delivered answers to
  those searches. The median length of the text is in the summary next to it
  (`ai_overview_chars`).
- **The price.** The pricing page shows what a search with an overview costs next to a
  plain one where the provider's documentation prices it, and says "not stated" where it
  does not.

## Changes to how numbers are computed

A change is listed here with its date. Nothing in the records changes with any of them:
every figure, before and after, is computed from the same record files, so both can be
recomputed by anyone.

- **2026-11-15. Resolved URLs is the share of links, not of pages.** It was the share of
  successful pages where every result link was resolved, so one missing address counted
  the whole page as lost. It is now the share of result links that are resolved. The
  share of whole pages is still computed (`resolved_pages` in the summary) and still
  decides which pages go on to step 3.
- **2026-11-15. A core list and a wide list that rotates.** Until now one list of eighty
  searches was sent in full every day. Forty of them are now the core, sent every day;
  the other forty and 120 new ones are the wide list, a quarter of which is sent each
  day. The daily volume is the same, 96 a day per provider. Figures before and after are
  over different searches: the core is the part that is comparable throughout.
- **2026-11-15. AI Overview is recorded.** Records written before this release have no
  `ai_overview` field, so the figure starts with the first run after it.
- **2026-11-15. The 95th and 99th percentiles are shown from 50 answers** (they needed
  100 and 500). They appear sooner and are rougher at first: at 50 answers the 95th
  percentile rests on the three slowest ones.
- **2026-11-23. Step 3: a short page gets no verdict, and the agreeing group needs three
  providers.** Two rules of the poisoned-results check changed, and every verdict since
  the first run was computed again from the same records.
  *Short pages.* Two pages agree when they share half of the sites of the shorter one. On
  a page with five sites that is three, and real pages of a weather or a loan search share
  two of five often enough to be called poisoned by chance: 69 of the 234 pages called
  poisoned so far had fewer than seven sites. A page with fewer than seven sites now gets
  no verdict in either direction. Leaving out only the short poisoned pages would have
  lowered the figure of whoever returns short pages, so the short clean ones are left out
  with them.
  *Three providers.* The group taken for the real page was the largest set of agreeing
  pages from at least two providers. Two providers that share a quirk agree with each
  other as well, so it now takes three. 24 of 680 searches had a group of two.
  What it did to the figure over the 34 runs up to 2026-11-22 (poisoned pages out of the
  fully resolved pages that got a verdict; providers without enough resolved links have no
  figure before or after):

  | Provider | Before | After |
  |---|---|---|
  | ScrapeBeaver | 0.8% (5 of 639) | 0.2% (1 of 531) |
  | Oxylabs | 0.4% (2 of 532) | 0.2% (1 of 438) |
  | ScrapingBee | 1.0% (6 of 607) | 0.9% (5 of 549) |
  | Serper | 1.5% (10 of 658) | 1.2% (7 of 605) |
  | Decodo | 2.8% (2 of 71) | 2.9% (2 of 68) |
  | SerpApi | 56.3% (67 of 119) | 53.1% (52 of 98) |
  | Scrape.do | 80.6% (129 of 160) | 79.5% (93 of 117) |

  The price is fewer verdicts: between a tenth and a third of a provider's fully resolved
  pages are now unjudged, most of them for being short. ScrapeBeaver, which runs this
  benchmark, gains the most in relative terms from the first rule; the table is here so
  that the change can be weighed.

- **2026-11-26. Methodology 0.2: three runs a day, one provider after another, repeats and
  features.** The configuration of every day up to 2026-11-25 is kept as `bench-0.1.yaml`,
  and `bench.yaml` names it as its `previous`, so those days can still be planned and
  recomputed as they were. From 00:00 UTC of 2026-11-26:

  - **Three runs a day instead of four**, eight hours apart. The hours still move by one
    each day, so every hour of the day is sampled within eight days. The main table rests
    on the same 80 searches a day per provider as before.
  - **A task goes to one provider after another**, 15 seconds apart, in an order drawn for
    the run, instead of to all of them at the same instant. The pages that step 3
    compares are now fetched within two and a half minutes of each other, not in the same
    second. A provider's place in the order is in the record (`position`).
  - **Later pages are asked for like a person turns them.** The `page2` pool (the second
    page of sixteen core searches a day) is replaced by pages 2 to 5 of one core search
    per run, in order.
  - **Repeats.** Five searches of every run are asked again five minutes later; the page
    shows [Repeatability](#repeatability) from them. Records keep a hash of each result's
    title (`title_hash`) so that two pages can be compared where the links are wrappers.
  - **The lists.** Nine of the forty core searches and thirty-seven of the 160 wide ones
    were replaced, so that the lists have what real use has: searches inside one site
    (`site:`), exact phrases in quotes, and more searches of six words and longer (a fifth
    of the list, an eighth before). A `site:` search has one site, so by the rule of
    2026-11-23 it gets no step-3 verdict. The lists before are still in `queries/core.yaml`
    and `queries/wide.yaml`.
  - **Features.** A search placed in a city and a search for the past week are sent, one
    each per run, to the providers that offer them, and shown apart (see
    [Features](#features-that-not-every-provider-offers)).
  - **Control repeats** are at most three a run (ten before) and only for searches of the
    main table.

  Figures before and after this day are over different lists and a different timetable.
  The summary and the page do not separate them: the windows of the first days hold both.

- **2026-12-02. Scrape.do is asked for resolved links in so many words.** Its request now
  carries `resolveGoto=true`, the option that replaces Google's redirect links with the
  addresses they lead to, at no extra cost. It was not sent before: the documentation read
  on 2026-11-15 gave it as off by default, and the benchmark uses default settings. The
  page read on 2026-12-02 gives it as on by default. In eleven live searches of that day
  most links were redirects either way, 37 of 46 without the option and 23 of 29 with it,
  so the figures are not expected to move. Scrape.do's records carry `adapter_version` 2
  from the first run after this change.
- **2026-12-02. The Web tab is no longer listed.** The Features section named who
  documents Google's Web tab (`udm=14`). Nothing about it was measured, so the list is
  gone from the summary and the page, and the capability from the provider files.

- **2026-12-15. Methodology 0.3: every provider's own way to resolve links is used, the
  time limit is five minutes, and mobile results are measured.** The configuration of
  2026-11-26 to 2026-12-14 is kept as `bench-0.2.yaml`. From 00:00 UTC of 2026-12-15:

  - **Resolved URLs counts the page as it ended.** Google hands most result links out as
    its own redirects and lets go of them only after a wait. Providers answer this in
    different ways: some resolve inside the search, some offer an option, some a second
    endpoint. Until now a provider was sent one request and judged on it, which measured
    the defaults and not what a customer can get. Now the search is sent with the
    provider's option on, and the links it still leaves are asked for the provider's own
    way. The share after that is `Resolved URLs`; the share of the search alone is shown
    next to it. Step 3 (poisoned results) is judged on the page as it ended, so more
    pages get a verdict.
  - **What is used, per provider** (`link_resolution` in its `provider.yaml`):
    ScrapeBeaver `resolve_links` and `/v1/resolve`; Serper `resolveLinks` and `/resolve`;
    DataForSEO `resolve_goto_urls` and the Goto URL Converter; Scrape.do its
    `/plugin/google/goto` endpoint; Scrapingdog its Google Goto API; Bright Data the
    `x-unblock-resolve-links` header. ScrapingBee, Oxylabs, SerpApi, Decodo and ScraperAPI
    document neither an option nor an endpoint: they are judged on their search, as before.
  - **Scrape.do's search is sent with `resolveGoto=false`.** Its link endpoint refuses a
    link that the search has already tried to resolve (measured on 2026-12-14: 0 of 34
    links after a search with the option on, 7 of 7 after one with it off), and the option
    alone resolved one or two links of a page. So every link goes to the endpoint, and
    Scrape.do's share for the search alone is zero by construction.
  - **Two times.** The median and the 95th percentile are given for the search alone, and
    for the search together with its follow-up. They are equal where no page needed one.
  - **The time limit of a search is 300 seconds, not 60.** A provider that waits for
    Google inside the search is no longer cut off for it. Its time shows the wait.
    The follow-up has 300 seconds more. Pages of the paged search are 315 seconds apart.
  - **"Answered within 10 seconds" is no longer published** as a headline figure. The two
    medians and the two 95th percentiles say more about a provider that trades time for
    links. Records still carry every time.
  - **Mobile results.** Twenty of the forty core searches a day are also asked for as a
    phone would (`device: mobile`), the other twenty the next day. A provider that does
    not offer mobile results is not sent them. They are reported apart from the main
    table, which stays desktop.
  - **A run takes about half an hour** instead of eleven minutes, because the pages of
    the paged search wait out the longer time limit.

## Several accounts at one provider

A key variable may list the keys of several of our accounts at one provider, separated by
commas: `EXAMPLE_API_KEY=first,second`. A provider that needs two values, a login and a
password or a key and a zone, lists them in the same order in both variables; a provider
whose variables list different numbers of values is not run.

A run starts with the first account. When an answer says the problem is our own key or
credit, that request stays void and nothing is sent again, as with one account; the
requests after it go to the next account. The last account has nowhere to go, and its
void requests stay void. Every run starts from the first account again, so an account
that has run out costs one void request per run.

Each record says which account was asked (`account`, counted from 1). The benchmark does
not hide that a provider was measured on more than one account: whether a provider's terms
allow a second account is for whoever sets the keys to check, and several forbid it.

## How each number is computed

This section is generated from the registry in `src/serp_bench/metrics.py`, which is the
same source the report, the logs and the CI summary are built from. `serp-bench metrics`
prints it; a test fails if this text and the code disagree.

<!-- metrics:start (generated by `serp-bench metrics --update-readme`) -->
### Step 1: was a usable answer delivered?

The checks run in this order. The first one that fails names the outcome; a request that passes all of them is `delivered`.

| # | Check | What it verifies | Outcome when it fails |
|---|---|---|---|
| 1 | `dispatched` | The request was sent. It is not sent when the provider does not offer what the task needs, when too many of our own requests to that provider were still in flight, or when the run was aborted. | void (not_supported, client_backpressure or run_aborted) |
| 2 | `response_received` | A complete response arrived within the time limit. No retry is made. | timeout or network |
| 3 | `account_ok` | The response is not about our own key or credit: not HTTP 401, 402 or 403, and not the provider's way of saying our quota is used up. | void (auth_or_credits) |
| 4 | `http_2xx` | The status code is 2xx. Redirects are not followed. | http_429, http_4xx, http_5xx or provider_error (1xx, 3xx) |
| 5 | `json_body` | The body is valid JSON. | invalid_json |
| 6 | `no_provider_error` | The body does not report a failure in the provider's own terms. | provider_error |
| 7 | `parsed` | The body has the structure the provider documents, so the adapter can read it. | malformed_results |
| 8 | `has_results` | There is at least one organic result. | empty_results |
| 9 | `min_organic` | There are at least 3 organic results. | empty_results |
| 10 | `well_formed_results` | At least 3 organic results have a non-empty title and an absolute http(s) URL. A result without them stays in the record, marked, and is judged by later steps; one broken result does not fail an otherwise usable page. | malformed_results |
| 11 | `params_echo` | When the provider says which query and country it used, they are the ones asked for. A provider that does not say passes. | param_mismatch |

### Metrics

| Metric | Meaning | Formula |
|---|---|---|
| Tasks | Requests that count: every request of the run except warm-ups, control repeats and void ones. | `records - warm-ups - void` |
| Void | Requests excluded because the problem was ours: our key or credit, a task the provider does not offer, our own backpressure, an aborted run. Counted, shown, and left out of every share. | `count of records with outcome = void, by reason` |
| Sent late | Tasks our stand sent more than 250 ms after their scheduled time. They stay in every figure; the count shows how punctual the run was. | `count of Tasks with dispatch_lag_ms > 250` |
| Delivered | A usable answer came back on the first attempt: every step-1 check passed. | `records with outcome = delivered / Tasks` |
| Failed, by class | Requests that were not delivered, by the first check that failed. | `records with outcome = <class> / Tasks` |
| Delivered within T seconds | A usable answer came back within T seconds. Slow answers and failures both count against it. | `delivered records with total_ms <= T x 1000 / Tasks` |
| Latency, delivered only | How long delivered answers took, from sending the request to the last byte of the body. Failures are not in this figure, so read it next to Delivered. | `quantile of total_ms over delivered records` |
| Time to a delivered answer, all tasks | The shortest wait after which at least that share of ALL tasks had a usable answer, a failure counting as never answered. It is 'not reached' when fewer tasks than that were delivered, and it always agrees with the deadline shares: p95 is at most 30 s exactly when at least 95% of all tasks were delivered within 30 s. | `inverse of the empirical distribution of total_ms over Tasks, with total_ms = infinity for a failure` |
| Resolved URLs | The share of result links, over the delivered pages, that point at a website and not at Google's own redirect. Counted on the page as it ended: after the search, and after the follow-up where the provider offers one. The same share on the pages as the search alone returned them is given next to it. | `links that are not Google's redirect / links, over delivered records; `results` for the page as it ended, `results_search` for the search alone` |
| Follow-up for unresolved links | What a provider offers besides the search for the links a page still has as Google's own: a second endpoint, or the search's answer asked for again once the links are ready. It is asked right after a delivered search, as the provider documents it, for a limited time. It never changes whether the search was delivered or how long the search took. | `resolve_ms: from the search's answer to the last answer of the follow-up, waits included` |
| Latency with the follow-up, delivered only | How long it took until the links of a delivered page were as resolved as they got: the search plus its follow-up. Equal to the latency of the search for a page that needed no follow-up. | `quantile of total_ms + resolve_ms (0 without a follow-up) over delivered records` |
| Units the responses say were charged | The sum of what each response itself reports as charged, where it says. This is measured, as opposed to the prices a provider declares. | `sum of billed_units over records where it is stated` |

### Methods

- **Interval of a share.** Every share is printed with a Wilson 95% score interval. The intervals assume independent requests; cluster-aware intervals arrive with the statistics module.
- **Quantiles.** Latency percentiles of delivered answers use Hyndman and Fan's type 7 (linear interpolation between the two nearest values, the default of NumPy and R). The all-tasks view contains 'never', which cannot be interpolated, so it uses the inverse of the empirical distribution (type 1): the smallest observed value that at least p% of the tasks did not exceed.
- **Enough data for a quantile.** A quantile is printed only with enough values behind it: p50 needs 20, p90 needs 50, p95 needs 50, p99 needs 50. Otherwise the report says n/a and how many values there were.
- **One attempt.** Every figure describes single calls. The benchmark does not retry; a provider's own retries inside one call are part of what is measured.
<!-- metrics:end -->

### Step 3: is it the page Google really serves?

Google answers traffic it distrusts with a page that looks normal and lists other sites.
Steps 1 and 2 pass on such a page. Nobody can ask Google for the true page, so the check
(`src/serp_bench/poison.py`) rests on how such pages behave: they are random, and real
pages for the same query coincide. Pages are compared as sets of sites (registrable
domains) of their first ten resolved results; order and exact addresses are not compared.

| Signal | Rule |
|---|---|
| A. The query's usual sites | Sites on at least 60% of the reference pages of the last 14 days. A page with 60% of them passes, 40-59% is doubtful, less fails. Reference pages are those of the agreeing group of their own run. Says nothing until a query has 5 reference pages from 3 different days. |
| B. Agreement at the same minute | Two pages agree when at least half of the sites of the shorter one are on the other. The agreeing group is the largest set of pages, from at least three providers, that all agree with each other; it is not a majority vote. A page that agrees with no page of the group fails; one that agrees with some is doubtful. |
| C. The control repeat | A first page outside the group is asked for once more from the same provider after the run. It tells a one-off from a persistent difference and never changes the verdict. |

A page is `clean` when it passes A or is in the group of B, `poisoned` when it fails every
signal that is available, and `unjudged` otherwise. A page that fails A but is in the
group is clean: everyone moved at once, so Google changed. Unjudged pages are reported and
never counted as clean. A page with fewer than seven sites is compared like any other but
gets no verdict, clean or poisoned: it is too short to judge. The share on the results page follows the funnel: poisoned pages
out of the pages that passed step 2 and got a verdict either way.

```bash
uv run serp-bench poison --records out/raw          # per provider, and every poisoned first page
uv run serp-bench poison --records out/raw --all --sites
```

Rule A is the one two rank trackers publish
([DemandSphere](https://www.demandsphere.com/blog/detecting-poisoned-serps),
[Nozzle](https://nozzle.io/research/poisoned-google-serps/)). The check uses no provider's
own detection, the operator's included.

### Repeatability

Ask for the same search twice, and a provider that fetches the page from Google both times
returns nearly the same page. One that answers from unlike sources, or whose answers are
sometimes substituted, does not. Each run asks five searches again from the same provider,
exactly five minutes after the first time: three first pages of the main table, and two of
the pages of the run's paged search (pages 2 and 4 in one run, 3 and 5 in the next).

Two pages are compared by their first ten results. A result of one page is on the other
when the address is the same or, where an address is Google's wrapper and says nothing,
the title is: records keep a hash of the title, never the title. The score of a pair is
the results of each page that are also on the other, out of the results of both. Order is
not compared. A pair counts when both requests were delivered; a request that failed is
the success rate's business.

Repeatability is the mean of two halves, the pairs of first pages and the pairs of later
pages, so that later pages weigh as much as first pages although fewer of them are asked
again. It is shown once each half rests on 20 pairs, with both halves and their pair
counts next to it (`repeatability` in the summary, `summary.repeatability` in the code).

What it does not say: Google itself sometimes changes a page within five minutes, for
everyone, so 100% is not the expected value, and a few points between two providers are
not a difference. A search about today's news changes honestly. Read it next to the other
figures, not instead of them.

### Features that not every provider offers

Some things a search API can do are not offered by every provider. They cannot be in the
main table: the providers would not be compared on the same searches. Two of them are
measured on searches of their own, sent only to the providers that declare the feature
(`capabilities` in `provider.yaml`). A provider that does not offer a feature is not sent
its searches and has no figure for it, which is not a failure.

| Feature | The search | The feature is at work when |
|---|---|---|
| Geo-location: city | One search of `queries/city.yaml` per run: an everyday search that names no place, placed in a city | At least half of the first ten results name the city, in the address, the title or the snippet |
| Time filter: past week | One core search of the run, with the past-week filter on | At most half of its first ten results are also on the same provider's page of the same search without the filter, in the same run |

`Applied` is the share of the delivered answers that show the feature at work, out of
those where it can be told (`summary.feature_figures`). A provider that takes the
parameter and ignores it delivers every answer and applies none. The other figures of a
feature, success rate, resolved URLs and response time, are the main table's, computed on
these searches. Step 3 is not applied to them: providers that ignore a place all return
the same placeless page, agree with each other, and would be taken for the real one.

The rule for a city was tried on 2026-11-23 before it was adopted: 520 searches, ten
providers, five cities. Pages came out one of two ways, six or more of the first ten
results naming the city or none or one, and the same searches with no place asked named a
city in no result at all.

A feature gets one search per run, about ninety per provider in a month, so its figures
are rough for weeks and are shown with their intervals.

### See it for one request

Every record carries the trail of checks that decided its outcome, in words:

```console
$ serp-bench explain out/raw/2026/11/12/run-0617.jsonl.gz --task 20261112-r1-mobile-004
Task 20261112-r1-mobile-004, provider mock (shadow)
  asked: "what is the difference between baking soda and baking powder", country US, locale en, mobile, page 1
  pool mobile (not in the headline)
  scheduled 2026-11-12T06:17:07.429Z, sent 2026-11-12T06:17:07.430Z
  HTTP 200, first byte 0.18 s, complete in 0.18 s, 120 bytes
  checks, in order:
    PASS  dispatched           sent 2 ms after its scheduled time
    PASS  response_received    complete response in 0.18 s
    PASS  account_ok           not a key or credit problem
    PASS  http_2xx             HTTP 200
    PASS  json_body            valid JSON, 120 bytes
    PASS  no_provider_error    the body reports no failure
    PASS  parsed               the body has the documented shape
    FAIL  has_results          0 organic results
          rule: There is at least one organic result.
  outcome: empty_results (the first check that failed names the outcome)
  the response says 1 unit(s) were charged
```

(The provider in this example is the offline mock.)

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest
```

Run the offline mock. No key, no network; it answers deterministically and fails a small
share of requests on purpose, so every part of the pipeline is exercised:

```bash
uv run serp-bench run --providers mock --run 0 --limit 20 --interval 0.2
```

This prints one line per request, then the report, and writes
`out/raw/YYYY/MM/DD/run-HHMM.jsonl.gz`. Recompute the report from the file alone:

```bash
uv run serp-bench verify out/raw/2026/11/12/run-0617.jsonl.gz
```

Run a real provider. Put its key in `.env` (see `.env.example`), check the adapter against
the live service, then run:

```bash
uv run serp-bench providers
uv run serp-bench conformance --provider scrapebeaver
uv run serp-bench run --providers scrapebeaver --run 0 --limit 20 --allow-draft
```

Tasks leave on a timetable, one every 15 seconds by default, so 20 tasks take five
minutes. `--interval SECONDS` changes that for a single run.

`--run next` does the first of today's runs that is not stored yet, so a run started by
hand needs no index. `--run auto` (the default) is what the schedule asks for: the run that
fell due recently and is not stored yet, or nothing. "Recently" is the gap between two runs
less an hour, seven hours at three runs a day: a scheduled job on GitHub starts tens of minutes
late, often in the next clock hour, and some of the hourly starts never happen at all (more
than three hours passed between two of them on 2026-11-16). A run must not be lost for that.
`--allow-draft` is needed while a provider's status is `draft`.

### Commands

| Command | What it does |
|---|---|
| `serp-bench providers` | The providers found, their status, key and capabilities |
| `serp-bench plan [--date D] [--run N]` | The tasks a run would send, and the arithmetic of the pools |
| `serp-bench run` | Run once, write records, print the report |
| `serp-bench verify FILE` | Validate a records file and recompute its report |
| `serp-bench poison --records DIR` | Step 3 over recorded runs: which pages matched the others, which did not |
| `serp-bench explain FILE --task ID` | How one request's outcome was decided |
| `serp-bench metrics` | How every reported number is computed |
| `serp-bench conformance --provider X` | Call a provider for real; check the adapter and the declared billing |
| `serp-bench check-providers` | Everything that can be checked about provider folders without a key |
| `serp-bench price --provider X --volume N` | A declared price per 1,000, with its formula |
| `serp-bench schema` | The JSON Schema of `provider.yaml` |

`run` and `conformance` take `--log-level` and `--log-format text|json`. Logs go to
standard error and reports to standard output. No key, header value or response body is
ever logged.

## Configuring what is sent: `bench.yaml`

```yaml
methodology_version: "0.3"
starts: 2026-12-15        # in force from 00:00 UTC of this day
previous: bench-0.2.yaml  # the configuration of the days before it
providers: [scrapebeaver]

schedule:
  runs_per_day: 3         # evenly spaced; must divide 24
  minute: 17              # past the hour
  rotate_hours: true      # the timetable moves one hour later each day

pools:
  core:
    source: queries/core-0.2.yaml
    per_day: 40           # the whole list every day, spread evenly over the pool's runs
    runs: all             # or run indexes, e.g. [0, 2]
    device: desktop
    page: 1
    headline: true        # counts towards the main table
  wide:
    source: queries/wide-0.2.yaml
    per_day: 40           # a quarter of the list a day: every search every four days
    headline: true
  deep:
    follows: core         # a search the core pool sends in the same run
    per_run: 1
    pages: [2, 3, 4, 5]   # asked in order, never two at a time
  week:
    follows: core
    per_run: 1
    time_range: week      # only results of the past week
    feature: week
  city:
    source: queries/city.yaml
    per_day: 3
    feature: city
  mobile:
    from: core            # searches of the core list, asked for as a phone would
    per_day: 20           # half of the list a day
    device: mobile
    feature: mobile       # not sent to a provider without mobile results

repeats:
  after_seconds: 300      # the same search again, from the same provider
  first_pages: 3          # of the run's main-table searches
  later_pages: 2          # of the pages of its paged search

limits:
  timeout_seconds: 300
  resolve_budget_seconds: 300  # for the follow-up of a delivered search's links; 0 = none
  dispatch_interval_seconds: 15
  stagger_providers: true # one provider after another, in an order drawn for the run
  max_in_flight_per_provider: 21
  max_tasks_per_provider_per_run: 60
```

A **pool** is a named stream of tasks: where its queries come from, how many are sent per
day, in which runs, with which device and results page. Only pools marked `headline` feed
the main figures; the others are reported separately. A pool that `follows` another takes
its searches from what that pool sends in the very same run: the later pages of a search
need its first page, and a filtered search is read against the same search without the
filter. `serp-bench plan` prints what the file adds up to per run and per day.

`starts` and `previous` are how the file changes: a new file takes over at midnight UTC of
a stated day, and the one before it stays in the repository, so what a day's runs were
never changes in the middle of the day and an old day can still be planned.

A pool walks its query list in passes, and a day takes the next `per_day` queries of that
sequence. The list is cut once into day blocks, in an order shuffled for the pool, and a
query keeps its block: so every query is sent equally often and none is skipped, once a
day when `per_day` equals the size of the list, exactly every fourth day when it is a
quarter of the list. Inside its day the order is shuffled anew on every pass, so a query
does not stay at the same time of day. A longer list with the same `per_day` measures
more different queries for the same number of requests.

All of it follows from the date and from this file: `serp-bench plan --date D --run N`
prints what any run of any day sends, before or after the fact.

Changing this file changes what the numbers mean. Every record therefore carries a hash of
the effective configuration (this file plus the contents of the query files), and a report
warns when it is asked to combine two configurations.

### The searches

Three lists, all in `queries/`:

- **`core-0.2.yaml`: forty searches, every one of them every day.** The same searches
  every day are what makes one day comparable with the next, and they give step 3 its
  history.
- **`wide-0.2.yaml`: 160 searches, forty a day**, so every one comes back exactly every
  four days. It keeps the figures from being about forty searches only. Four days is the
  longest gap at which step 3 still has a history for a search: it needs a search on
  three earlier days within fourteen.
- **`city.yaml`: fifty searches placed in a city, three a day**, for the providers that
  offer a place below country level. Not in the main table.

`core.yaml` and `wide.yaml` are the lists of the days up to 2026-11-25.

In the 200 searches of the first two lists, fifteen are inside one site (`site:`),
fifteen ask for an exact phrase in quotes, and a fifth are six words or longer.
About half of the 200 are commercial (loans, insurance, software, shopping), because that
is where poisoning concentrates; the rest are questions, local searches, people and
places, how-to and technical searches, in eight countries and six languages.

Both lists are public, and which searches go on which day follows from the date. That is
what lets anyone recompute a run, and it also means a provider that wanted to treat
exactly these searches differently could. A wide list that rotates makes that a lot of
work instead of a little; it does not make it impossible, and nothing here claims so.

## Providers

A provider is a folder. Adding one does not require changing any other file.

```
providers/<id>/
  provider.yaml     what the provider declares: product, capabilities, billing, sources
  adapter.py        how to ask it and how to read its answer
  fixtures/         responses the adapter must read correctly
  conformance.json  the last live check (written by `serp-bench conformance`)
```

- **`provider.yaml`** holds what the provider *declares* in its documentation and on its
  pricing page: which product is measured and with which settings, what it can do, and how
  it bills, as a dated price history with a source for every entry. A fact is a value,
  `unknown` or `n/a`; nothing is guessed. What a run was *actually* charged is measured and
  lives in records, never in this file.
- **`adapter.py`** is one small class. It says what request to send for a task and reduces
  the response to a common shape. It does not send anything and does not measure anything:
  the runner owns the connection and the clock, so every provider is measured identically.
- **A lifecycle** keeps a new provider out of published numbers until it has been checked
  against the live service: `draft` → `conformance` → `shadow` → `published`.

The contract of `provider.yaml`, the fixture format, the lifecycle and the steps to add a
provider are in [`providers/README.md`](providers/README.md). Start from
`providers/_template/`.

## The record format

One JSON object per line, gzip-compressed, `schema_version: 1`.

| Field | Meaning |
|---|---|
| `run_id`, `run_index` | The run, and which of the day's runs it was |
| `config_hash`, `methodology_version` | The configuration and methodology the run used |
| `pool`, `headline` | The pool the task came from, and whether it feeds the main figures |
| `task_id`, `query_id`, `query` | The task and the query |
| `country`, `locale`, `device`, `page`, `location`, `time_range` | What was asked for; `time_range` is `week` for a search of the past week only |
| `feature` | The feature a task of a feature pool measures (`city`, `week`, `mobile`) |
| `repeat_of` | For a repeat: the task id of the search it asks for again |
| `position` | The provider's place in the run's order: a task reaches it this many intervals after the first provider. Null before 2026-11-26 |
| `account` | Which of our accounts at the provider was asked, counted from 1, when keys of several are set. Null with one account, which is every record before 2026-12-02 |
| `provider`, `provider_status`, `adapter_version` | Who answered, its status at the time, and the adapter that read the answer |
| `scheduled_at`, `started_at` | When the timetable said to send it, and when it was sent (UTC) |
| `dispatch_lag_ms`, `client_lag` | How late it left, and whether that exceeds 250 ms |
| `ttfb_ms`, `total_ms` | Time to the response headers, and to the last byte of the body |
| `http_status`, `bytes` | The status code and the size of the body |
| `outcome` | `delivered`, a failure class, or `void` |
| `void_reason` | Why a void request is void |
| `checks` | The ordered checks that led to the outcome, each with what it saw |
| `organic_count` | How many organic results the answer had |
| `results` | For each result: `pos`, `host`, `url_hash`, `on_google`, `wrapper`, `well_formed`, `title_hash` |
| `results_search` | The same list as the search itself returned it, when a follow-up for its links ran; `results` is then the page after it. Null without a follow-up, and in records written before 2026-12-16 |
| `resolve_ms`, `resolve_requests` | The follow-up: from the search's answer to its last answer, waits included, and how many requests it took. Null without one |
| `place_named` | With a place asked for: how many of the first ten results name it |
| `provider_request_id` | The provider's own id for the request, when it gives one |
| `billed_units` | The units the response itself says were charged, when it says |
| `ai_overview` | The AI Overview block of the answer: `chars`, the characters of its own text, and `deferred`, true when it had no text but a token for a second request. Null when the answer had no such block, and in records written before 2026-11-15 |
| `warmup` | True for the warm-up request, which is never counted |
| `control` | True for a control repeat (step 3), which is never counted |

A record keeps where results point, not what they say: the host, a hash of the
normalised URL and a hash of the title, never titles, snippets or bodies. That is enough to recompute every
figure, and it does not republish a provider's output. Every result is kept, including
one whose link is not a usable address. `wrapper` is true when the link is Google's own
redirect or results page (`google.com/goto?url=...`, a relative `/url?q=...`) instead of
the destination; `on_google` is true for any Google host, which also covers real pages
such as support.google.com; `well_formed` says the result has a title and an absolute
http(s) URL.

Records are the contract. Later steps of the methodology are computed from the same
records, so they can be applied to runs made before those steps existed.

## Continuous integration

Four workflows in `.github/workflows/`:

- **`ci.yml`** runs on every push and pull request, with no secrets: lint, tests, a check
  of every provider folder, and a smoke run against the offline mock whose records are
  uploaded as an artifact and whose report is written to the job summary.
- **`run.yml`** is the benchmark itself. On a schedule it wakes up every hour and
  `serp-bench run --run auto` decides whether one of the day's runs is due in that hour
  (the hours move from day to day); otherwise it does nothing. It can also be started by
  hand. It runs real providers with keys from repository secrets, recomputes the report
  from the records file to prove the file is whole, and stores the file on the
  `benchmark-data` branch.
- **`conformance.yml`** is started by hand for one provider. It makes the live conformance
  calls and uploads `conformance.json`.
- **`pages.yml`** builds the results page from the records and publishes it with GitHub
  Pages.

Pull requests from forks never receive secrets.

Each release of the code arrives as a single commit made by a bot, after the tests pass.
The runs, their records and the page are here: `run.yml` writes the records to this
repository directly, and anyone can open the run that produced a file.

### Where the results are kept

Every run writes one file, `raw/YYYY/MM/DD/run-HHMM.jsonl.gz`, to the `benchmark-data`
branch. That branch holds records only and shares no history with the code. A file is
written once and never changed: `scripts/store_run.sh` refuses to replace a run with
different contents. The same script runs in CI and on a laptop.

```bash
uv run serp-bench run --run auto          # what the schedule does
uv run serp-bench verify out/raw/2026/11/12/run-0017.jsonl.gz
scripts/store_run.sh out benchmark-data origin
```

### The results site

`serp-bench site` builds the site from the record files:

```text
dist/
  index.html               results
  pricing/index.html       published prices, by volume
  methodology/index.html   what is measured and how
  summary.json             the data behind all three
  llms.txt  robots.txt  sitemap.xml  CNAME  404.html  assets/
```

```bash
uv run serp-bench site --records out/raw --out dist
python3 -m http.server --directory dist 8766     # then open http://localhost:8766
```

- **One input.** The pages are `site/template.html` plus the summary. `src/serp_bench/summary.py`
  computes every figure from the records and from the provider contracts, with the same
  code for every provider. `src/serp_bench/site.py` only writes what it is given.
- **Three addresses, not three tabs.** Results, pricing and methodology each have their own
  URL, title, description and heading, and carry only their own section, so each can be
  found and linked on its own.
- **The figures are in the HTML.** The main table of each page is written in at build time,
  so it reads without a script. The script then replaces it with the interactive one.
- **What is not measured yet is shown as such.** A step of the methodology that is not
  computed yet appears as "not measured yet", and a figure with too few answers behind it
  as "collecting data". Neither is left out or shown as zero.
- **A provider appears when it is `published`.** Until launch, `site.preview: true` in
  `bench.yaml` shows every measured provider, puts a notice on the pages and asks search
  engines not to index them. Setting it to `false` is the launch.

What is there for search engines and for assistants:

| | |
|---|---|
| `<title>`, description, canonical | One per page, the description written from the data so it names only the providers on the page |
| Structured data | `Organization` (the same `@id` as on scrapebeaver.com) and `WebSite` on every page; `Dataset` on results and pricing; `TechArticle` on the methodology; `BreadcrumbList` below the root |
| Link previews | Open Graph and Twitter tags with `assets/og.png` (1200x630) |
| `robots.txt` | Allows everything and names the crawlers of assistants and answer engines, as the main site does; in a preview, disallows everything |
| `sitemap.xml` | The three pages, with the day of the last build |
| `llms.txt` | The site in plain text: what it is, its pages, and the current figures with the number of searches behind them |
| `summary.json` | The data itself |

`pages.yml` publishes the page with GitHub Pages. The benchmark run starts it whenever it
has stored new records, so the page follows the data within minutes.

To set a repository up:

1. Add each provider's key as an Actions secret under the name in its `provider.yaml`
   (`SCRAPEBEAVER_API_KEY`). A secret may list the keys of several accounts, separated by
   commas (see [Several accounts at one provider](#several-accounts-at-one-provider)).
2. Allow Actions to write to the repository (Settings, Actions, General, Workflow
   permissions: read and write), so that a run can push its records.
3. Start a run by hand once (Actions, Benchmark run, Run workflow) and look at its summary.
4. For the page: Settings, Pages, Source: GitHub Actions. Put the custom domain there
   (`benchmark.scrapebeaver.com`) and point a DNS `CNAME` record for it at
   `<owner>.github.io`. With the free plan the repository has to be public.
5. Turn the schedule on by setting the repository variable `BENCHMARK_SCHEDULE` to `on`.
   Until then the hourly schedule does nothing, because every scheduled run spends real
   searches on each provider's account: with the configuration in `bench.yaml`,
   `serp-bench budget` says how many a month.

## Roadmap

1. This version: delivery, latency, declared prices, the provider contract, conformance.
2. More providers, each brought in through the lifecycle above.
3. The benchmark's query set, and scheduled runs with the records published.
4. Link checks and detection of results that are not the real results for the query.
5. Statistics across runs, and the results page.

## Right of reply

If you work for a provider measured here and something is wrong, the adapter, the settings
used, a price, a capability, open an issue or a pull request against your provider's
folder. The fixtures and the conformance command exist so that such a correction can be
checked by anyone. Corrections to past data are made in public commits, never silently.

## Licence

- **Code:** the MIT licence, see [LICENSE](LICENSE).
- **Data** (the records of the runs, the figures computed from them, the list of searches,
  the compiled prices): Creative Commons Attribution 4.0, see
  [LICENSE-DATA.md](LICENSE-DATA.md). Use it freely, with a link to
  <https://benchmark.scrapebeaver.com>.
