Feature: Captured web content is available through memory recall
  Scenario: A TypeScript capture reaches both memory endpoints
    Given an isolated memory service with a deterministic embedder
    When the TypeScript capture client sends a web result
    Then both memory endpoints recall the captured passage
