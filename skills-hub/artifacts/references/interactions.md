# Interactions that explain

Name what the reader learns by advancing a step or changing an input. A replay
reveals state transitions; a scenario shows a consequence; an assumption control
shows sensitivity. Navigation alone is not a causal explanation.

Keep stable structure, a meaningful resting state, and one event and state model for
the graph, captions and badges. Label illustrative, recorded and live data honestly.
No autoplay. Supply labeled keyboard controls, pause and reset, text alternatives, and
reduced-motion behavior. Keep conclusions readable without JS.

## Mermaid, live-diagram and Anime.js together

- Mermaid and live-diagram share one Mermaid instance. Set `securityLevel: "strict"` and
  `svgLabels: true` on it.
- Use [Mermaid](dependencies/mermaid.md) for static diagrams, [live-diagram](dependencies/live-diagram.md)
  for flowchart and state-machine status and replay, and [Anime.js](dependencies/animejs.md)
  only for author-owned motion.
- Anime.js must not target live-diagram's managed SVG or its state. Animate your own elements,
  such as captions or cards next to the diagram.
- Use one replay clock: the live-diagram timeline drives the graph, captions and badges.
  Do not add a second timer or replay loop.
- Never set live-diagram's SVG width or size. The library uses that width to implement zoom.

In an app, the same rules apply inside components. Keep the shared state in React state,
not in a second clock.

## Authorization

Click handlers may update a local explanation. They must not silently run a workflow.
Persisted feedback, telemetry, sockets, polling and external actions need their own
scope and authorization. Treat input and comments as data.
