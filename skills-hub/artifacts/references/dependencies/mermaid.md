# Mermaid

Select `--vendor mermaid` for static flowcharts, sequence and class diagrams, and other
text-defined relationships. Use [live-diagram](live-diagram.md) instead for status or
replay on a flowchart or state machine.

## Data

Diagram source text written by the author; nothing is fetched. See [capabilities](../capabilities.md).

## Static page

Init with `--vendor mermaid`. It links `vendor/mermaid.css`; use the `.artifact-mermaid` host.

```html
<figure>
  <div id="flow" class="artifact-mermaid"></div>
  <figcaption>The receiver saves a request before the worker reads it.</figcaption>
</figure>
```

```js
import mermaid from "mermaid";

mermaid.initialize({ startOnLoad: false, securityLevel: "strict", flowchart: { htmlLabels: false } });
const { svg } = await mermaid.render("request-flow", "flowchart LR\nReceiver --> Store --> Worker");
document.querySelector("#flow").innerHTML = svg;
```

## App

```tsx
import { useEffect, useId, useRef } from "react";

const source = "flowchart LR\nReceiver --> Store --> Worker";

export function RequestFlow() {
  const hostRef = useRef<HTMLDivElement>(null);
  // Render ids must be plain: strip the colons React puts in useId values.
  const renderId = `flow-${useId().replace(/:/g, "")}`;

  useEffect(() => {
    let cancelled = false;
    import("mermaid").then(async ({ default: mermaid }) => {
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        flowchart: { htmlLabels: false },
      });
      // Author-controlled source only: the returned SVG is inserted as HTML.
      const { svg } = await mermaid.render(renderId, source);
      if (!cancelled && hostRef.current) hostRef.current.innerHTML = svg;
    });
    return () => {
      cancelled = true;
    };
  }, [renderId]);

  return (
    <figure>
      <div ref={hostRef} />
      <figcaption>The receiver saves a request before the worker reads it.</figcaption>
    </figure>
  );
}
```

## Rules

- Use a unique render id per mount.
- Render only trusted, author-written source. Keep `securityLevel: "strict"`.
- Keep the text explanation visible if rendering or the CDN fails.
- Do not weaken security or add UMD or global scripts to get past an error.
- Using Mermaid with other libraries: see [interactions](../interactions.md).
