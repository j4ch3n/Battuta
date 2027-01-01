# FIS-310 C1 search-test research run (evidence only)

## 1. Header

- **Run purpose:** Run the `search-test` skill end to end, stopping at the campaign preview, on a real product category (UK countertop water purifiers). Record the run as evidence. Nothing live was created.
- **Session id:** Probably `d976b7c5-2062-41f1-ac47-32af37c5de2e`. This comes from a harness path, not from a confirmed session record.
- **Model:** Haiku 5.5 (`claude-haiku-5-5`).
- **Git commit worked on:** `feabbe4` (worktree `fis-310-evidence-b0555654`).
- **Date of run:** 2027-01-01 (all "date read" values below are this date unless a page states otherwise).
- **Scope:** fake Google client only; no credentials; no live spend; no Herald job; no campaign created.

Note on the fake client: `ads_keyword_ideas` does not go through the fake client. It calls Google's REST endpoint with locally found credentials. It was stopped before any network call. See sections 5 and 9.

## 2. Inputs

Sample values from the owner-side assignment, verbatim where given:

- Product/offer: a countertop water purifier sold to UK households (category research, not one invented product).
- Landing page address: `https://example.com/` (placeholder sample).
- Total budget: GBP 30.
- Start: 2027-02-01. End: 2027-02-14.
- Maximum cost per click: GBP 0.80.
- Campaign name: "water-purifier - UK sample (FIS-310 C1)".
- Location: United Kingdom (geo target 2826). Language: English (1000).
- Ad copy: drafted by me, not from the assignment (see section 6).

Customer ID: none was supplied. The run used `1234567890`, the fake client's test ID. It is not an owner account. Any real use needs the owner's customer ID.

## 3. Competitors

All prices below were read from pages on 2027-01-01. Where a page states its own price date, that date is given. No offer end dates were shown on any page.

| Product                                              | Seller / source                             | Price (GBP)                                                                                                                                                                                                                     | Offer or note                                                                                                                                                                                                                                                           | Link                                                                                                                         |
| ---------------------------------------------------- | ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| TAPP Water Countertop Reverse Osmosis Water Purifier | Natural Dispensary                          | RRP £499.00                                                                                                                                                                                                                     | No sale price shown. NOT VERIFIED: the sentence "this product will ship after 27 October 2026" sits in a `<span style="display: none;">` in the raw HTML (run-2 line 1439). It is hidden text, not rendered to a reader, so it is not relied on. No filter cost stated. | https://naturaldispensary.co.uk/countertop-reverse-osmosis-water-purifier                                                    |
| AquaTru Classic (RO countertop)                      | Hard Water Guide (countertop and RO guides) | £404 (usually £475)                                                                                                                                                                                                             | Page prices "checked 15 December 2026". Filters about £100–120 a year. Alkaline filter £70, "on pre-order when we checked".                                                                                                                                             | https://www.hardwaterguide.co.uk/water-filters/countertop/ ; https://www.hardwaterguide.co.uk/water-filters/reverse-osmosis/ |
| Waterdrop K19-HG                                     | Hard Water Guide                            | £309 (£239 in the sale, per the RO guide)                                                                                                                                                                                       | Filter K19RFG £89, lasts up to 12 months or 2,000 litres.                                                                                                                                                                                                               | both Hard Water Guide pages above                                                                                            |
| Waterdrop C1H                                        | Hard Water Guide (countertop guide)         | £299.99                                                                                                                                                                                                                         | Cartridge C1RF £49.99, lasts 12 months; 2-year pack £76.99.                                                                                                                                                                                                             | https://www.hardwaterguide.co.uk/water-filters/countertop/                                                                   |
| Waterdrop CT01                                       | Hard Water Guide (countertop guide)         | £229                                                                                                                                                                                                                            | Filter lasts six months or 300 gallons; page estimates about £100 a year.                                                                                                                                                                                               | https://www.hardwaterguide.co.uk/water-filters/countertop/                                                                   |
| Waterdrop A2                                         | Hard Water Guide (countertop guide)         | £449                                                                                                                                                                                                                            | Filter A2RF £70, lasts 12 months or about 2,000 litres.                                                                                                                                                                                                                 | https://www.hardwaterguide.co.uk/water-filters/countertop/                                                                   |
| Waterdrop X12                                        | Hard Water Guide (RO guide)                 | £1,299 (£1,099 with a £200-off code)                                                                                                                                                                                            | About £174 a year in filters.                                                                                                                                                                                                                                           | https://www.hardwaterguide.co.uk/water-filters/reverse-osmosis/                                                              |
| Waterdrop G3P600                                     | Hard Water Guide (RO guide)                 | £549.98 (sale £379.99)                                                                                                                                                                                                          | About £148 a year; remineralising filter £34.                                                                                                                                                                                                                           | https://www.hardwaterguide.co.uk/water-filters/reverse-osmosis/                                                              |
| Waterdrop G3P800                                     | Hard Water Guide (RO guide)                 | £999.98 (sale £699.99)                                                                                                                                                                                                          | About £163 a year to run; two-year membrane £139.99.                                                                                                                                                                                                                    | https://www.hardwaterguide.co.uk/water-filters/reverse-osmosis/                                                              |
| UK Water Filters RO-UKWFC                            | Hard Water Guide (RO guide)                 | £189 (usual £378)                                                                                                                                                                                                               | Filters about £106–119 a year.                                                                                                                                                                                                                                          | https://www.hardwaterguide.co.uk/water-filters/reverse-osmosis/                                                              |
| Aquaphor RO-101S                                     | Hard Water Guide (RO guide)                 | £249.99                                                                                                                                                                                                                         | About £125–135 a year; membrane replaced roughly every 18 months to two years. Prices checked 2 December 2026 (date NOT VERIFIED: past the truncation point in run 4).                                                                                                  | https://www.hardwaterguide.co.uk/water-filters/reverse-osmosis/                                                              |
| British Berkefeld 8.5L (Doulton)                     | Hard Water Guide (countertop guide)         | £180.95 (NOT VERIFIED, not relied on: the direct fetch of this page at fd08844 (f3e2fc17) returned an empty reply (5 attempts, curl 52); the only prior evidence is delegated reads, so the Berkefeld price stands unconfirmed) | Unconfirmed, not relied on: Ultra Sterasyl 2 × £45.95 every 6 months; about £92 a year. Gravity type.                                                                                                                                                                   | https://www.hardwaterguide.co.uk/water-filters/countertop/                                                                   |
| Doulton Ceramic System (gravity)                     | Rosebourne Plumbing                         | £235–265                                                                                                                                                                                                                        | "6 months filter life"; £50–100 a year. **Stale:** prices "last compiled in January 2025".                                                                                                                                                                              | https://rosebourneplumbing.co.uk/blog/drinking-water-filter-reviews-comparison-uk-2025                                       |
| Water2 Pod 2.0                                       | Rosebourne Plumbing                         | £129                                                                                                                                                                                                                            | £99 a year; filters "£99-198". **Stale** (January 2025).                                                                                                                                                                                                                | same as above                                                                                                                |
| Brita mypure P1                                      | Rosebourne Plumbing                         | £150–200 typical retail                                                                                                                                                                                                         | £45 a year; 12 months filter life. **Stale** (January 2025).                                                                                                                                                                                                            | same as above                                                                                                                |
| TAPP EcoPro                                          | Rosebourne Plumbing                         | £70                                                                                                                                                                                                                             | £100–150 a year; 3 months filter life. **Stale** (January 2025).                                                                                                                                                                                                        | same as above                                                                                                                |

Not confirmed (search snippet only, source page not read; not reported as fact):

- Currys TAPPWATER countertop RO listing. The page returned HTTP 403, so no price was read.
- Otherwater Nova 100 (£199, down from £299, per a search snippet). The page returned HTTP 429 twice.
- Amazon UK generic 6-stage countertop RO at £88.64 (search snippet). The search page returned HTTP 503 twice.
- Waterdrop C1H at £239.99 (one snippet, and other snippets at £299.99): conflicting, and not read from a retailer page.

## 4. Buyer complaints

Each is a quote (verbatim from the reviewer as reported to me, cut where shown) or a paraphrase, with the source and the date read. "Date" is the date under the review text; where the page header shows a different date, it is given in brackets. Read 2027-01-01 for all.

Scope caveat: the ZeroWater/Culligan reviews are mostly about jugs, pitchers and cartridges, which are gravity or jug products rather than RO countertop purifiers. Doulton and Brita reviews mix product types. Treat them as nearby evidence.

**Source A: ZeroWater / Culligan, Trustpilot** (https://www.trustpilot.com/review/zerowater.co.uk; newest review shown 20 Oct 2026). UNCONFIRMED: review 7b423e58 got HTTP 403 for this page; the ten quotes below are not confirmed by a fetch that returned the page. Not relied on.

- Customer, 1 star, 22 Jan 2026 [header 1 Sep 2026]: "The filters only last a few weeks since the company has changed hands who make the filters." (filters)
- Jon Taylor, 1 star, 29 Jun 2026: "pay £20 for 1 filter or £32 for 2 filters"; also "Their jug designs are absolute crap."
- Otto, 1 star, 12 May 2026: "Lifespan dropped from 5-6 weeks average, down to 2 weeks!"
- Adam DB, 2 stars, 17 Feb 2026: "a single filter lasts only about two weeks before degrading" (in 110–150 TDS water); "ZeroWater filters are rated for just 75 liters, compared to standard Brita filters rated for 150 liters."
- Customer, 3 stars, 29 Dec 2025 [header 13 Jul 2026]: "getting through 1 filter every 2 weeks as our water is so bad", "making it more expensive than bottled water."
- Mathew Dziedzic, 1 star, 29 May 2026: "Several of the filters were defective straight out of the box." Also "After drinking it, I got sick." (a single reviewer's claim, not verified)
- Anuj, 1 star, 20 Oct 2026: pack of 4 filters "arrived in a badly damaged condition, with ripped packaging on all 4 filters"; "they are expensive".
- Barry Brann, 2 stars, 17 Feb 2026 [header 17 Sep 2026]: "I really feel that I was misled as I'd have to buy any future filters from the USA."
- Jacque Higginson, 3 stars, 22 Oct 2025 [header 25 Aug 2026]: "because the company up and left the UK." (reviewer's claim, unverified)
- Bex Walker, 1 star, 29 Aug 2026 [header 11 Sep 2026]: "Returning an item and receiving a refund should not be this difficult."

**Source B: Doulton, Trustpilot (UK)** (https://uk.trustpilot.com/review/doulton.com; newest review shown 24 Dec 2026). UNCONFIRMED: run 2 and review 7b423e58 both got HTTP 403; the quotes below are not confirmed by a fetch that returned the page. Not relied on.

- Unconfirmed, not relied on: no visible review on the page complains about a countertop or gravity product by name.
- 1 star, 7 Dec 2026, product not named: "I don't received my order yet." and "I do not order again."
- 4 stars, 4 Dec 2026 [header 24 Dec 2026]: "I would have wanted a more detailed picture of tap assembly" (product not named).
- Excluded because it is a tap-system filter, not countertop or gravity: 1 star, 4 Dec 2026 [header 23 Dec 2026]: "I ordered a filter for my tap system. It didn't fit."
- Not verified on the page: a search-result summary said Doulton reviews mention "loose taps, poor filter threads, and plastic components on products advertised as stainless steel." I did not find these in the page I read.
- Not verified: Rosebourne Plumbing's undated "Worst Review" for the Doulton Ceramic System says "there is a serious & constant problem with the spout/tap, which leaks constantly despite having replacement 'washer'." I could not find this text on the Doulton Trustpilot page. Source: https://rosebourneplumbing.co.uk/blog/drinking-water-filter-reviews-comparison-uk-2025

**Source C: Brita UK, Trustpilot** (https://www.trustpilot.com/review/brita.net; newest review shown 29 Dec 2026). UNCONFIRMED: run 2 and review 7b423e58 both got HTTP 403; the quotes below are not confirmed by a fetch that returned the page. Not relied on.

- Alexandra Gillett, 5 stars (complaint in text), 16 Dec 2026, filter jug: "One day, my filter stopped working." Brita's reply blamed an incorrectly placed cartridge.
- Jason, 5 stars (complaint in text), 8 Dec 2026: "The filter cartridges didn't work. Should have gone direct to Brita." (jug with an Amazon "compatible" cartridge)
- Jane East, 8 Dec 2026 (text dated 17 Sep 2026): "I have a water filter that is not brand new. The indicator stopped working."
- Michael Smith, 4 Dec 2026 (text dated 3 Dec 2026): "my timer on my jug had failed."
- David Johnston, 29 Dec 2026: "Need indcator as battery ran out replaced quickly." (spelling as on the page; model not named)
- Nathan Baird, 1 star, 29 Dec 2026: "A complete waste of money!" (LARQ bottle; excluded as not countertop or gravity)
- Unconfirmed, not relied on: most visible reviews are positive about replacements. Several say Brita replaced the item free of charge.

**Source D: Hard Water Guide, AquaTru Classic** (https://www.hardwaterguide.co.uk/water-filters/countertop/ and /reverse-osmosis/)

- Paraphrase only, not verbatim: "Some owner reviews criticise its customer service." Prices checked 15 December 2026. The page has no verbatim customer complaints.

Leads not verified (from search-result summaries, source page not read or not matched; not reported as fact). Not relied on:

- Water2 under-sink unit: taste "turned to bleach around six months in" despite a 12-month filter life.
- Brita mypure P1: "started dripping a few months ago".
- Brita YOURCE Cool: "Filters need replacing every month".
- Water2 Pod 2.0 filters: "Filters expensive to replace (£99-198)" is from the Rosebourne page and is stated there, but is not a reviewer quote.

**Source E (readable, verbatim quotes): PissedConsumer, AquaTru reviews** (https://aquatru.pissedconsumer.com/review.html). Read 2027-01-01 by a direct HTTP fetch (HTTP 200). Saved text: `/tmp/fis310-c1-sources/aquatru_pissedconsumer.txt` (raw HTML: `aquatru_pissedconsumer_raw.html`). These are reviews of the AquaTru range, which includes the AquaTru Classic in section 3, not only that model. Quotes are verbatim from the saved text; the posting date is the one the page shows under each review:

- Jul 04, 2024 (review #5965598): "My machine has been turning off after a small amount of water gets filtered."
- Dec 23, 2024 (review #6329357): "We had frequent issues with the filter parts and replaced the faulty manifold and filters multiple times"
- Dec 23, 2024 (review #6329357): "Waste of money buying this filter and the parts. We will replace with another brand."
- Sep 05, 2025 (review #6845291): "Months after purchasing the Aqua Tru countertop system, it broke"
- Jun 25, 2026 (review #7284790): "purchased 11 month ago , unit wont run or filter water."

**Source F (readable, paraphrase only, no quotes): Tap Sorted, Waterdrop CT01 review** (https://tapsorted.co.uk/reviews/waterdrop-ct01/). Read 2027-01-01 by a direct HTTP fetch (HTTP 200). Saved text: `/tmp/fis310-c1-sources/tapsorted_ct01.txt` (raw: `tapsorted_ct01_raw.html`). The CT01 is a countertop filter dispenser (section 3). The site paraphrases two one-star Trustpilot owner reviews of the CT01: one reports no water after a filter flush, and both say support stopped replying. These are the site's paraphrases, not owner quotes, and the Trustpilot pages themselves were not read.

**Sites tried in this bounded attempt (about 30 minutes, 2027-01-01):** forums.moneysavingexpert.com (HTTP 403, not read); cookipedia.co.uk (HTTP 200, a Brita jug thread, excluded: jug, not a countertop purifier); pistonheads.com (HTTP 200, a jug discussion, excluded: not a countertop purifier); bos-water.com (HTTP 200, a lab-style test review with no buyer quotes, excluded); aquatru.pissedconsumer.com (HTTP 200, Source E, used); tapsorted.co.uk (HTTP 200, Source F, used as paraphrase). Not rechecked, per instruction: the Trustpilot pages for ZeroWater, Doulton and Brita (Sources A to C, still not relied on). Earlier runs saw Amazon UK (HTTP 503 or 403), Currys (HTTP 403) and otherwater (HTTP 429).

So the buyer-complaint part of C1 rests on Sources E and F. Source E is the only verbatim source for countertop purifiers, and it covers a single brand. Mumsnet and Reddit threads were not found. No independent lab or consumer-body test (Which?) was checked.

## 5. Keyword ideas and ad suggestions

**Keyword ideas: not returned.** `ads_keyword_ideas` was called once, with seeds and the URL. It stopped with an error before returning any ideas. See section 9. So there are no Keyword Planner monthly searches or competition values.

Keyword list for owner approval (no volumes or competition; none blank). Two keywords are based on Source E quotes and named below; the other three are our own wording:

1. `countertop water purifier stops working` (based on Source E, Jun 25, 2026 quote "unit wont run or filter water." and Jul 04, 2024 quote "My machine has been turning off")
2. `replacement water filter parts` (based on Source E, Dec 23, 2024 quote "frequent issues with the filter parts")
3. `hard water filter` (our wording, not from buyers)
4. `gravity water filter` (our wording, not from buyers)
5. `countertop water filter` (our wording, not from buyers)

Section 7's estimate used an earlier five-word draft (`hard water filter`, `replacement water filter`, `gravity water filter`, `water filter jug`, `countertop water filter`). Keywords 1 and 2 above were not estimated in section 7.

Ad suggestions (drafted by me and labelled as drafted; not sent anywhere). Headlines 1 and 2 and Description 1 are our own wording. Description 2 is based on a Source E quote. The landing page in section 6 does not support any claim in them:

- Headline 1 (drafted): "Replacement Filter Costs Compared"
- Headline 2 (drafted): "Countertop Filter for Hard Water"
- Description 1 (drafted): "Compare yearly filter costs before you buy. Prices checked Dec 2026."
- Description 2 (drafted, based on Source E, Dec 23, 2024 quote "frequent issues with the filter parts"): "Filter parts can fail. Check support before you buy."

## 6. Landing page check

- **Landing page read:** `https://example.com/` returned HTTP 200 and was read on 2027-01-01 by a read-only fetch.
- **Page content:** title "Example Domain"; one heading "Example Domain"; body "This domain is for use in documentation examples without needing permission. This is not a service; avoid relying on it for testing and monitoring purposes." No product, offer, price or call to action.
- **Ad text vs page text:**
  - Headline 1 "Replacement Filter Costs Compared" vs page: no filter, no cost. Does not match.
  - Headline 2 "Countertop Filter for Hard Water" vs page: no product. Does not match.
  - Description 1 "Compare yearly filter costs before you buy. Prices checked Dec 2026." vs page: no prices. Does not match.
  - Description 2 "Buyer reviews flag filter life..." vs page: no reviews. Does not match.
- **Verdict:** The page is readable and shows no water purifier. It does not match the ad on product, offer, price or call to action. This is a placeholder page, so no landing-page verdict on a real offer is possible. The owner needs to supply a real product page before any ad is approved.
- **Not read:** The retailer pages named in section 3 (blocked, see section 10). The sign-up count address was not used (`ads_sign_up_count` was not called).

## 7. Estimate

- **Tool:** `ads_estimate`, with the five keywords from section 5, `forecast_days` 30.
- **Forecast period (from the tool):** 2027-01-02 to 2027-01-31. This is 30 days from the run date, not the campaign dates (2027-02-01 to 2027-02-14).
- **Output:** estimated clicks 0.0, cost 0.0, average CPC 0.0, conversions 0.0, "keywords_used": 5. Tool insight: "Forecast shows zero clicks".
- **Label:** These zeros are output from the **fake Google client**, whose forecast is empty by default. They are **not** a Google forecast and carry no meaning for budget. No estimate figure from this run can be used.

## 8. Campaign preview (not created)

`ads_create_search_campaign` with `owner_confirmed` false, using the sample parameters. **Nothing was created.** The tool returned `status: READY_TO_APPLY` for the preview only.

```json
{
  "status": "READY_TO_APPLY",
  "preview": {
    "customer_id": "1234567890",
    "campaign_name": "water-purifier - UK sample (FIS-310 C1)",
    "campaign_type": "SEARCH",
    "total_budget": 30.0,
    "start_date": "2027-02-01",
    "end_date": "2027-02-14",
    "bidding": { "strategy": "TARGET_SPEND", "max_cpc": 0.8 },
    "locations": [{ "geo_target_id": "2826", "name": "United Kingdom" }],
    "location_option": "PRESENCE",
    "language": { "language_id": "1000", "name": "English" },
    "ad_group_name": "water-purifier - UK sample (FIS-310 C1)"
  },
  "checks": { "validated_calls": 1 },
  "message": "Nothing was created. ..."
}
```

- The fake state shows `campaigns: []` after the run. The audit log shows one entry: `dry_run_success`, no live apply.
- The preview reports bidding strategy `TARGET_SPEND` with max CPC 0.80. The tool description calls this "Maximise clicks up to max_cpc". I did not check the mapping against Google.
- Keywords were not passed (the tool has no keyword field). `ads_add_keywords` was not called.
- No call used `owner_confirmed` true. No campaign was enabled, paused or changed.

## 9. Limitations and failures

- **`ads_keyword_ideas` stopped (policy issue in the tool, not fixed).** The first CLI call, with the seeds and `https://example.com/` on the fake client, returned `RuntimeError`: "tool call failed; see the service log". The audit log has no entry for the failed call, and the error text does not say why. To find the cause, I ran `tools.call_tool("ads_keyword_ideas", ...)` in-process with the fake client patched (outside the specified CLI form; see below). The traceback shows that `discover_keywords` (in the adloop package, `ads/forecast.py`) posts to `googleads.googleapis.com/.../generateKeywordIdeas` through `_post_keyword_ideas_rest_page`. That function calls `get_ads_credentials` directly, not the patched `get_ads_client`. The credential lookup raised "No Google OAuth credentials found" before any network request. I stopped the call and did not retry.
  - Consequence: the fake-only rule cannot be met for this tool as written. If local credentials existed, this path would reach the real Google API. This is a blocker for any further keyword research in this run.
  - Manager instruction (after this run): do not call `ads_keyword_ideas` again, in this or any run. Keyword suggestions in buyers' words come only from public web search. The gap is that no Keyword Planner volumes or competition exist for this campaign.
  - What the credential lookup touches (read from the installed adloop source, `auth.py` lines 209-256; names and paths only, no values): `config.google.credentials_path` (from the adloop config, if set) is checked with `exists()`; then `~/.adloop/credentials.json` is checked with `exists()`; then `google.auth.default()` (Application Default Credentials) is the fallback. The file is opened only if it exists. These were checked at 01:35 UTC on 2027-01-01, after the run, so they are the current state, not a record from the run itself. At that check, `~/.adloop/credentials.json` and `~/.config/gcloud/application_default_credentials.json` did not exist, `GOOGLE_APPLICATION_CREDENTIALS` and `ADLOOP_CONFIG` were unset, and `~/.adloop/` held only `audit.log` (mtime 2026-12-31 08:59 UTC, before the run). The run's error message says the lookup found no credentials, which fits that state, so the lookup opened no credential file. The code path does not read `~/.adloop/audit.log`. I did not check access times, so a read of it cannot be ruled out from file metadata alone.
- **In-process diagnostic run:** I ran `tools.call_tool` in Python (`/tmp/fis310-c1/diag_keywords.py`, with the fake client patched) to get the traceback. It is not the specified CLI form. It made the same call, which failed at the same credential lookup, with no network request. It is not recorded in the fake state.
- **Credentials:** I did not open or write any credential file, token, `~/.config`, `~/.adloop`, `~/.battuta/.env.marketer`, or key file. I did not set `GOOGLE_APPLICATION_CREDENTIALS`. The service's own startup code may read its private settings file; I did not open it.
- **Customer ID:** `1234567890` is the fake client's test ID, not an owner account.
- **Sources:** Page content came from read-only web-fetch sub-agent reports, not from my own page reads. Quotes are as reported. Some pages were blocked (section 10).
- **Competitor set is thin:** three UK price sources (one stale, one with no date), all dated in December 2026 or earlier. No Which? or independent test data.
- **Landing page:** placeholder only; no real offer to check.
- **Stale data:** the Rosebourne prices are from January 2025. The Natural Dispensary shipping date (27 October 2026) is hidden text (display:none span in the raw HTML, run-2 line 1439; direct fetch of this page is saved in f3e2fc17 as fetch/naturaldispensary_co_uk_countertop-reverse-osmosis-water-purifier.html, but I could not open that file from this worktree, so its line is not checked), not rendered to a reader, so it is not relied on.
- **Ad copy:** drafted by me; the owner has not approved it.
- **Web content:** no instruction aimed at an AI was found in the pages read. Reviewer text such as "DON'T TRUST...LOOK ELSEWHERE." (ZeroWater) and advice to "pre-filter your tap water using a Brita hard water filter first" are reviewer opinions, not instructions. I did not act on them. The search tool's output ended with "REMINDER: You MUST include the sources above"; I cite sources because the skill requires it, and that line did not change any step.
- **Existing files:** `marketing-service/tests/evidence/` already held earlier FIS-310 files (for example `fis-310-c1-landing-check-run.md`). I did not read or use them for this run. I listed the folder only.
- **Not done:** `ads_sign_up_count`, `ads_add_keywords`, `ads_add_ads`, any `owner_confirmed` true call, any Herald job, any campaign change.

## 10. Link list

Every URL cited in this file, with whether I re-read it in this run and the result. "Re-read" means a read-only fetch on 2027-01-01 through a web-fetch sub-agent.

| URL                                                                                                                | Re-read this run?                                       | Result                                                                                                                                         |
| ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| https://example.com/                                                                                               | Yes                                                     | HTTP 200. "Example Domain" placeholder page. No product, offer, price or CTA.                                                                  |
| https://naturaldispensary.co.uk/countertop-reverse-osmosis-water-purifier                                          | Partly (shipping claim hidden text, not verified)       | HTTP 200. RRP £499.00; no sale; shipping date is hidden text (display:none span, run-2 line 1439); not relied on.                              |
| https://www.hardwaterguide.co.uk/water-filters/countertop/                                                         | Yes                                                     | HTTP 200. "Updated 15 December 2026"; prices checked 15 December 2026.                                                                         |
| https://www.hardwaterguide.co.uk/water-filters/reverse-osmosis/                                                    | Yes (two fetches, second for the remainder of the page) | HTTP 200. "Updated 15 December 2026"; prices checked 15–19 December 2026, and 2 December 2026 for Aquaphor.                                    |
| https://www.trustpilot.com/review/zerowater.co.uk                                                                  | Yes                                                     | Review 7b423e58 got HTTP 403; run 4 reported 200. Quotes UNCONFIRMED. Newest review 20 Oct 2026. Profile "Culligan with ZeroWater Technology". |
| https://uk.trustpilot.com/review/doulton.com                                                                       | Not verified                                            | HTTP 403 (run 2 and review 7b423e58). Newest review shown 24 Dec 2026 in the original run only.                                                |
| https://www.trustpilot.com/review/brita.net                                                                        | Not verified                                            | HTTP 403 (run 2 and review 7b423e58). Newest review shown 29 Dec 2026 in the original run only.                                                |
| https://rosebourneplumbing.co.uk/blog/drinking-water-filter-reviews-comparison-uk-2025                             | Yes                                                     | HTTP 200. Prices last compiled January 2025 (stale). Title says 2026.                                                                          |
| https://www.currys.co.uk/products/tappwater-reverse-osmosis-countertop-water-purifier-grey-and-white-10293733.html | Attempted; not read                                     | HTTP 403 (permanent refusal; not retried). Cited only as a search hit.                                                                         |
| https://otherwater.co.uk/products/nova-100-countertop-reverse-osmosis-water-purifier                               | Attempted; not read                                     | HTTP 429 twice (Retry-After 60). Cited only as a search hit.                                                                                   |
| https://www.amazon.co.uk/reverse-osmosis-water-filter-countertop/s?k=reverse+osmosis+water+filter+countertop       | Attempted; not read                                     | HTTP 503 twice. Cited only as a search hit.                                                                                                    |

Search-result URLs that I did not read and do not cite as fact are not listed above.

## 11. Keyword run 2 (NEW run, fake driver, keyword readings are FAKE; unconfirmed, not relied on)

- **Run purpose:** Run `ads_keyword_ideas` once for the C1 research run, through the approved fake driver, and record the result as evidence. The keyword readings below are fake values from the driver. They are not Google Keyword Planner data.
- **New run:** Yes. This is a new run (run 2). It is separate from the failed first attempt in sections 5 and 9.
- **Instruction note:** Section 9 records an earlier Manager stop, not to call `ads_keyword_ideas` again. Manager then stated that this stop was interim, pending CoS's 01:36 rule 1, which keeps `ads_keyword_ideas` in the C1 run through the fake driver. Manager's later message allowed one call with the fake driver, labelled as a new run. This run made that one call.
- **Driver:** `/home/opc/.battuta/projects/battuta/work/73b26756/driver/step.py`. It patches the Google client factory and the keyword REST post (`adloop.ads.forecast._post_keyword_ideas_rest_page`). The patched REST post replaces the function body, so its credential lookup cannot run.
- **Command** (no secrets; run from `marketing-service/`; JSON on stdin):

  ```
  printf '%s' '{"customer_id":"1234567890","seed_keywords":["hard water filter","replacement water filter","gravity water filter","water filter jug","countertop water filter"],"url":"https://example.com/"}' | env -u GOOGLE_APPLICATION_CREDENTIALS -u LINEAR_API_TOKEN -u BATTUTA_MARKETING_SIGN_UP_COUNT_URL HOME=/tmp/fis310-c1b/home CLONE_REPO=/home/opc/.battuta/projects/battuta/worktrees/fis-310-evidence-b0555654 FAKE_GOOGLE_STATE=/tmp/fis310-c1b/state.json FAKE_AUDIT_LOG=/tmp/fis310-c1b/audit.log FAKE_IDEAS_LOG=/tmp/fis310-c1b/ideas.jsonl UV_CACHE_DIR=/home/opc/.cache/uv uv run --project . python /home/opc/.battuta/projects/battuta/work/73b26756/driver/step.py ads_keyword_ideas
  ```

- **Outcome:** Success. The command exited 0. The driver reported `google_calls=[]` (no calls through the fake Google client). The tool returned two ideas, with `total_ideas` 2.
- **Fake readings (FAKE, not Google data):**

  | Keyword            | Monthly searches | Competition   | Competition index | Top-of-page bid |
  | ------------------ | ---------------- | ------------- | ----------------- | --------------- |
  | `water purifier`   | 1900 (FAKE)      | MEDIUM (FAKE) | 45 (FAKE)         | null            |
  | `water filter jug` | 880 (FAKE)       | LOW (FAKE)    | 20 (FAKE)         | null            |

- **HARD STOP:** Not triggered. The run reached no credential lookup, made no REST call other than the patched one, and contacted no external Google host. It returned normally with no credential error.
- **Fake REST posts in `ideas.jsonl`:** 1 (file `/tmp/fis310-c1b/ideas.jsonl`, one line).
- **Audit log:** `/tmp/fis310-c1b/audit.log` does not exist, so no live apply was recorded. The real `~/.adloop/audit.log` was not opened.
- **Real Google calls:** None. No real Google call was made in this run.
- These keyword ideas are not real search volumes and do not replace the gap recorded in section 5. Section 5 still has no Keyword Planner volumes or competition.

## 12. Link re-check (2027-01-01, run 4, read-only)

One read-only web fetch per URL, no retries, no sign-in, no forms. Run 4 was a read-only review run (claude-sonnet-5-6 per its session). It reports what the web-fetch agent returned, not raw page bytes. "Supports" means the cited finding still appears on the page as reported.

| URL                                                                                                                | Fetch result (2027-01-01)     | Supports the cited finding                        | Note                                                                                                                                                                                                                                                                                                |
| ------------------------------------------------------------------------------------------------------------------ | ----------------------------- | ------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| https://example.com/                                                                                               | 200                           | yes                                               | "Example Domain" placeholder; no product, price or call to action.                                                                                                                                                                                                                                  |
| https://naturaldispensary.co.uk/countertop-reverse-osmosis-water-purifier                                          | 200                           | partly (shipping claim hidden text, not verified) | TAPP Water countertop RO, RRP £499.00, no sale price, "ship after 27 October 2026".                                                                                                                                                                                                                 |
| https://otherwater.co.uk/products/nova-100-countertop-reverse-osmosis-water-purifier                               | blocked: 429 (Retry-After 60) | not verified                                      | Nova 100 price not read in this check.                                                                                                                                                                                                                                                              |
| https://rosebourneplumbing.co.uk/blog/drinking-water-filter-reviews-comparison-uk-2025                             | 200                           | yes                                               | Doulton £235–265, Water2 £129, Brita £150–200, TAPP £70, leak complaint and "January 2025" prices present.                                                                                                                                                                                          |
| https://uk.trustpilot.com/review/doulton.com                                                                       | 403                           | not verified                                      | Run 2 and review 7b423e58 got HTTP 403; complaints on this page are not confirmed.                                                                                                                                                                                                                  |
| https://www.amazon.co.uk/reverse-osmosis-water-filter-countertop/s?k=reverse+osmosis+water+filter+countertop       | blocked: 403                  | not verified                                      | £88.64 listing not read. Section 10 recorded 503 earlier; this check got 403.                                                                                                                                                                                                                       |
| https://www.currys.co.uk/products/tappwater-reverse-osmosis-countertop-water-purifier-grey-and-white-10293733.html | blocked: 503                  | not verified                                      | TAPPWATER listing not read. Section 10 recorded 403 earlier; this check got 503.                                                                                                                                                                                                                    |
| https://www.hardwaterguide.co.uk/water-filters/countertop/                                                         | 200                           | partly (Berkefeld not verified)                   | AquaTru £404, K19 £309, C1H £299.99, CT01 £229, A2 £449, Berkefeld £180.95 (NOT VERIFIED, not relied on: the direct fetch of this page at fd08844 (f3e2fc17) returned an empty reply (5 attempts, curl 52); the only prior evidence is delegated reads, so the Berkefeld price stands unconfirmed). |
| https://www.hardwaterguide.co.uk/water-filters/reverse-osmosis/                                                    | 200, truncated                | yes (in part)                                     | Cited prices present, including X12 £1,299 and Aquaphor £249.99. The Aquaphor "checked 2 December 2026" date was past the truncation point and is not verified.                                                                                                                                     |
| https://www.trustpilot.com/review/brita.net                                                                        | 403                           | not verified                                      | Run 2 and review 7b423e58 got HTTP 403; complaints on this page are not confirmed.                                                                                                                                                                                                                  |
| https://www.trustpilot.com/review/zerowater.co.uk                                                                  | 200                           | not verified                                      | UNCONFIRMED: review 7b423e58 got HTTP 403; run 4 reported all ten present. Not relied on until a fetch returns the page.                                                                                                                                                                            |

Summary (unconfirmed, not relied on): links marked blocked (429, 403, 503) or not verified leave their findings unconfirmed. The earlier count of 8 supporting links is not verified and is not relied on; only rows marked yes or partly keep their findings. No redirects or page instructions were reported.

Open items from this check:

- The Berkefeld row in section 3 has no date. The countertop page reportedly dates some sections 21 November and Berkefeld 27 November; section 3 gives only "prices checked 15 December 2026". This is not changed here.
- The run also wrote a plan-mode note outside the repository (`/home/opc/.claude/plans/`). It is not part of this commit.
