# PhotoSwipe

Use PhotoSwipe when readers need to inspect image detail, such as a figure, a photo or a scan.

## Data

- Images with their real pixel `width` and `height`. The lightbox needs them to size the view.
- Captions and credits. Keep them visible on the page, not only in the lightbox.
- Static page: each image is added with `build --file`.
- App: images in `public/`, loaded with the base path, or imported images.

## Static page

Select `--vendor photoswipe` at `init`. Add each image with `build --file`, as [commands](../commands.md) describes. Only listed files are served.

```html
<div id="gallery" class="artifact-gallery">
  <a href="figure.jpg" data-pswp-width="1600" data-pswp-height="1000">
    <img src="figure.jpg" alt="Describe the figure's relevant evidence" />
  </a>
</div>
```

Replace the path and dimensions with the image's actual values.

```js
import PhotoSwipeLightbox from "photoswipe/lightbox";

const lightbox = new PhotoSwipeLightbox({
  gallery: "#gallery",
  children: "a",
  pswpModule: () => import("photoswipe"),
  showHideAnimationType: matchMedia("(prefers-reduced-motion: reduce)").matches ? "none" : "zoom",
});
lightbox.init();
```

## App

Add the library with `init --kind app --vendor photoswipe`, or as [capabilities](../capabilities.md) describes. Put each image in `public/photos/`.

```tsx
import { useEffect, useRef } from "react";

const photos = [
  { file: "figure.jpg", width: 1600, height: 1000, alt: "Describe the figure's relevant evidence" },
];

export function Gallery() {
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = root.current;
    if (!el) return;
    let cancelled = false;
    let lightbox: { init: () => void; destroy: () => void } | undefined;

    import("photoswipe/lightbox").then(({ default: PhotoSwipeLightbox }) => {
      if (cancelled) return;
      lightbox = new PhotoSwipeLightbox({
        gallery: el,
        children: "a",
        pswpModule: () => import("photoswipe"),
      });
      lightbox.init();
    });

    return () => {
      cancelled = true;
      lightbox?.destroy();
    };
  }, []);

  return (
    <div ref={root} className="artifact-gallery">
      {photos.map((photo) => (
        <a
          key={photo.file}
          href={`${import.meta.env.BASE_URL}photos/${photo.file}`}
          data-pswp-width={photo.width}
          data-pswp-height={photo.height}
        >
          <img src={`${import.meta.env.BASE_URL}photos/${photo.file}`} alt={photo.alt} />
        </a>
      ))}
    </div>
  );
}
```

## Rules

- Keep image links usable without JavaScript.
- Check keyboard open, close, focus return and mobile zoom before you publish.
- Call `lightbox.destroy()` on cleanup.
- A missing image means a wrong path or a missing `build --file`. Fix the path. Do not share a whole folder.
