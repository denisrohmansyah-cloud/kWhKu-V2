# DATABASE SCHEMA — PostgreSQL & InfluxDB 2 OSS (kWh-Ku)

Dokumen ini mendefinisikan skema database relasional (**PostgreSQL 16**) dan time-series (**InfluxDB 2 OSS**), kebijakan retensi, serta strategi backup/restore.

---

## Bagian A — PostgreSQL Schema (Metadata, Relasi, Konfigurasi & Audit)

Seluruh perubahan skema PostgreSQL dikelola melalui **Alembic migrations** (`backend/alembic/versions/`).

### 1. Autentikasi & RBAC

#### `roles`
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `id` | `SERIAL` | `PK` | ID internal role |
| `name` | `VARCHAR(32)` | `UNIQUE, NOT NULL` | `ADMIN`, `PELANGGAN`, `ANALYTICS`, `OPERATOR` |
| `description` | `VARCHAR(255)` | `NULL` | Deskripsi role |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu pembuatan |

#### `permissions`
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `id` | `SERIAL` | `PK` | ID permission |
| `code` | `VARCHAR(64)` | `UNIQUE, NOT NULL` | Contoh: `telemetry:read`, `relay:command`, `customers:write`, `anomalies:write` |
| `description` | `VARCHAR(255)` | `NULL` | Penjelasan hak akses |

#### `role_permissions`
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `role_id` | `INTEGER` | `PK, FK -> roles.id ON DELETE CASCADE` | Relasi ke role |
| `permission_id` | `INTEGER` | `PK, FK -> permissions.id ON DELETE CASCADE` | Relasi ke permission |

#### `users`
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `id` | `UUID` | `PK` | ID unik user |
| `username` | `VARCHAR(64)` | `UNIQUE, NOT NULL` | `admin`, `PLG-001`, dll. |
| `pin_hash` | `VARCHAR(255)` | `NOT NULL` | PBKDF2-SHA256 / bcrypt hash per user |
| `full_name` | `VARCHAR(120)` | `NOT NULL` | Nama tampilan |
| `role_id` | `INTEGER` | `FK -> roles.id, NOT NULL` | Role utama |
| `customer_id` | `VARCHAR(32)` | `FK -> customers.customer_id, NULL` | Terisi jika role `PELANGGAN` |
| `active` | `BOOLEAN` | `NOT NULL, DEFAULT true` | Status aktif |
| `failed_login_attempts` | `INTEGER` | `NOT NULL, DEFAULT 0` | Counter percobaan gagal |
| `locked_until` | `TIMESTAMPTZ` | `NULL` | Batas lockout (15 menit setelah 5x gagal) |
| `last_login_at` | `TIMESTAMPTZ` | `NULL` | Login terakhir |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu pembuatan |

### 2. Lokasi, Pelanggan & Perangkat

#### `locations`
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `id` | `UUID` | `PK` | ID unik lokasi |
| `code` | `VARCHAR(32)` | `UNIQUE, NOT NULL` | Contoh: `LOC-KOST-01` |
| `name` | `VARCHAR(120)` | `NOT NULL` | Nama lokasi/properti |
| `category` | `VARCHAR(64)` | `NOT NULL` | `Kamar Kost`, `Rumah Tangga`, `UMKM & Bisnis`, `Gedung & Kampus` |
| `address` | `TEXT` | `NULL` | Alamat fisik |
| `timezone` | `VARCHAR(64)` | `NOT NULL, DEFAULT 'Asia/Jakarta'` | Zona waktu perhitungan |
| `active` | `BOOLEAN` | `NOT NULL, DEFAULT true` | Status aktif |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu pembuatan |

#### `customers`
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `customer_id` | `VARCHAR(32)` | `PK` | Contoh: `PLG-001` |
| `name` | `VARCHAR(120)` | `NOT NULL` | Nama pelanggan / unit |
| `location_id` | `UUID` | `FK -> locations.id, NULL` | Lokasi properti |
| `mode` | `VARCHAR(16)` | `NOT NULL, DEFAULT 'PASCABAYAR'` | `PASCABAYAR` atau `PRABAYAR` |
| `tariff_rp_per_kwh` | `NUMERIC(12,4)` | `NOT NULL, DEFAULT 1500` | Tarif listrik (presisi 4 desimal, mis. `1444.70`) |
| `power_va` | `INTEGER` | `NOT NULL, DEFAULT 1300` | Daya tersambung (VA) |
| `token_balance_rp` | `NUMERIC(14,2)` | `NOT NULL, DEFAULT 0` | Saldo token (untuk `PRABAYAR`) |
| `monthly_target_rp` | `NUMERIC(14,2)` | `NOT NULL, DEFAULT 0` | Target biaya bulanan |
| `active` | `BOOLEAN` | `NOT NULL, DEFAULT true` | Status aktif |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu pembuatan |

#### `devices`
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `device_id` | `VARCHAR(64)` | `PK` | Contoh: `ESP32-001` (sebelumnya `meterId`) |
| `customer_id` | `VARCHAR(32)` | `FK -> customers.customer_id, NOT NULL` | Pemilik perangkat |
| `location_id` | `UUID` | `FK -> locations.id, NULL` | Lokasi pemasangan |
| `name` | `VARCHAR(120)` | `NULL` | Label perangkat |
| `hardware_type` | `VARCHAR(64)` | `NOT NULL, DEFAULT 'ESP32+PZEM004T+DHT11'` | Tipe hardware |
| `firmware_version` | `VARCHAR(32)` | `NULL` | Versi firmware |
| `api_key_hash` | `VARCHAR(255)` | `NULL` | Hash API key khusus device (fallback ke global key terenkripsi env jika null) |
| `status` | `VARCHAR(16)` | `NOT NULL, DEFAULT 'UNKNOWN'` | `ONLINE`, `OFFLINE`, `UNKNOWN` |
| `last_seen_at` | `TIMESTAMPTZ` | `NULL` | Timestamp telemetry terakhir |
| `last_status_change_at` | `TIMESTAMPTZ` | `NULL` | Terakhir berubah ONLINE/OFFLINE |
| `active` | `BOOLEAN` | `NOT NULL, DEFAULT true` | Status aktif |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu registrasi |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu update |

### 3. Energi, Billing, Power Request & Token

#### `billing_reset_periods` (migrasi `Periode_Reset`)
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `id` | `SERIAL` | `PK` | ID reset |
| `customer_id` | `VARCHAR(32)` | `FK -> customers.customer_id, NOT NULL` | Pelanggan |
| `reset_at` | `TIMESTAMPTZ` | `NOT NULL` | Waktu anchor reset |
| `baseline_energy_kwh` | `DOUBLE PRECISION` | `NOT NULL` | Nilai counter kWh saat reset |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Audit waktu |

#### `power_requests` (migrasi `Pengajuan_Daya`)
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `request_id` | `VARCHAR(32)` | `PK` | Format `DAYA-XXXXXXXX` |
| `customer_id` | `VARCHAR(32)` | `FK -> customers.customer_id, NOT NULL` | Pemohon |
| `current_power_va` | `INTEGER` | `NOT NULL` | Daya saat pengajuan |
| `requested_power_va` | `INTEGER` | `NOT NULL` | Daya yang diajukan |
| `reason` | `VARCHAR(500)` | `NOT NULL` | Alasan pengajuan |
| `status` | `VARCHAR(16)` | `NOT NULL, DEFAULT 'MENUNGGU'` | `MENUNGGU`, `DISETUJUI`, `DITOLAK` |
| `approved_tariff_rp_per_kwh` | `NUMERIC(12,4)` | `NULL` | Tarif golongan yang ditetapkan saat disetujui |
| `reviewed_by` | `VARCHAR(64)` | `NULL` | Username admin peninjau |
| `reviewed_at` | `TIMESTAMPTZ` | `NULL` | Waktu keputusan |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu pengajuan |

#### `token_ledger` (migrasi `Token`)
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `id` | `SERIAL` | `PK` | ID transaksi token |
| `customer_id` | `VARCHAR(32)` | `FK -> customers.customer_id, NOT NULL` | Pelanggan prabayar |
| `amount_rp` | `NUMERIC(14,2)` | `NOT NULL` | Nominal penambahan |
| `balance_after_rp` | `NUMERIC(14,2)` | `NOT NULL` | Saldo setelah transaksi |
| `token_code` | `VARCHAR(32)` | `NOT NULL` | Kode 20 digit format `XXXX-XXXX-XXXX-XXXX-XXXX` |
| `note` | `VARCHAR(255)` | `NULL` | Catatan |
| `created_by` | `VARCHAR(64)` | `NOT NULL` | Username admin |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu dibuat |

### 4. Alarm, Relay & Incident

#### `alarm_configs` (migrasi `Konfigurasi_Alarm`)
| Kolom | Tipe | Default | Keterangan |
|---|---|---|---|
| `customer_id` | `VARCHAR(32)` | `PK, FK -> customers.customer_id` | Satu konfigurasi per pelanggan |
| `alarm_enabled` | `BOOLEAN` | `true` | Master switch notifikasi Telegram |
| `alarm_device_offline_enabled` | `BOOLEAN` | `true` | Notifikasi perangkat offline/recovery |
| `buzzer_enabled` | `BOOLEAN` | `true` | Flag buzzer |
| `alarm_voltage_min_enabled` | `BOOLEAN` | `true` | Flag tegangan rendah |
| `alarm_voltage_max_enabled` | `BOOLEAN` | `true` | Flag tegangan tinggi |
| `alarm_current_max_enabled` | `BOOLEAN` | `true` | Flag arus tinggi |
| `alarm_power_max_enabled` | `BOOLEAN` | `true` | Flag daya tinggi |
| `alarm_frequency_min_enabled` | `BOOLEAN` | `true` | Flag frekuensi rendah |
| `alarm_frequency_max_enabled` | `BOOLEAN` | `true` | Flag frekuensi tinggi |
| `alarm_power_factor_min_enabled` | `BOOLEAN` | `true` | Flag PF rendah |
| `alarm_temperature_max_enabled` | `BOOLEAN` | `true` | Flag suhu tinggi |
| `alarm_humidity_min_enabled` | `BOOLEAN` | `true` | Flag kelembapan rendah |
| `alarm_humidity_max_enabled` | `BOOLEAN` | `true` | Flag kelembapan tinggi |
| `min_voltage_v` | `DOUBLE PRECISION` | `198.0` | Rentang 0..300 |
| `max_voltage_v` | `DOUBLE PRECISION` | `231.0` | Rentang 0..300 |
| `max_current_a` | `DOUBLE PRECISION` | `4.0` | Rentang 0.001..1000 |
| `max_power_w` | `DOUBLE PRECISION` | `800.0` | Rentang 0..10000000 |
| `min_frequency_hz` | `DOUBLE PRECISION` | `49.5` | Rentang 0..1000 |
| `max_frequency_hz` | `DOUBLE PRECISION` | `50.5` | Rentang 0..1000 |
| `min_power_factor` | `DOUBLE PRECISION` | `0.85` | Rentang 0..1 |
| `max_temperature_c` | `DOUBLE PRECISION` | `30.0` | Rentang 0..50 |
| `min_humidity_pct` | `DOUBLE PRECISION` | `40.0` | Rentang 0..100 |
| `max_humidity_pct` | `DOUBLE PRECISION` | `70.0` | Rentang 0..100 |
| `reminder_enabled` | `BOOLEAN` | `true` | Pengingat berkala |
| `reminder_interval_minutes` | `INTEGER` | `30` | Rentang 5..1440 |
| `updated_at` | `TIMESTAMPTZ` | `now()` | Waktu update |
| `updated_by` | `VARCHAR(64)` | `'SYSTEM_DEFAULT'` | Pelaku update |

#### `alarm_states` (migrasi `KWHKU_ALARM_STATE_*`)
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `customer_id` | `VARCHAR(32)` | `PK, FK -> customers.customer_id` | Pelanggan |
| `active_alerts` | `JSONB` | `NOT NULL, DEFAULT '{}'` | Map parameter abnormal aktif (`key -> {label, value, unit, limit}`) |
| `last_reminder_at` | `TIMESTAMPTZ` | `NULL` | Timestamp pengingat terakhir |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu evaluasi terakhir |

#### `relay_configs` (migrasi `Konfigurasi_Relay`)
| Kolom | Tipe | Default | Keterangan |
|---|---|---|---|
| `customer_id` | `VARCHAR(32)` | `PK, FK -> customers.customer_id` | Pelanggan |
| `enabled` | `BOOLEAN` | `false` | Kendali relay aktif/nonaktif |
| `mode` | `VARCHAR(16)` | `'MANUAL'` | `MANUAL` atau `AUTO` |
| `auto_recover` | `BOOLEAN` | `true` | Pemulihan otomatis setelah stabil |
| `recover_stable_seconds` | `INTEGER` | `60` | Rentang 10..600 |
| 10 flag interlock (`alarm_*_enabled`) | `BOOLEAN` | `false` | Disinkronkan dua arah dengan `alarm_configs` |
| `updated_at` | `TIMESTAMPTZ` | `now()` | Waktu update |
| `updated_by` | `VARCHAR(64)` | `'SYSTEM_DEFAULT'` | Pelaku update |

#### `relay_commands` (migrasi `Perintah_Relay`)
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `command_id` | `VARCHAR(64)` | `PK` | `RLY-...` atau `RLY-TG-...` |
| `customer_id` | `VARCHAR(32)` | `FK -> customers.customer_id, NOT NULL` | Pelanggan |
| `device_id` | `VARCHAR(64)` | `FK -> devices.device_id, NOT NULL` | Perangkat |
| `mode` | `VARCHAR(16)` | `NOT NULL` | `MANUAL` atau `AUTO_RESET` |
| `desired_state` | `VARCHAR(8)` | `NOT NULL` | `ON` atau `OFF` |
| `reason` | `VARCHAR(255)` | `NULL` | Alasan perintah |
| `status` | `VARCHAR(16)` | `NOT NULL, DEFAULT 'PENDING'` | `PENDING`, `ACKNOWLEDGED`, `FAILED`, `EXPIRED`, `SUPERSEDED` |
| `actual_state` | `VARCHAR(16)` | `NULL` | Output GPIO hasil ACK |
| `detail` | `VARCHAR(255)` | `NULL` | Detail dari firmware / mismatch |
| `created_by` | `VARCHAR(64)` | `NOT NULL` | Username / `TELEGRAM:<chatId>` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu antre |
| `ack_at` | `TIMESTAMPTZ` | `NULL` | Waktu ACK |

#### `relay_statuses` (migrasi `Status_Relay`)
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `device_id` | `VARCHAR(64)` | `PK, FK -> devices.device_id` | Status heartbeat terbaru per device |
| `customer_id` | `VARCHAR(32)` | `FK -> customers.customer_id, NOT NULL` | Pelanggan |
| `output_state` | `VARCHAR(16)` | `NOT NULL, DEFAULT 'UNKNOWN'` | `ON`, `OFF`, `UNKNOWN` |
| `reason` | `VARCHAR(255)` | `NULL` | Alasan output |
| `decision_state` | `VARCHAR(16)` | `NOT NULL, DEFAULT 'UNKNOWN'` | `ON`, `OFF`, `WAIT`, `UNKNOWN` |
| `decision_reason` | `VARCHAR(255)` | `NULL` | Alasan keputusan firmware |
| `voltage_v`, `current_a`, `power_w`, `energy_kwh`, `frequency_hz`, `power_factor`, `temperature_c`, `humidity_pct` | `DOUBLE PRECISION` | `NULL` | Snapshot sensor terakhir dari heartbeat |
| `last_reported_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Acuan freshness 15 detik |

#### `relay_events` (migrasi `Log_Relay`)
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `id` | `SERIAL` | `PK` | ID event |
| `timestamp` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now(), INDEX` | Waktu kejadian |
| `customer_id` | `VARCHAR(32)` | `NOT NULL, INDEX` | Pelanggan |
| `device_id` | `VARCHAR(64)` | `NOT NULL, INDEX` | Perangkat |
| `event` | `VARCHAR(48)` | `NOT NULL` | `STATE_CHANGE`, `CONFIG_UPDATED`, `COMMAND_QUEUED`, `COMMAND_ACK`, `COMMAND_STATE_MISMATCH`, `COMMAND_EXPIRED`, `COMMAND_SUPERSEDED`, dll. |
| `state` | `VARCHAR(16)` | `NULL` | State terkait |
| `reason` | `VARCHAR(255)` | `NULL` | Alasan |
| `source` | `VARCHAR(32)` | `NOT NULL` | `ESP32`, `WEBSITE`, `TELEGRAM`, `SERVER` |
| `detail` | `VARCHAR(255)` | `NULL` | Detail tambahan / `commandId` |

#### `incident_logs` (migrasi `Log_Gangguan`)
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `id` | `SERIAL` | `PK` | ID insiden |
| `timestamp` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now(), INDEX` | Waktu kejadian |
| `customer_id` | `VARCHAR(32)` | `NOT NULL, INDEX` | Pelanggan |
| `device_id` | `VARCHAR(64)` | `NOT NULL, INDEX` | Perangkat |
| `event_type` | `VARCHAR(48)` | `NOT NULL` | `INVALID_MEASUREMENT`, `ENERGY_COUNTER_DROP`, `CONNECTION_LOST`, `CONNECTION_RESTORED` |
| `severity` | `VARCHAR(16)` | `NOT NULL` | `INFO`, `WARNING`, `CRITICAL` |
| `message` | `TEXT` | `NOT NULL` | Pesan deskriptif |
| `resolved_at` | `TIMESTAMPTZ` | `NULL` | Waktu pemulihan |

### 5. Telegram, Anomaly Metadata & Settings

#### `telegram_links`, `telegram_link_codes`, `telegram_webhook_updates`
- `telegram_links`: `chat_id (PK)`, `customer_id (UNIQUE, FK)`, `username`, `telegram_username`, `linked_at`.
- `telegram_link_codes`: `code (PK, 6 digit)`, `customer_id`, `username`, `expires_at`, `used_at`.
- `telegram_webhook_updates`: `update_id (BIGINT PK)`, `processed_at`.

#### `anomaly_records`
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `id` | `UUID` | `PK` | ID anomali |
| `device_id` | `VARCHAR(64)` | `FK -> devices.device_id, NOT NULL, INDEX` | Perangkat |
| `customer_id` | `VARCHAR(32)` | `FK -> customers.customer_id, NOT NULL, INDEX` | Pelanggan |
| `location_id` | `UUID` | `FK -> locations.id, NULL` | Lokasi |
| `detected_at` | `TIMESTAMPTZ` | `NOT NULL, INDEX` | Timestamp kejadian anomali |
| `anomaly_type` | `VARCHAR(64)` | `NOT NULL` | Misal `POWER_SPIKE`, `VOLTAGE_DROP`, `THERMAL_DRIFT`, `IDLE_PHANTOM_LOAD` |
| `severity` | `VARCHAR(16)` | `NOT NULL` | `LOW`, `MEDIUM`, `HIGH`, `CRITICAL` |
| `score` | `DOUBLE PRECISION` | `NOT NULL` | Skor anomali (mis. `0.0..1.0` atau z-score) |
| `metric_name` | `VARCHAR(64)` | `NULL` | Parameter utama (`power_w`, `current_a`, dll.) |
| `metric_value` | `DOUBLE PRECISION` | `NULL` | Nilai saat anomali |
| `expected_range` | `VARCHAR(64)` | `NULL` | Rentang normal estimasi |
| `model_version` | `VARCHAR(32)` | `NOT NULL, DEFAULT 'v1'` | Versi model/detector |
| `description` | `TEXT` | `NULL` | Penjelasan |
| `acknowledged` | `BOOLEAN` | `NOT NULL, DEFAULT false` | Status konfirmasi operator/pelanggan |
| `acknowledged_by` | `VARCHAR(64)` | `NULL` | User yang mengakui |
| `acknowledged_at` | `TIMESTAMPTZ` | `NULL` | Waktu acknowledgement |

#### `app_settings` (mengaktifkan `SHEETS.settings`)
| Kolom | Tipe | Constraint | Keterangan |
|---|---|---|---|
| `key` | `VARCHAR(64)` | `PK` | Misal `default_tariff_rp_per_kwh`, `device_offline_minutes`, `relay_heartbeat_stale_seconds` |
| `value` | `JSONB` | `NOT NULL` | Nilai setting terstruktur |
| `description` | `VARCHAR(255)` | `NULL` | Dokumentasi setting |
| `updated_by` | `VARCHAR(64)` | `NULL` | Pelaku perubahan |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL, DEFAULT now()` | Waktu update |

---

## Bagian B — InfluxDB 2 OSS Schema (4 Buckets)

Organization: `kwhku` (dikonfigurasi lewat `INFLUXDB_ORG`).

### 1. Bucket `kwhku_electrical`
- **Measurement**: `electrical_reading`
- **Tags**: `customer_id`, `device_id`, `location_id` (opsional jika sudah terhubung ke lokasi), `source`
- **Fields**:
  - `voltage_v` (`float64`)
  - `current_a` (`float64`)
  - `power_w` (`float64`)
  - `energy_kwh` (`float64`, counter kumulatif presisi penuh)
  - `frequency_hz` (`float64`)
  - `power_factor` (`float64`)
- **Timestamp**: `timestamp` sensor (UTC, fallback waktu server saat diterima)
- **Retention Policy**: `365d` (31.536.000 detik) — menyimpan histori konsumsi & audit energi minimal 1 tahun penuh.

### 2. Bucket `kwhku_environment`
- **Measurement**: `environment_reading`
- **Tags**: `customer_id`, `device_id`, `location_id`, `source`
- **Fields**:
  - `temperature_c` (`float64`)
  - `humidity_pct` (`float64`)
- **Retention Policy**: `180d` (15.552.000 detik).

### 3. Bucket `kwhku_device_status`
- **Measurement**: `device_status`
- **Tags**: `customer_id`, `device_id`, `location_id`, `status_type` (`TELEMETRY_ONLINE`, `WATCHDOG_OFFLINE`, `RELAY_HEARTBEAT`, `RELAY_ACK`)
- **Fields**:
  - `online` (`bool`)
  - `status` (`string`: `ONLINE` / `OFFLINE`)
  - `output_state` (`string`: `ON` / `OFF` / `UNKNOWN`)
  - `decision_state` (`string`: `ON` / `OFF` / `WAIT` / `UNKNOWN`)
  - `rssi_dbm` (`float64`, opsional)
  - `detail` (`string`)
- **Retention Policy**: `90d` (7.776.000 detik).

### 4. Bucket `kwhku_anomaly`
- **Measurement**: `anomaly_event`
- **Tags**: `customer_id`, `device_id`, `location_id`, `anomaly_type`, `severity`, `model_version`
- **Fields**:
  - `anomaly_id` (`string`, referensi UUID PostgreSQL `anomaly_records.id`)
  - `score` (`float64`)
  - `metric_value` (`float64`)
  - `metric_name` (`string`)
  - `description` (`string`)
- **Retention Policy**: `365d` (31.536.000 detik).

---

## Bagian C — Strategi Retention, Backup & Restore

### 1. Ringkasan Retention Policy
| Penyimpanan | Data / Bucket | Retensi | Catatan |
|---|---|---|---|
| InfluxDB | `kwhku_electrical` | 365 hari | Dapat diperpanjang ke `0` (infinite) atau downsample harian untuk arsip tahunan |
| InfluxDB | `kwhku_environment` | 180 hari | Data suhu/kelembapan DHT11 |
| InfluxDB | `kwhku_device_status` | 90 hari | Heartbeat 4 detik & event koneksi |
| InfluxDB | `kwhku_anomaly` | 365 hari | Audit deteksi anomali |
| PostgreSQL | Seluruh tabel relasional | Permanen | Di-backup harian via `pg_dump` |

### 2. Prosedur Backup (`backend/scripts/backup.sh`)
- **PostgreSQL**:
  ```bash
  docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > backups/postgres_${TS}.dump
  ```
- **InfluxDB 2 OSS**:
  ```bash
  docker compose exec -T influxdb influx backup /tmp/influx_backup_${TS} --token "$INFLUXDB_TOKEN"
  docker cp "$(docker compose ps -q influxdb)":/tmp/influx_backup_${TS} backups/influx_${TS}
  ```

### 3. Prosedur Restore (`backend/scripts/restore.sh`)
- **PostgreSQL**:
  ```bash
  docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists < backups/postgres_${TS}.dump
  ```
- **InfluxDB 2 OSS**:
  ```bash
  docker cp backups/influx_${TS} "$(docker compose ps -q influxdb)":/tmp/influx_restore_${TS}
  docker compose exec -T influxdb influx restore /tmp/influx_restore_${TS} --token "$INFLUXDB_TOKEN" --full
  ```
- Uji restore wajib dijalankan di environment staging sebelum mengaktifkan mode produksi.
