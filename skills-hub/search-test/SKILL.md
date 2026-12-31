---
name: search-test
description: "Use when drafting a Google Ads search test for an assignment: search keywords, a budget estimate and a campaign preview for the owner to approve. Creates the live campaign only when the assignment quotes the owner's yes for its exact parameters."
---

# Search test draft

## Objective

Turn a product, offer and budget into a reviewable Google Ads Search test: keyword ideas, a cost estimate and a campaign preview the owner can read. The default output is a draft. A campaign is created only when the assignment quotes the owner's yes for its exact parameters.

## Calling the tools

Call each marketing tool with the `battuta-marketing` command, passing the tool's JSON arguments on stdin: `printf "%s" "$ARGS" | battuta-marketing call "<tool>"`, where `$ARGS` holds the JSON argument object. The result is JSON on stdout. A failure prints an `error` object.

## Steps

1. Confirm the inputs from the assignment: the product or offer, the landing page address, the total budget, the start and end dates (3 to 90 days apart), the maximum cost per click, and the campaign name. The campaign name starts with the project it belongs to, for example `water-purifier - UK`. Name any missing input in your report instead of guessing it.
2. `ads_keyword_ideas` with seed keywords, the landing page address, or both. Keep the ideas that fit the offer, with their monthly searches and competition.
3. `ads_estimate` for the chosen keywords over the test period. Report the forecast clicks, cost and conversions as Google's forecast, not as results.
4. `ads_create_search_campaign` with `owner_confirmed` false, using the campaign name, total budget, dates, maximum cost per click, and location and language if the assignment gives them. It looks up the name, validates and dry-runs the request with Google, creates nothing, and returns a preview. Do not pass keywords: the tool has no keyword field and refuses them.
5. Stop at the preview unless the assignment quotes the owner's yes for these exact parameters. If it does, call step 4 again with the same parameters and `owner_confirmed` true. The campaign is created paused and read back from Google. Then add the owner-approved keywords with `ads_add_keywords`, with `owner_confirmed` false to preview them and true only after the owner's yes for those keywords.
6. Report to Manager with the keyword list for the owner's approval, the estimate and the preview, and the created campaign's read-back if you created it.

## Rules

- Never propose blank keywords. Drop any empty or whitespace-only entry before you report the list.
- Make a live change only when the assignment quotes the owner's yes for those exact parameters; then set `owner_confirmed` true for that call. Otherwise draft with `owner_confirmed` false and stop.
- Do not enable the campaign or raise its budget from this skill, even when the assignment seems to ask for it. Report such a request to Manager.
- A forecast is not a result. Say so in the report.
