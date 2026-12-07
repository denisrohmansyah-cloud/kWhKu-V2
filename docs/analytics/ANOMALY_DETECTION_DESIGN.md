# ANOMALY DETECTION DESIGN — kWh-Ku Analytics Module

Dokumen ini merinci arsitektur, pemisahan konsep keselamatan vs statistik, metode deteksi, kontrak integrasi backend, dan hasil evaluasi modul `analytics/`.

---

## 1. Pemisahan Tegas: Electrical Safety Alarm vs Statistical Energy Anomaly

| Aspek | Electrical Safety Alarm | Statistical Energy Anomaly |
|---|---|---|
| **Tujuan** | Mendeteksi kondisi listrik/lingkungan di luar batas aman seketika | Mendeteksi pola pemakaian energi yang menyimpang dari kebiasaan historis |
| **Contoh** | Overcurrent (`> 4 A`), Overvoltage (`> 231 V`), Overtemperature (`> 30 °C`) | Beban hantu tengah malam (`PHANTOM_IDLE_LOAD`), lonjakan konsumsi tidak wajar (`POWER_SPIKE`), penurunan beban mendadak (`SUDDEN_DROP`), drift bertahap (`GRADUAL_DRIFT`) |
| **Lokasi Eksekusi** | Lokal di firmware ESP32 (interlock real-time) & `AlarmService` backend (notifikasi Telegram) | Layanan Python `analytics/` terpisah dari firmware |
| **Tindakan** | Dapat memicu proteksi/interlock relay lokal (`OFF`) dan alert darurat | Menghasilkan skor anomali & penjelasan parameter ke backend (`POST /api/v1/anomalies`) untuk ditampilkan di dashboard Frontend — **TIDAK** memutus relay secara langsung |

> **Prinsip Keselamatan**: Deteksi anomali statistik berbasis Python bukanlah sistem proteksi listrik dan tidak menggantikan MCB, fuse, maupun interlock lokal firmware.

---

## 2. Pendekatan yang Dievaluasi

Modul `analytics/kwhku_analytics/detectors.py` mengimplementasikan 4 metode untuk evaluasi komparatif:

1. **Static Threshold (`StaticThresholdDetector`)**:
   - Membandingkan nilai metrik langsung terhadap batas tetap (`power_w > static_power_high_w` atau `< static_power_low_w`).
   - Kelebihan: sangat cepat, nol delay pada lonjakan ekstrem. Kekurangan: tidak adaptif terhadap profil beban siang vs malam; gagal mendeteksi anomali kontekstual (mis. pemakaian 350 W pada pukul 03:00 saat baseline malam 60 W).
2. **Moving Average (`MovingAverageDetector`)**:
   - Menghitung rata-rata bergulir jendela `W` sebelumnya (`window_size`, default 24 sampel) dan menandai penyimpangan relatif `|x - MA| / max(MA, min_baseline) > ratio` (default `0.60`).
   - Kelebihan: adaptif terhadap tren lokal dan sederhana. Kekurangan: kurang peka terhadap perubahan variansi (beban fluktuatif vs beban stabil).
3. **Z-Score (`ZScoreDetector`)**:
   - Menghitung `z = (x - mean) / max(std, min_std)` pada jendela bergulir `W`, menandai anomali bila `|z| >= threshold` (default `3.0`).
   - Kelebihan: memperhitungkan sebaran alami data sehingga menekan false positive pada beban yang memang bervariasi. Kekurangan: sensitif terhadap outlier di dalam jendela baseline dan asumsi distribusi mendekati normal.
4. **Interquartile Range / IQR (`IQRDetector`)**:
   - Menghitung kuartil `Q1`, `Q3`, dan `IQR = max(Q3 - Q1, min_iqr)` pada jendela bergulir `W`; menandai anomali jika di luar pagar Tukey `[Q1 - k·IQR, Q3 + k·IQR]` (default `k = 2.0`).
   - Kelebihan: sangat tahan terhadap outlier masa lalu yang masuk ke jendela baseline dan tidak mengasumsikan distribusi Gaussian.

Selain komparasi 4 detektor tunggal, modul menyediakan **`HybridStatisticalAnalyzer`** (menggabungkan sinyal `Z-Score`, `IQR`, dan `Moving Average` dengan `min_votes >= 2` serta penjelasan parameter pemicu `power_w`, `current_a`, `voltage_v`, `energy_delta_kwh`) untuk menghasilkan payload siap-simpan ke `POST /api/v1/anomalies`.

---

## 3. Kontrak Integrasi dengan Backend (`docs/API_SPECIFICATION.md`)

1. **Input**: mengambil histori telemetry dari `GET /api/v1/telemetry/history` (autentikasi `Bearer JWT` role `ANALYTICS`/`ADMIN`).
2. **Output**: mengirim setiap temuan anomali ke `POST /api/v1/anomalies` dengan header `X-Analytics-Key: <ANALYTICS_API_KEY>` (atau `Bearer JWT`), payload:
   - `customerId`, `deviceId`, `detectedAt`, `anomalyType`, `severity` (`LOW|MEDIUM|HIGH|CRITICAL`), `score`, `metricName`, `metricValue`, `expectedRange`, `modelVersion`, `description`.
3. Backend menyimpan hasil ke bucket InfluxDB `kwhku_anomaly` dan tabel PostgreSQL `anomaly_records` agar dapat ditampilkan dan di-acknowledge di Frontend via `GET /api/v1/anomalies`.

---

## 4. Dataset Uji Reproducible & Metrik Evaluasi

Dataset dibangun oleh `analytics/kwhku_analytics/dataset.py` (`seed=42`, interval 5 menit selama 3 hari = 864 titik) dengan siklus harian realistis (malam ~60–90 W, pagi/sore ~250–450 W) serta 4 episode anomali berlabel ground-truth (`POWER_SPIKE`, `PHANTOM_IDLE_LOAD`, `SUDDEN_DROP`, `GRADUAL_DRIFT`).

Metrik evaluasi yang dihitung oleh `analytics/kwhku_analytics/evaluator.py`:
- **Precision** = `TP / (TP + FP)`
- **Recall** = `TP / (TP + FN)`
- **F1-score** = `2 * P * R / (P + R)`
- **False Positive Rate (FPR)** = `FP / (FP + TN)`
- **Detection Delay**: rata-rata & median selisih indeks/menit dari awal episode anomali hingga deteksi pertama pada setiap episode yang terdeteksi.

### Hasil Benchmark Reproducible (`seed=42`, 864 sampel / 3 hari, 38 label positif pada 4 episode)

| Detektor | Precision | Recall | F1-Score | FPR | Episode Terdeteksi | Mean Delay (sampel) |
|---|---:|---:|---:|---:|---:|---:|
| `static_threshold` | `1.0000` | `0.6316` | `0.7742` | `0.0000` | `3/4` | `0.00` |
| `moving_average` | `1.0000` | `1.0000` | `1.0000` | `0.0000` | `4/4` | `0.00` |
| `z_score` | `0.7308` | `1.0000` | `0.8444` | `0.0169` | `4/4` | `0.00` |
| `iqr` | `0.4915` | `0.7632` | `0.5979` | `0.0363` | `3/4` | `0.00` |
| `hybrid_statistical` | `0.7755` | `1.0000` | `0.8736` | `0.0133` | `4/4` | `0.00` |

**Analisis komparatif**:
- `static_threshold` memiliki presisi tinggi untuk lonjakan ekstrem, tetapi gagal mendeteksi `PHANTOM_IDLE_LOAD` pada malam hari (`340 W < 650 W`).
- `iqr` gagal mendeteksi `SUDDEN_DROP_OUTAGE` saat sore/malam bervariansi tinggi karena batas bawah `Q1 - 2.2·IQR` menyentuh `0 W`.
- `moving_average` dan `z_score` (dengan proteksi *bounded anomaly freeze* agar episode anomali tidak meracuni jendela baseline) mendeteksi seluruh `4/4` episode. `hybrid_statistical` (kombinasi voting minimal 2 dari 3 metode adaptif) menyeimbangkan ketahanan terhadap false positive (`FPR = 1.33%`) dengan `Recall = 100%` (`F1 = 0.8736`).
- Catatan: hasil di atas berasal dari dataset uji sintetis berlabel (`dataset.py`); evaluasi ulang terhadap telemetry produksi nyata tetap perlu dilakukan setelah data historis InfluxDB terkumpul.
