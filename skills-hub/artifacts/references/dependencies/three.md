# Three.js

Use Three.js only when a 3D view teaches something a 2D figure cannot.

## Data

- Geometry built in code, such as a cube. No file is needed.
- A glTF or GLB model, loaded with `GLTFLoader` from `three/addons/loaders/GLTFLoader.js`. Use a model you may publish.
- Label a model as illustrative or measured.

## Static page

Select `--vendor three` at `init`.

```html
<div id="scene" class="artifact-three" aria-label="Illustrative cube"></div>
<p>A cube illustrates depth; it is not a measured model.</p>
```

```js
import * as THREE from "three";

const host = document.querySelector("#scene");
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setSize(host.clientWidth, 320);
host.append(renderer.domElement);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(45, host.clientWidth / 320, 0.1, 100);
camera.position.z = 4;
scene.add(new THREE.Mesh(new THREE.BoxGeometry(), new THREE.MeshNormalMaterial()));
renderer.render(scene, camera);
```

To show a model, add it with `build --file model.glb`, as [commands](../commands.md) describes, then load it by relative URL:

```js
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const gltf = await new GLTFLoader().loadAsync("./model.glb");
scene.add(gltf.scene);
renderer.render(scene, camera);
```

## App

Use `init --kind app --vendor three`, or add the library as [capabilities](../capabilities.md) describes. Three.js ships no TypeScript types and build runs typecheck, so also add the types that match its version:

```sh
pnpm add -D --save-exact @types/three@0.187.0
```

Put models in `public/models/` and load them with the base path.

```tsx
import { useEffect, useRef } from "react";

export function ModelView() {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let cancelled = false;
    let cleanup = () => {};

    (async () => {
      const THREE = await import("three");
      const { GLTFLoader } = await import("three/addons/loaders/GLTFLoader.js");
      const gltf = await new GLTFLoader().loadAsync(`${import.meta.env.BASE_URL}models/part.glb`);
      if (cancelled) return;

      const renderer = new THREE.WebGLRenderer({ antialias: true });
      renderer.setSize(el.clientWidth, 320);
      el.appendChild(renderer.domElement);
      const scene = new THREE.Scene();
      scene.add(gltf.scene);
      const camera = new THREE.PerspectiveCamera(45, el.clientWidth / 320, 0.1, 100);
      camera.position.z = 4;
      const render = () => renderer.render(scene, camera);
      render();

      cleanup = () => {
        scene.traverse((obj) => {
          if (obj instanceof THREE.Mesh) {
            obj.geometry.dispose();
            (Array.isArray(obj.material) ? obj.material : [obj.material]).forEach((m) => m.dispose());
          }
        });
        renderer.dispose();
        renderer.domElement.remove();
      };
    })();

    return () => {
      cancelled = true;
      cleanup();
    };
  }, []);

  return <div ref={host} aria-label="3D model of the part" role="img" />;
}
```

## Rules

- Render on demand. Do not run a perpetual loop.
- Give every consequential view or control a labelled keyboard alternative.
- Dispose the renderer, geometry and materials in cleanup. The `cancelled` flag stops a late model from attaching to a removed page.
- Keep a text alternative. WebGL can fail.
- A model the user uploads is kept with [file storage](../file-storage.md), or through the `gdrive` gateway when the owner wants it in Drive ([Drive files](../gdrive.md)).
