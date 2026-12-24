# rawarch benchmark

rawarch 1.3.1, zli 0.3.0, licmt 1.1.0. Intel(R) Core(TM) Ultra 7 355, 8 threads, Windows 11, Python 3.12.15. 6 files, 2026-12-24. Times are the median of 1 run(s); archive time includes reading the RAW, noise fit, transform, encoding and writing, without the verification pass; decode time is the decoding of the archive back to raw pixels (without writing the DNG).

## Summary

| codec | mode | total reduction | mean per file | archive (median) | encode (median) | decode (median) | worst band error (max over files) |
|---|---|---:|---:|---:|---:|---:|---:|
| openzl | lossless | 11.5% | 13.7% | 4.4 s | 3.2 s | 2.2 s | — |
| openzl | q025 | 42.3% | 41.2% | 29.1 s | 9.2 s | 11.2 s | 0.095 σ |
| openzl | q050 | 51.7% | 50.2% | 31.4 s | 6.0 s | 11.7 s | 0.152 σ |
| openzl | q100 | 61.1% | 59.8% | 34.5 s | 9.3 s | 11.6 s | 0.296 σ |
| licmt | q100 | 71.6% | 70.6% | 56.1 s | 32.6 s | 42.8 s | 0.296 σ |

![size reduction](img/reduction.png)

![speed](img/speed.png)

![added error per band](img/error_bands.png)

## Per file

### 7002764180.cr3

Canon EOS R5, ISO 4000 — Bayer 2x2, 44.7 MP, 58.1 MB.

| codec | mode | size | reduction | archive | encode | decode | added error | worst band |
|---|---|---:|---:|---:|---:|---:|---:|---|
| openzl | lossless | 54.2 MB | 6.8% | 4.5 s | 3.4 s | 2.8 s | 0 | — |
| openzl | q025 | 29.7 MB | 49.0% | 42.0 s | 14.7 s | 14.2 s | 0.072 σ | 10-99 DN: 0.073 σ |
| openzl | q050 | 22.7 MB | 60.9% | 33.1 s | 4.9 s | 14.0 s | 0.144 σ | 10-99 DN: 0.145 σ |
| openzl | q100 | 18.7 MB | 67.8% | 43.3 s | 15.3 s | 12.9 s | 0.289 σ | 10-99 DN: 0.289 σ |
| licmt | q100 | 13.7 MB | 76.4% | 63.9 s | 35.9 s | 45.2 s | 0.289 σ | 10-99 DN: 0.289 σ |

At q100 openzl reduces by 67.8% in 43.3 s and licmt reduces by 76.4% in 63.9 s.

![added noise](img/noise_7002764180.png)

![original and restored](img/compare_7002764180.png)

### 8287569312.raf

FUJIFILM X-T5, ISO 125 — X-Trans 6x6, 40.1 MP, 39.3 MB.

| codec | mode | size | reduction | archive | encode | decode | added error | worst band |
|---|---|---:|---:|---:|---:|---:|---:|---|
| openzl | lossless | 34.5 MB | 12.3% | 4.3 s | 3.1 s | 2.0 s | 0 | — |
| openzl | q025 | 31.6 MB | 19.6% | 27.0 s | 2.0 s | 11.3 s | 0.080 σ | 10-99 DN: 0.095 σ |
| openzl | q050 | 30.6 MB | 22.1% | 52.0 s | 26.8 s | 12.4 s | 0.146 σ | 100-999 DN: 0.148 σ |
| openzl | q100 | 23.7 MB | 39.8% | 46.2 s | 21.2 s | 12.4 s | 0.289 σ | 10-99 DN: 0.293 σ |
| licmt | q100 | 17.3 MB | 56.1% | 58.4 s | 34.4 s | 44.4 s | 0.289 σ | 10-99 DN: 0.293 σ |

At q100 openzl reduces by 39.8% in 46.2 s and licmt reduces by 56.1% in 58.4 s.

![added noise](img/noise_8287569312.png)

![original and restored](img/compare_8287569312.png)

### 95287866b6a24ee8b852e46ae79c220b.arw

SONY MODEL-NAME, ISO 100 — Bayer 2x2, 32.9 MP, 44.4 MB.

| codec | mode | size | reduction | archive | encode | decode | added error | worst band |
|---|---|---:|---:|---:|---:|---:|---:|---|
| openzl | lossless | 33.5 MB | 24.6% | 5.2 s | 3.2 s | 2.4 s | 0 | — |
| openzl | q025 | 25.5 MB | 42.5% | 26.5 s | 3.8 s | 11.2 s | 0.079 σ | 10-99 DN: 0.086 σ |
| openzl | q050 | 22.2 MB | 50.0% | 29.6 s | 7.1 s | 10.9 s | 0.147 σ | 10-99 DN: 0.151 σ |
| openzl | q100 | 18.4 MB | 58.5% | 25.8 s | 3.3 s | 10.8 s | 0.290 σ | 10-99 DN: 0.296 σ |
| licmt | q100 | 13.3 MB | 70.1% | 53.9 s | 30.8 s | 41.1 s | 0.290 σ | 10-99 DN: 0.296 σ |

At q100 openzl reduces by 58.5% in 25.8 s and licmt reduces by 70.1% in 53.9 s.

![added noise](img/noise_95287866b6a24ee8b852e46ae79c220b.png)

![original and restored](img/compare_95287866b6a24ee8b852e46ae79c220b.png)

### DJI-Mavic-4-Pro-RAW-sample.DNG

Hasselblad L3D-100c, ISO 200 — Bayer 2x2, 100.7 MP, 130.7 MB.

| codec | mode | size | reduction | archive | encode | decode | added error | worst band |
|---|---|---:|---:|---:|---:|---:|---:|---|
| openzl | lossless | 121.7 MB | 6.9% | 19.7 s | 13.4 s | 7.7 s | 0 | — |
| openzl | q025 | 72.6 MB | 44.5% | 84.0 s | 21.0 s | 30.5 s | 0.072 σ | 100-999 DN: 0.072 σ |
| openzl | q050 | 59.1 MB | 54.8% | 101.9 s | 37.4 s | 29.9 s | 0.144 σ | 1000+ DN: 0.144 σ |
| openzl | q100 | 47.1 MB | 64.0% | 92.6 s | 28.5 s | 30.7 s | 0.289 σ | 1000+ DN: 0.289 σ |
| licmt | q100 | 34.3 MB | 73.8% | 145.4 s | 81.0 s | 108.0 s | 0.289 σ | 1000+ DN: 0.289 σ |

At q100 openzl reduces by 64.0% in 92.6 s and licmt reduces by 73.8% in 145.4 s.

![added noise](img/noise_DJI-Mavic-4-Pro-RAW-sample.png)

![original and restored](img/compare_DJI-Mavic-4-Pro-RAW-sample.png)

### DSC1.NEF

NIKON D750, ISO 1600 — Bayer 2x2, 24.3 MP, 31.8 MB.

| codec | mode | size | reduction | archive | encode | decode | added error | worst band |
|---|---|---:|---:|---:|---:|---:|---:|---|
| openzl | lossless | 27.8 MB | 12.5% | 3.2 s | 2.0 s | 1.5 s | 0 | — |
| openzl | q025 | 16.8 MB | 47.1% | 16.4 s | 1.2 s | 6.8 s | 0.072 σ | 10-99 DN: 0.074 σ |
| openzl | q050 | 14.1 MB | 55.5% | 19.7 s | 4.0 s | 7.5 s | 0.143 σ | 10-99 DN: 0.145 σ |
| openzl | q100 | 11.1 MB | 65.1% | 18.6 s | 2.5 s | 7.0 s | 0.286 σ | 10-99 DN: 0.289 σ |
| licmt | q100 | 8.3 MB | 73.8% | 34.6 s | 19.2 s | 24.3 s | 0.286 σ | 10-99 DN: 0.289 σ |

At q100 openzl reduces by 65.1% in 18.6 s and licmt reduces by 73.8% in 34.6 s.

![added noise](img/noise_DSC1.png)

![original and restored](img/compare_DSC1.png)

### DSC2.NEF

NIKON D750, ISO 1600 — Bayer 2x2, 24.3 MP, 29.4 MB.

| codec | mode | size | reduction | archive | encode | decode | added error | worst band |
|---|---|---:|---:|---:|---:|---:|---:|---|
| openzl | lossless | 23.7 MB | 19.3% | 2.8 s | 1.7 s | 1.5 s | 0 | — |
| openzl | q025 | 16.3 MB | 44.3% | 31.3 s | 17.6 s | 7.4 s | 0.075 σ | <=0 DN: 0.095 σ |
| openzl | q050 | 12.3 MB | 58.0% | 17.2 s | 1.8 s | 7.5 s | 0.146 σ | <=0 DN: 0.152 σ |
| openzl | q100 | 10.7 MB | 63.5% | 16.3 s | 2.5 s | 6.9 s | 0.289 σ | 1-9 DN: 0.291 σ |
| licmt | q100 | 7.9 MB | 73.2% | 32.6 s | 17.8 s | 23.7 s | 0.289 σ | 1-9 DN: 0.291 σ |

At q100 openzl reduces by 63.5% in 16.3 s and licmt reduces by 73.2% in 32.6 s.

![added noise](img/noise_DSC2.png)

![original and restored](img/compare_DSC2.png)
