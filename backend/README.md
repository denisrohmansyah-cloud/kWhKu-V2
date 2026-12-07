# kWh-Ku Backend (FastAPI + InfluxDB 2 OSS + PostgreSQL)

## Menjalankan dengan Docker Compose

1. Salin `.env.example` menjadi `.env` di root repository dan ubah seluruh password/token/secret.
2. Jalankan stack:
   ```bash
   docker compose up -d --build
   ```
3. Jalankan seed awal (opsional untuk data demo & role default):
   ```bash
   docker compose exec backend python -m scripts.seed
   ```
4. Verifikasi health check:
   ```bash
   curl http://localhost:8000/api/v1/health
   ```

## Menjalankan Pengujian Lokal

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -v
```

## Backup & Restore

- Backup: `./backend/scripts/backup.sh`
- Restore: `./backend/scripts/restore.sh <timestamp>`
