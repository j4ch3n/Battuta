# Chart.js

Use Chart.js for standard quantitative charts. Use prose or a diagram when the relationship is not a chart.

## Data

- Labels, series, units and source.
- Static page: inline in `index.js`, or add a JSON file with `build --file` and fetch it by relative URL.
- App: a JSON file under `src/`, a server function, or the user's saved browser data. See [capabilities](../capabilities.md).

## Static page

Select `--vendor chartjs` at `init`.

```html
<div class="artifact-chart" style="position: relative; height: 20rem">
  <canvas id="chart" role="img" aria-label="Illustrative values: A 2, B 3"></canvas>
</div>
<p>Illustrative values, not measured evidence: A = 2, B = 3.</p>
```

```js
import Chart from "chart.js/auto";

const chart = new Chart(document.querySelector("#chart"), {
  type: "bar",
  data: { labels: ["A", "B"], datasets: [{ label: "Illustrative units", data: [2, 3] }] },
  options: {
    responsive: true,
    maintainAspectRatio: false,
    animation: !matchMedia("(prefers-reduced-motion: reduce)").matches,
  },
});
```

## App

Use `init --kind app --vendor chartjs`, or add the library as [capabilities](../capabilities.md) describes. The data lives in `src/data/sales.json`.

```tsx
import { useEffect, useRef } from "react";
import salesJson from "../data/sales.json";

type Sales = { units: string; source: string; labels: string[]; values: number[] };
const sales = salesJson as Sales;

export function SalesChart() {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    let cancelled = false;
    let chart: { destroy: () => void } | undefined;

    import("chart.js/auto").then(({ default: Chart }) => {
      if (cancelled) return;
      chart = new Chart(el, {
        type: "bar",
        data: { labels: sales.labels, datasets: [{ label: sales.units, data: sales.values }] },
        options: { responsive: true, maintainAspectRatio: false },
      });
    });

    return () => {
      cancelled = true;
      chart?.destroy();
    };
  }, []);

  return (
    <figure>
      <div style={{ position: "relative", height: 320 }}>
        <canvas ref={canvas} role="img" aria-label={`${sales.units} by label`} />
      </div>
      <table>
        <caption>{sales.units}. Source: {sales.source}</caption>
        <thead>
          <tr><th scope="col">Label</th><th scope="col">Value</th></tr>
        </thead>
        <tbody>
          {sales.labels.map((label, i) => (
            <tr key={label}><th scope="row">{label}</th><td>{sales.values[i]}</td></tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}
```

If typecheck rejects the JSON import, add `"resolveJsonModule": true` to `tsconfig.json`.

## Rules

- Keep the visible table or text equivalent. A canvas alone is not an accessible explanation.
- Keep units, dates and source visible. Label illustrative values as illustrative.
- One chart per canvas. Destroy it in cleanup.
