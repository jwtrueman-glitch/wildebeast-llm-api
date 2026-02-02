# AliviaMed Device Ops API

FastAPI service for tracking post-op knee devices, logging cases, and forecasting usage by doctor and area. This keeps device location, case history, and doctor activity in one clean system so you can maximize utilization of a fixed fleet.

## Core workflow

1. Register devices (fleet size target defaults to 147).
2. Register doctors with region and city.
3. Log each case installation (device + doctor + hospital).
4. Close cases when devices return.
5. Use analytics and forecasts to plan growth.

## Data model summary

- **devices**: device_id, serial_number, status, location, assigned doctor or patient.
- **doctors**: doctor_id, name, region, city, active flag.
- **cases**: device_id, doctor_id, installed_at, removed_at, hospital, area.
- **device_events**: timestamped movement history.

## API endpoints

### Devices
- `POST /api/v1/devices`
- `GET /api/v1/devices`
- `GET /api/v1/devices/{device_id}`
- `PATCH /api/v1/devices/{device_id}`

### Doctors
- `POST /api/v1/doctors`
- `GET /api/v1/doctors`
- `GET /api/v1/doctors/{doctor_id}`
- `PATCH /api/v1/doctors/{doctor_id}`

### Cases
- `POST /api/v1/cases`
- `GET /api/v1/cases`
- `PATCH /api/v1/cases/{case_id}/complete`

### Device events
- `POST /api/v1/device-events`
- `GET /api/v1/device-events`

### Analytics
- `GET /api/v1/analytics/device-summary`
- `GET /api/v1/analytics/doctor-summary?month=YYYY-MM`
- `GET /api/v1/analytics/area-summary?dimension=region|city|hospital|area`

### Forecast
- `GET /api/v1/forecast/usage`

## Doctor classification (2026 plan)

Used in `analytics/doctor-summary` with recommended follow-up cadence:

- AAA: 5+ cases per month, visit weekly, contact 1-2x per week
- AA: 1-4 cases per month, visit every 2 weeks, contact weekly
- A: 0 cases per month, visit monthly, contact every 2 weeks

Note: The source plan says ">4" cases for AAA. This API treats 4 as AA to avoid a gap in classification. Update `classify_doctor` if you want 4 to be AAA.

## Forecast method

The usage forecast uses a simple linear trend over the last N months (default 6) and projects the next horizon months (default 3). It is directional by design and improves as you record more cases.

## Environment variables

- `ALIVIAMED_DB_PATH` (default: `aliviamed.db`)
- `ALIVIAMED_FLEET_TARGET` (default: `147`)

## Local setup

```bash
pip install -r requirements.txt
uvicorn app:app --reload --host 0.0.0.0 --port 8000
```

## Example payloads

Create a device:
```json
{
  "serial_number": "KNEE-001",
  "status": "available",
  "location_type": "warehouse",
  "location_name": "GDL Main"
}
```

Create a doctor:
```json
{
  "name": "Dr. Jane Smith",
  "region": "Jalisco",
  "city": "Guadalajara"
}
```

Log a case:
```json
{
  "device_id": "device-uuid",
  "doctor_id": "doctor-uuid",
  "patient_name": "Patient A",
  "hospital": "Hospital San Javier",
  "installed_at": "2026-01-12T08:00:00Z"
}
```
