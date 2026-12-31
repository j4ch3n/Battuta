---
name: search-test
description: Use when drafting a Google Ads search test for an assignment: search keywords, a budget estimate and a dry-run campaign draft for the owner to review. Draft only; it never changes the live account.
---

# Search test draft

## Objective

Turn a product, offer and budget into a reviewable Google Ads Search test: keyword ideas, a cost estimate and a campaign draft the owner can read. The output is a draft. Launching it is a separate, owner-approved step outside this skill.

## Steps

1. Confirm the inputs from the assignment: the product or offer, the landing page address, the total budget, the start and end dates (3 to 90 days apart), and the maximum cost per click. Name any missing input in your report instead of guessing it.
2. `ads_keyword_ideas` with seed keywords, the landing page address, or both. Keep the ideas that fit the offer, with their monthly searches and competition.
3. `ads_estimate` for the chosen keywords over the test period. Report the forecast clicks, cost and conversions as Google's forecast, not as results.
4. `ads_create_search_campaign` as a dry run with the total budget, dates, maximum cost per click and keywords. It returns a `plan_id` and a preview. Report the `plan_id` and the preview.
5. Stop. Report the draft to Manager with the keyword list, the estimate and the preview.

## Rules

- Never propose blank keywords. Drop any empty or whitespace-only entry before you report the list.
- Never call a tool that changes the live account. This skill uses keyword ideas, the estimate and the dry-run campaign draft only.
- Stop after the draft. Do not apply the plan, enable it, or raise its budget, even when the assignment seems to ask for it. Those need the owner's yes in chat, so report them to Manager as a request.
- A forecast is not a result. Say so in the report.
