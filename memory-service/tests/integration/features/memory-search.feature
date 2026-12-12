Feature: memory_search orchestrates long-term memory, web passages and snippets
  # Similarities and reranker scores are designed numbers: a memory, passage or snippet with similarity s to the
  # question has cosine s with it. Results follow the designed order, not the model's.

  Scenario: All three sources answer one question
    Given a long-term memory "Acme Ltd paid the invoice" in project "mocktest" with similarity 0.9
    And a web passage "Acme pricing page lists annual terms" from "Pricing" with similarity 0.8
    And a snippet "Acme contract renewal notes" with similarity 0.85
    When memory_search asks "Who hired us" with snippets
    Then the results come from "memory" and "ephemeral"
    And the snippets are "Acme contract renewal notes"
    And the sources report "memories" as "ok"
    And the sources report "ephemeral" as "ok"
    And the sources report "snippets" as "ok"

  Scenario: Sources run at the same time
    Given the memory and web sources wait for each other
    And a long-term memory "Acme Ltd paid the invoice" in project "mocktest" with similarity 0.9
    And a web passage "Acme pricing page lists annual terms" from "Pricing" with similarity 0.8
    When memory_search asks "Who hired us"
    Then the results come from "memory" and "ephemeral"
    And the sources report "memories" as "ok"
    And the sources report "ephemeral" as "ok"

  Scenario: A failing web source does not stop the memories
    Given a long-term memory "Acme Ltd paid the invoice" in project "mocktest" with similarity 0.9
    And a web passage "Acme pricing page lists annual terms" from "Pricing" with similarity 0.8
    And the web source raises an error
    When memory_search asks "Who hired us"
    Then the sources report "ephemeral" as "unavailable"
    And the sources report "memories" as "ok"
    And the result labels are "Acme Ltd paid the invoice"
    And the status is not "no_match"

  Scenario: Five memories are held, then three are reranked
    Given a long-term memory "Billing note one" in project "mocktest" with similarity 0.95
    And a long-term memory "Billing note two" in project "mocktest" with similarity 0.9
    And a long-term memory "Billing note three" in project "mocktest" with similarity 0.85
    And a long-term memory "Billing note four" in project "mocktest" with similarity 0.8
    And a long-term memory "Billing note five" in project "mocktest" with similarity 0.75
    And a long-term memory "Billing note six" in project "mocktest" with similarity 0.7
    And a long-term memory "Billing note seven" in project "mocktest" with similarity 0.65
    And a long-term memory "Billing note eight" in project "mocktest" with similarity 0.6
    And the reranker scores "Billing note six" 0.4
    And the reranker scores "Billing note seven" 0.9
    And the reranker scores "Billing note eight" 0.6
    When memory_search asks "Who hired us"
    Then the held results are "Billing note one, Billing note two, Billing note three, Billing note four, Billing note five" and the reranked results are "Billing note seven, Billing note eight, Billing note six"
    And the response reports reranked "true"
    And there are at most 8 results

  Scenario: Reranked memories below the score floor are dropped
    Given a long-term memory "Billing note one" in project "mocktest" with similarity 0.9
    And a long-term memory "Billing note two" in project "mocktest" with similarity 0.85
    And a long-term memory "Billing note three" in project "mocktest" with similarity 0.8
    And a long-term memory "Billing note four" in project "mocktest" with similarity 0.75
    And a long-term memory "Billing note five" in project "mocktest" with similarity 0.7
    And a long-term memory "Billing note six" in project "mocktest" with similarity 0.6
    And a long-term memory "Office kettle broke" in project "mocktest" with similarity 0.5
    And a long-term memory "Parking permit lapsed" in project "mocktest" with similarity 0.4
    And the reranker scores "Billing note six" 0.5
    And the reranker scores "Office kettle broke" -0.2
    And the reranker scores "Parking permit lapsed" 0.0
    When memory_search asks "Who hired us"
    Then the result labels are "Billing note one, Billing note two, Billing note three, Billing note four, Billing note five, Billing note six"

  Scenario: The chosen project ranks first and other projects are marked
    Given a long-term memory "Billing note one" in project "mocktest" with similarity 0.8
    And a long-term memory "Ledger note one" in project "linth" with similarity 0.8
    When memory_search asks "Who hired us" for project "mocktest"
    Then the result labels are "Billing note one, Ledger note one"
    And the result "Billing note one" has scope "chosen" in project "mocktest"
    And the result "Ledger note one" has scope "other" in project "linth"

  Scenario: A reranker that overruns the budget leaves the memories held
    Given a long-term memory "Billing note one" in project "mocktest" with similarity 0.9
    And a long-term memory "Billing note two" in project "mocktest" with similarity 0.85
    And a long-term memory "Billing note three" in project "mocktest" with similarity 0.8
    And a long-term memory "Billing note four" in project "mocktest" with similarity 0.75
    And a long-term memory "Billing note five" in project "mocktest" with similarity 0.7
    And a long-term memory "Billing note six" in project "mocktest" with similarity 0.65
    And the reranker takes longer than the rerank budget
    When memory_search asks "Who hired us"
    Then the held results are "Billing note one, Billing note two, Billing note three, Billing note four, Billing note five" and the reranked results are ""
    And the response reports reranked "false"
    And the status is "ok"

  Scenario: Snippets are capped at two and only positive ones return
    Given a snippet "Lease terms summary" with similarity 0.9
    And a snippet "Parking rules summary" with similarity 0.8
    And a snippet "Kitchen rota summary" with similarity 0.7
    And a snippet "Tax calendar summary" with similarity -0.3
    When memory_search asks "Who hired us" with snippets
    Then the snippets are "Lease terms summary, Parking rules summary"

  Scenario: Snippets are not searched unless asked
    Given a snippet "Lease terms summary" with similarity 0.9
    When memory_search asks "Who hired us"
    Then the snippets are empty
    And the sources do not include "snippets"
