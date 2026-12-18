# KaTeX

Select `--vendor katex` for formulas a reader must see rendered. Plain text is enough for
simple expressions. Math notation is not proof.

## Data

TeX expressions written by the author; nothing is fetched. See [capabilities](../capabilities.md).

## Static page

Init with `--vendor katex`. It links `vendor/katex.css`, which imports pinned upstream CSS and fonts.

```html
<div id="formula" class="artifact-math">E = mc²</div>
<p>The expression relates energy, mass and the speed of light.</p>
```

```js
import katex from "katex";

katex.render("E = mc^2", document.querySelector("#formula"), {
  displayMode: true,
  throwOnError: false,
  trust: false,
});
```

For author-controlled delimiter markup, use `renderMathInElement` from
`katex/contrib/auto-render` on the smallest containing element, with
`{ trust: false, throwOnError: false }`. Use `displayMode: false` for inline math.

## App

The stylesheet is already imported through `src/vendor/katex.css`. The source notation
stays visible until KaTeX loads.

```tsx
import { useEffect, useState } from "react";

const expression = "E = mc^2";

export function Energy() {
  const [html, setHtml] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    import("katex").then(({ default: katex }) => {
      // Author-controlled expression only; trust stays off.
      const rendered = katex.renderToString(expression, {
        displayMode: true,
        throwOnError: false,
        trust: false,
      });
      if (!cancelled) setHtml(rendered);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <figure>
      {html ? <div dangerouslySetInnerHTML={{ __html: html }} /> : <code>{expression}</code>}
      <figcaption>The expression relates energy, mass and the speed of light.</figcaption>
    </figure>
  );
}
```

## Rules

- Keep the source notation and the surrounding prose visible when CDN or font rendering fails.
- Never enable trusted HTML or URL commands for untrusted expressions. Check invalid input,
  font loading and overflow.
- Using KaTeX with other libraries: see [interactions](../interactions.md).
