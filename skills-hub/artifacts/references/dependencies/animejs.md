# Anime.js

Select `--vendor animejs` when motion explains a change in an element the author owns.
Use it for emphasis, not for content the reader needs in order to understand the finding.

## Data

No data. Anime.js animates the author's own elements, found by id or ref.

## Static page

Init with `--vendor animejs`; it links `vendor/animejs.css`.

```html
<button id="replay" type="button">Replay emphasis</button>
<p id="finding" class="artifact-motion">The supported finding remains readable.</p>
```

In `index.js`:

```js
import { animate } from "animejs";

document.querySelector("#replay").onclick = () => {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  animate("#finding", { opacity: [0.5, 1], duration: 400 });
};
```

## App

Animation starts from a button, not on mount. The component keeps the animation so it can
be paused when the component unmounts.

```tsx
import { useEffect, useRef } from "react";
import { animate } from "animejs";

export function Finding() {
  const textRef = useRef<HTMLParagraphElement>(null);
  const animationRef = useRef<{ pause(): void } | null>(null);

  useEffect(() => () => animationRef.current?.pause(), []);

  function replay() {
    if (!textRef.current || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    animationRef.current?.pause();
    animationRef.current = animate(textRef.current, { opacity: [0.5, 1], duration: 400 });
  }

  return (
    <div>
      <p ref={textRef}>The supported finding remains readable.</p>
      <button type="button" onClick={replay}>Replay emphasis</button>
    </div>
  );
}
```

## Rules

- No autoplay, and no text that is invisible at rest.
- Supply pause and reset for any sustained sequence.
- Stop active animations before removing their elements.
- Keep the conclusion readable when motion is disabled or the library fails to load.
- Using Anime.js with other libraries: see [interactions](../interactions.md).
