# LibreDWG browser decoder

Upstream package: `@mlightcad/libredwg-web` 0.9.6, revision `1f3e2632942effa15231118a4807eb03e4c4946d`.
Source: https://github.com/mlightcad/libredwg-web/tree/1f3e2632942effa15231118a4807eb03e4c4946d

The original GPL-3.0-or-later license is `COPYING`. `corresponding-source.tar.gz` contains the complete upstream source for the pinned revision, including native LibreDWG code and build instructions. Extract it and follow its README to build a compatible replacement. The browser package's WASM is unchanged. `csp-adapter.js` is the readable local patch replacing Embind dynamic Function generation with closures; its code is included in `libredwg-web.js`. Corresponding application-side worker source is `../../../cad-worker.js` and its DXF consumer is `../../../cad-models.js`.

The original byte hashes and source archive checksum are in `provenance.json`. Compatible replacement files can be installed at the same paths. No external decoder CDN is used. The GPL applies to the decoder and its modifications; preserve its source and notices when redistributing. DWG preview converts supported drawing entities to DXF inside a worker and does not edit the original drawing.
