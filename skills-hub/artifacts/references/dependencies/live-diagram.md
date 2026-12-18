# live-diagram

Select `--vendor live-diagram` for node and edge state, badges and controlled replay on
flowcharts and state machines. Mermaid is included. Sequence and class diagrams are not
supported. This renders state; it does not execute workflows.

## Data

Diagram source text and timeline events, both written by the author. See [capabilities](../capabilities.md).

## Static page

Init with `--vendor live-diagram`. It links `vendor/live-diagram.css` and `vendor/mermaid.css`.

```html
<div id="diagram" class="artifact-live-diagram" style="height: 24rem"></div>
```

```js
import mermaid from "mermaid";
import { LiveDiagram, mermaidRenderer } from "live-diagram";

const diagram = new LiveDiagram({
  mount: "#diagram",
  graph: "flowchart LR\nReceiver --> Worker",
  renderer: mermaidRenderer({ mermaid, config: { securityLevel: "strict" }, svgLabels: true }),
  controls: true,
});
const timeline = diagram.timeline([
  { t: 0, node: "Receiver", state: "success" },
  { t: 1000, node: "Worker", state: "success" },
]);
```

## App

```tsx
import { useEffect, useRef } from "react";

// In TypeScript, pass the graph as an object; the typings do not accept Mermaid source text.
const graph = {
  direction: "LR" as const,
  nodes: { Receiver: "Receiver", Worker: "Worker" },
  edges: [{ from: "Receiver", to: "Worker" }],
};

export function ReceiverFlow() {
  const mountRef = useRef<HTMLDivElement>(null);
  const diagramRef = useRef<{ destroy(): void } | null>(null);
  const timelineRef = useRef<{ step(): void; reset(): void } | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([import("mermaid"), import("live-diagram")]).then(([mermaid, ld]) => {
      if (cancelled || !mountRef.current) return;
      const diagram = new ld.LiveDiagram({
        mount: mountRef.current,
        graph,
        renderer: ld.mermaidRenderer({
          mermaid: mermaid.default,
          config: { securityLevel: "strict" },
          svgLabels: true,
        }),
        controls: true,
      });
      diagramRef.current = diagram;
      timelineRef.current = diagram.timeline([
        { t: 0, node: "Receiver", state: "success" },
        { t: 1000, node: "Worker", state: "success" },
      ]);
    });
    return () => {
      cancelled = true;
      diagramRef.current?.destroy();
      diagramRef.current = null;
      timelineRef.current = null;
    };
  }, []);

  return (
    <section>
      <div ref={mountRef} className="artifact-live-diagram" style={{ height: "24rem" }} />
      <button type="button" onClick={() => timelineRef.current?.step()}>Next event</button>
      <button type="button" onClick={() => timelineRef.current?.reset()}>Reset replay</button>
    </section>
  );
}
```

Use `patch({ Worker: { state: 'running', badge: 'Illustrative' } })` for authored status
changes, and edge IDs such as `Receiver->Worker` for edge state. `seek(ms)` scrubs
backward and forward; `pause()` stops playback.

## Rules

- Keep a meaningful static state and labeled keyboard controls. Do not autoplay.
- Honor reduced motion in CSS and in authored playback.
- Destroy the diagram when its mount is removed.
- For overlays, create DOM elements and set `textContent`. Never insert untrusted HTML.
- On failure, keep the text explanation, check the imports and renderer config, and report
  the verification as unavailable. Do not switch to looser security.
- Using live-diagram with other libraries: see [interactions](../interactions.md).
