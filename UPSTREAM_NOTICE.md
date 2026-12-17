# Upstream engine attribution

The bundled `engine/` source is derived from the public project:

- Project: https://github.com/minsdevv/geo-silhouette
- Upstream revision used as the V5 engine baseline: `e804e8ccd818c550f9bd10135b93b58721044188`
- Upstream README states that the project is MIT licensed.

Geo-Silhouette Studio V5 adds an independent bundled engine structure, worldwide sampling, cardinal tile rotations, and selectable output compositions. Existing matching, data-access, cache, audio/video, journey, and frame-cache components retain their upstream-derived lineage.

The pinned upstream tree used for this derivative did not contain a standalone `LICENSE` file, although its README states “MIT”. This notice is attribution, not a substitute for a verified copy of the original licence text. Before redistribution, check the upstream repository's current licence and include the appropriate copyright and licence text supplied by the upstream maintainer.


## Worldwide boundary data

The worldwide tile-bank and browser country selector use the Natural Earth 1:110m administrative-country GeoJSON from `nvkelso/natural-earth-vector`, pinned to commit `ca96624a56bd078437bca8184e78163e5039ad19`. The file contains 177 named administrative features in that revision.
