# Performance

Measured on 2026-12-30 on Windows 11 x64 build 26300 with an Intel Core i7-14650HX and 24 logical processors. `scripts/benchmark.py` starts a fresh CPython process per retrieval and serves generated images and PCM silence from a separate loopback process. Files were staged and saved on the local C: volume. The first three rows and the collection use the median of three runs. The 2 GiB case ran once. Timings exclude fixture generation and the final SHA-256 comparison.

| Workload | Bytes transferred | First body sample | Resolution | Transfer | End to end | CPU time | Peak working set |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PNG | 185 | 63 ms | 66 ms | 2 ms | 95 ms | 47 ms | 51.3 MiB |
| 1024 × 768 BMP | 2,359,350 | 62 ms | 66 ms | 7 ms | 107 ms | 63 ms | 53.5 MiB |
| 3072 × 3072 BMP | 28,311,606 | 65 ms | 69 ms | 64 ms | 218 ms | 188 ms | 86.3 MiB |
| Three-image gallery | 555 | 64 ms | 98 ms | 13 ms combined | 341 ms | 94 ms | 51.7 MiB |
| WAV over 2 GiB | 2,148,532,268 | 63 ms | 67 ms | 4.16 s | 6.05 s | 5.48 s | 52.6 MiB |

The frozen executable's `--help` median process time was 180 ms in five runs. The large WAV transferred at about 492 MiB/s through loopback. Its peak working set was 52.6 MiB while staging and destination files used about 4.0 GiB combined. The saved SHA-256 matched the full fixture stream, including the WAV header. CPU time for that invocation was 5.48 s over 6.05 s of elapsed time, roughly 91% of one logical core. Image decoding accounted for the higher peak on the large BMP.

The collection reached three simultaneous fixture requests. Ctrl+C interrupted an in-progress transfer in an isolated console in 120 ms including the signal helper, returned exit 130, and left no final output or staging part. A 262,221-byte JPEG took 0.827 s from frozen `--copy` invocation through native clipboard publication, including the HTTPS request. Source response time and file size affect clipboard timings.

```powershell
.\.venv\Scripts\python.exe .\scripts\benchmark.py '.\extracted\bin\drop.exe' --large
```
