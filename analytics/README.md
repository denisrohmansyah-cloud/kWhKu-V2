# kWh-Ku Anomaly Detection & Analytics

Modul analytics berbasis Python (terpisah dari firmware ESP32) untuk menganalisis pola konsumsi listrik dari backend FastAPI dan melaporkan temuan anomali statistik ke `POST /api/v1/anomalies`.

## Pemisahan Konsep

- **Electrical Safety Alarm** (overvoltage, overcurrent, overtemperature) dievaluasi real-time di firmware ESP32 dan `AlarmService` backend.
- **Statistical Energy Anomaly** (lonjakan beban, beban hantu malam hari, penurunan mendadak, drift konsumsi) dianalisis oleh modul ini tanpa memicu relay secara langsung.

## Menjalankan Evaluasi Dataset Uji

```bash
cd analytics
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m kwhku_analytics.pipeline --mode evaluate
```

## Menjalankan Pengujian

```bash
pytest -v
```
