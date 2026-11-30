# Wasmer Edge: feasibility

Can the app run on [Wasmer Edge](https://docs.wasmer.io/edge) as a second deploy target next to Fly.io? This records the spike of 2026-11-30 (wasmer CLI 7.5.0). Nothing was deployed.

**Short answer: yes, with changes in two upstream packages (pyxctsk and openair-rs-py).** The whole app served every route under `wasmer run` with uvicorn. Three pieces had to be worked around for the spike: openair-rs-py built for WASIX by hand, pyproj replaced by a pure-Python stand-in, and zxing-cpp stubbed.

## Decision: not now

We stay on Fly.io only. Fly already gives a working, scale-to-zero, single-machine deploy, and Edge offers no concrete gain that pays for:

- a second distance engine in pyxctsk (the pyproj fallback), whose whole job is exact distances, kept in step with PROJ forever;
- a fragile WASIX build of openair-rs-py (a hand-ported target-lexicon patch, a toolchain with packaging bugs, a wheel PyPI will not take);
- a second dependency resolution on Python 3.13 against an index that lags PyPI;
- the in-memory state: Edge may run several instances, so uploaded airspace and cached tasks would vanish between requests unless state is redesigned, which is a bigger change than the port.

Revisit if Wasmer's WASIX index gains pyproj (it already has shapely and GEOS), which removes the pyxctsk fallback, or if a real need for Edge appears. The rest of this file is what a second attempt would start from.

Worth doing regardless: let pyxctsk encode QR codes without zxing-cpp ([Blocker 3](#blocker-3-zxing-cpp-c), option A), and take the Umami hostname from config.

## How Python runs on Wasmer

- The runtime is the registry package `python/python`, CPython **3.13** compiled to WASIX (`sys.platform == "wasix"`, extension suffix `.cpython-313-wasm32-wasi.so`). There is no 3.14 build; CI tests 3.12 and 3.14, the Docker image runs 3.14.
- Native extensions load as WASM shared libraries (dynamic linking arrived in Wasmer 7). Wheels carry the platform tag `wasix_wasm32`.
- Wasmer publishes prebuilt WASIX wheels at the [WASIX Python package index](https://python-registry.wasix.org/) (220 packages), installed with `pip install --extra-index-url https://python-registry.wasix.org/simple/`. Its build recipes live in a private `wasix-org/wasinix` repo; the older public [`wasix-org/build-scripts`](https://github.com/wasix-org/build-scripts) (deprecated) shows how they are built.
- Edge's autodetection (`pyproject.toml` + Flask, served by uvicorn) installs dependencies for us, but it can only install what has a WASIX or pure-Python wheel. With pyproj and openair-rs-py in our dependencies it cannot work, so we would ship our own `wasmer.toml` that maps a prepared `site-packages` into `python/python`, as the [Flask guide](https://docs.wasmer.io/edge/guides/python-flask-server) does.

## Dependency by dependency

Native packages in the runtime tree (`uv tree --no-dev`) and what the spike found:

| Package (locked) | WASIX wheel on the index | Spike result |
| --- | --- | --- |
| pillow 12.3.0 | 12.3.0 (cp313, cp314) | Works, QR PNGs render |
| scipy 1.18.1 | 1.18.0 | Works; `fminbound` correct |
| numpy 2.5.3 (via scipy) | 2.5.1 | Works |
| pydantic-core 2.46.5 (via umami-analytics) | 2.46.4, so pydantic must be 2.13.4 | Works |
| markupsafe, charset-normalizer | yes | Work |
| **openair-rs-py 0.2.1** | no | **Works when built by us** (below) |
| **pyproj 3.8.0** (via pyxctsk) | no | **Blocker**; spike used a pure-Python stand-in |
| **zxing-cpp 3.1.1** (via `pyxctsk[qr]`) | no | **Blocker** for the QR PNG endpoint only |
| gunicorn | pure Python | **Does not run**: `socket.AF_UNIX` is missing |

The index lags PyPI by a patch release here and there, so the Wasmer build cannot reuse `uv.lock`: it needs its own resolution against the WASIX index (pydantic 2.13.4, numpy 2.5.1, scipy 1.18.0). Everything pure-Python installs from PyPI as usual.

## What was tested

All under `wasmer run python/python --net`, with a `site-packages` built by `pip install --target --platform wasix_wasm32 --python-version 3.13 --only-binary=:all:` against PyPI plus the WASIX index, and the repo mounted read-only:

- Imports of Flask, pydantic, umami, requests, numpy, `scipy.optimize`, PIL, qrcode, simplekml, `ssl`, `threading`.
- Outbound HTTPS with `requests` (tools.xcontest.org, airspace.xcontest.org) and `httpx` (the Umami client).
- The app itself: home and about pages, task upload with distances and map (58.0 / 53.1 km for `sample_task.xctsk`, as natively), airspace upload, `/api/airspaces` and `/stats`, the COMP CH layer request (same 502 as natively, since the channel is empty today), static files, and `generate_qrcode_image`. A missing xcontest task code gave the same "not found" page as natively.
- Servers: werkzeug's threaded dev server works; `uvicorn --interface wsgi` and uvicorn with `a2wsgi.WSGIMiddleware` both work and served 6 concurrent requests. gunicorn fails at startup (no `AF_UNIX`); waitress accepts and then drops every connection (`getsockopt(SO_SNDBUF)` raises errno 58).
- Timing, warm: `create_app()` 0.6 s, the lazy `scipy.optimize` import 0.7 s, a task upload 60 ms. The very first run is slower (7.6 s for `scipy.optimize`) while Wasmer compiles and caches the modules. Edge's InstaBoot snapshots exist for exactly that.
- Size: the `site-packages` is 207 MB, of which scipy is 117 MB and numpy 40 MB.

Analytics: `app/utils/route_helpers.py` sends Umami events unconditionally with the hostname `xctsk-viewer.fly.dev`. The spike's first server run sent a handful of test events before `umami.disable()` was added to the spike entrypoint.

## Blocker 1: openair-rs-py (Rust, PyO3)

openair-rs-py is pure Rust with no C dependencies, the easiest case. **A WASIX build works:** parsing `tests/fixtures/sample_airspace.txt` gives the same airspaces as the native wheel, and `write_string` round-trips. Steps that worked:

1. `cargo install --locked cargo-wasix` (needs rustc 1.91 or newer; the stable 1.88 here was too old, so it was installed with a newer toolchain), then `cargo wasix download-toolchain`. That links a `wasix` rustup toolchain (Rust 1.97) with the target `wasm32-wasmer-wasi-dl`, the one for dynamically loaded modules.
2. The toolchain tarball ships `lib/rustlib/x86_64-unknown-linux-gnu/bin/gcc-ld/*` without the exec bit, so host build scripts fail with `cannot find 'ld'`. `chmod +x` fixes it.
3. pyo3's build script parses the target with `target-lexicon`, which does not know `wasm32-wasmer-wasi-dl`. Wasmer's fork `wasix-org/target-lexicon` adds it, but only on a 0.13.2 branch, and pyo3 0.29 requires 0.13.3 or newer. Cherry-picking the fork's one commit (six lines in `src/targets.rs`) onto 0.13.5 and using it through `[patch.crates-io]` worked.
4. `PYO3_CROSS=1 PYO3_CROSS_PYTHON_VERSION=3.13 RUSTFLAGS="-C llvm-args=-wasm-use-legacy-eh=false -C link-arg=-Bsymbolic" cargo +wasix build --release --lib --target wasm32-wasmer-wasi-dl --features "pyo3/extension-module python"` produces `libopenair.so` (1.6 MB). Copied to `openair/openair.cpython-313-wasm32-wasi.so` next to the package's Python files, it imports.

Options:

- **A. Build a `wasix_wasm32` wheel in openair-rs-py's CI** (recommended). Wasmer's own recipes build PyO3 wheels (bcrypt, cryptography) with a maturin fork, `wasix-org/maturin@wasix-1.9.0`; a plain cargo build plus a small wheel-packing step, as above, avoids depending on that fork. PyPI does not accept the `wasix_wasm32` tag, so the wheel would go to a GitHub release and this repo's Wasmer build would fetch it by URL. The patched target-lexicon needs a home: a branch in a fork, or a PR asking `wasix-org/target-lexicon` for a 0.13.5 branch. It is passed with `cargo --config` for the WASIX job only, so the normal builds stay untouched.
- B. Ask Wasmer to add openair-rs-py to their index. Unlikely for a niche package, and out of our hands.
- C. A pure-Python OpenAir parser. Would drift from the Rust parser that the rest of the app is tested against; not worth it.

## Blocker 2: pyproj (C++ PROJ library, Cython)

pyxctsk uses only two things from pyproj: `Geod(...).inv/.fwd` on WGS84 or the FAI sphere, and a local Transverse Mercator projection (`+proj=tmerc +lat_0 +lon_0 +k_0`, there and back) for the optimized route (`distance/earth.py`, `distance/plane.py`). The app never calls pyproj itself.

Spike: a stand-in `pyproj` module of about 150 lines, with `Geod` on top of [geographiclib](https://pypi.org/project/geographiclib/) (pure Python, the same Karney algorithm PROJ's geodesics use) and `tmerc` as the 6th-order Krüger series (Karney 2011, what PROJ's default `tmerc` evaluates too). Against real pyproj:

- 400 random projections, forward and inverse, on both earths: largest difference 5e-8 m.
- All 74 `.xctsk` files in pyxctsk's test data: identical centre and optimized distances.
- pyxctsk's own test suite with the stand-in on the path: 1669 passed, 12 failed. All 12 are the "a route the plane cannot hold is refused" cases, where PROJ returns `inf` for a point more than 90° from the central meridian and the stand-in overflowed or returned a finite number instead. A real implementation has to copy PROJ's domain checks.

Options:

- **A. pyxctsk makes pyproj optional, with this pure-Python backend when pyproj is missing** (recommended). Fly keeps pyproj, the Wasmer build leaves it out, and the 12 domain tests tell us when the fallback matches. The change belongs in pyxctsk, which owns distances; this repo would only bump the pin.
- B. Build pyproj and PROJ for WASIX ourselves with `wasixcc`. Not tried. Needs PROJ (C++ with exceptions) plus SQLite and the `proj.db` data, cross-compiled with Cython. Wasmer's index has shapely and GEOS, so it is possible, but it is days of work and a build to maintain per pyproj release.
- C. Ask Wasmer to add pyproj to the index. Plausible next to shapely, but no timeline.

## Blocker 3: zxing-cpp (C++)

zxing-cpp only decodes QR images, which the app never does. But pyxctsk's `qrcode/image.py` sets one `QR_CODE_SUPPORT` flag that needs qrcode, zxing-cpp and Pillow all importable, so without zxing-cpp `generate_qrcode_image` refuses to encode too, and `/api/qrcode_image/...` would fail. (The task page's inline QR uses `qrcode` directly and works.)

Options:

- **A. pyxctsk splits the flag** so encoding needs only qrcode and Pillow (recommended, and can ride along with the pyproj change).
- B. Ship an empty `zxingcpp` module in the Wasmer build. Works, as the spike showed, but it is a hack that hides a real decode failure behind an `AttributeError`.
- C. Build zxing-cpp for WASIX. Possible but not worth it for a feature the app does not use.

## The server

gunicorn stays the server for Docker and Fly. On Wasmer the entrypoint becomes uvicorn serving the existing `wsgi:application` through `a2wsgi` (preferred over `--interface wsgi`, which uvicorn has deprecated). Both are pure Python and would be installed for the Wasmer build only.

## Not a blocker, but worth deciding

- **scipy for one function.** pyxctsk imports scipy only for `scipy.optimize.fminbound`. A small pure-Python bounded Brent minimizer in pyxctsk would drop scipy and numpy: 157 of the 207 MB, and the slowest import. Optional.
- **State lives in process memory.** Fly runs one machine for this reason. Edge starts instances on demand, in every region by default, and its docs describe no way to cap them at one. `locality.regions` can pin one region, but a second instance there would still miss an uploaded airspace dataset or a cached task. Needs a check with Wasmer (or acceptance that uploads are best-effort there) before Edge serves real users.
- **Umami hostname.** Events are tagged `xctsk-viewer.fly.dev` whatever the host. Should come from config before a second deployment reports into the same site.

## Path if we go ahead

1. pyxctsk: optional pyproj with the pure-Python backend, and the split QR flag (optionally the Brent minimizer). Release and bump the pin here.
2. openair-rs-py: a CI job that builds and attaches a `wasix_wasm32` cp313 wheel to each release.
3. Here: `wasmer.toml` and `app.yaml`, a script that builds the WASIX `site-packages` (WASIX index, the openair wheel by URL, no pyproj, no zxing-cpp, uvicorn and a2wsgi added), and an a2wsgi entrypoint. Docker, Fly and `uv.lock` stay as they are.
