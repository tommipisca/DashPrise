# Vendored third-party JavaScript

DashPrise has no npm, no bundler and no build step (see CLAUDE.md), so the one
JavaScript dependency the project uses is committed here as a plain static file
and imported as a browser-native ES module.

## three.js — r160 (0.160.0)

| File | Source |
|---|---|
| `three.module.js` | https://unpkg.com/three@0.160.0/build/three.module.js |
| `OrbitControls.js` | https://unpkg.com/three@0.160.0/examples/jsm/controls/OrbitControls.js |
| `LICENSE-three.txt` | https://raw.githubusercontent.com/mrdoob/three.js/r160/LICENSE |

Licence: MIT (see `LICENSE-three.txt`) — it must stay next to these files.

Used only by `app/static/office3d.js`, the devices module's 3D office scene.

### One local edit you MUST redo when upgrading

`OrbitControls.js` ships importing from the bare specifier `'three'`:

```js
} from 'three';
```

A browser cannot resolve a bare specifier without an import map, so the line is
patched to a relative path:

```js
} from './three.module.js';
```

That is the ONLY change made to either file. If you drop in a newer three.js
and the devices page suddenly shows the list with no scene, check the browser
console for a bare-specifier resolution error first — it means this edit was
lost.
