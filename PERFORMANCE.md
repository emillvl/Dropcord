# Performance measurements

**2026-12-30**, Windows 11 26H2 build 26300, Intel Core i7-14650HX with 16 cores and 24 logical processors, and 15.6 GiB RAM. Dropcord 0.1.0 was an x64 MSVC Release build. The Node.js fixture served generated media over loopback and Dropcord saved to the local workspace. Measurements include Windows process launch and observed file delivery. The rates describe this PC’s loopback and local storage.

| Operation | Wall time | CPU time | Peak working set | Delivered bytes | Effective rate |
| --- | ---: | ---: | ---: | ---: | ---: |
| Small PNG | 32.1 ms | 15.6 ms | 14.98 MiB | 150 | — |
| Medium BMP | 84.2 ms | 15.6 ms | 13.68 MiB | 3,145,782 | 35.6 MiB/s |
| Large BMP | 232.9 ms | 140.6 ms | 13.70 MiB | 100,663,350 | 412.1 MiB/s |
| Three concurrent medium BMP files | 39.2 ms | 78.1 ms | 15.20 MiB | 9,437,346 | 229.6 MiB/s |

- Process startup to completion of --version was a 23.6 ms median over nine launches.
- Direct --info was a 37.2 ms median over seven launches. The fixture verified that a typed direct file used only HEAD.
- The first media body callback was a 1.94 ms median over seven fresh loopback GETs, timed from the networking call in the test executable.
- Clipboard input through process exit and availability of the image on the Windows clipboard took 48.1 ms for the synthetic PNG.
- Ctrl+C to process exit took 84.7 ms with a partially written transfer in an isolated Windows console.

The large-file transfer used about 2.5% of total logical CPU capacity over the measured interval. It reached 96.0 MiB of temporary media data at successful finalization, calculated from the validated byte length of the staged file. Three concurrent medium files accounted for up to 9.0 MiB of media staging in the shared destination. Temporary files are written incrementally and moved to their final names after validation. Clipboard files continue to occupy their retrieved byte size during cache retention.

Run tests/benchmark.ps1 with a Release drop.exe, the drop-unit executable, a running tests/fixture.mjs server, and a writable workspace destination to repeat the measurements. Windows CPU accounting is coarse at these durations. File-system caching and background load affect individual runs.
