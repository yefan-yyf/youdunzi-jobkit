# iztro 2.7.1 vendored snapshot

Source: npm registry tarball `https://registry.npmjs.org/iztro/-/iztro-2.7.1.tgz`
(sha256 `4eec3ada5487a5bff5bad8912fc0a9c97ae908f413556ee3bcd369104fbf01ec`; registry shasum `fea251d24ffb796e5d0dd68951f5d6ad01a9fa39`, integrity `sha512-VFVt+flARu7sA+yL0Uv+gkzVkuv1+EJIn3h6YxotIpBRaSPWJ0yYXiUCb7RS3xReIMCAY0AM1MLRFESar70u4A==`).

Upstream: https://github.com/SylarLong/iztro (tag `v2.7.1`, commit `1a7f2a9e37b0eef91d4928e37aa3c768102a6f39`)
Docs: https://docs.iztro.com/quick-start

## Files

- `iztro.min.js` — unmodified `dist/iztro.min.js` (UMD, 501,071 bytes). This single file
  contains iztro and its bundled runtime dependencies (dayjs, i18next, lunar-lite,
  lunar-typescript). No network/require/eval calls were found by static scan.
- `LICENSE` — unmodified iztro MIT license.
- `README.md` — upstream README shipped in the tarball.
- `UPSTREAM-package.json` — unmodified `package.json` (renamed so it is not mistaken
  for an installable package directory; `main` points at `lib/index.js`, which is
  intentionally not vendored).
- `THIRD_PARTY_LICENSES/` — MIT license texts copied from the exact lock-resolved
  dependencies bundled inside the UMD: dayjs 1.11.23, i18next 26.7.2, lunar-lite 0.2.9,
  lunar-typescript 1.8.8.
- `load.cjs` — local non-upstream convenience shim: defines `globalThis.self` if absent
  and exports the UMD bundle. The original `iztro.min.js` is untouched.
- `INTEGRITY.json` — sha256/bytes for every file plus exact lock versions.

## Usage (Node, fully offline)

```js
const iztro = require('./vendor/iztro/load.cjs'); // or set globalThis.self yourself
const astrolabe = iztro.astro.bySolar('2000-8-16', 1, '女');
console.log(iztro.version); // "2.7.1"
```

`require('./vendor/iztro/iztro.min.js')` directly in Node fails with
`ReferenceError: self is not defined` unless `globalThis.self = globalThis` is set first.
In a browser this UMD file can be loaded with a plain `<script>` and exposes `iztro`.

## Offline needs

Only `iztro.min.js` (plus the license files for redistribution) is needed at runtime;
the four npm dependencies are already embedded in the UMD bundle. The `pnpm-lock.yaml`
under `../../npm-install-probe/` is the audit record for an npm-style install of the
unbundled package, not required for the vendored UMD.
