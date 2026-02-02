from datetime import datetime, timezone
import os
import uuid

from fastapi import FastAPI, HTTPException, Query

from db import fetch_all, fetch_one, get_conn, init_db
from models import (
    AreaSummary,
    Case,
    CaseClose,
    CaseCreate,
    CaseStatus,
    Device,
    DeviceCreate,
    DeviceEvent,
    DeviceEventCreate,
    DeviceEventType,
    DeviceStatus,
    DeviceSummary,
    DeviceUpdate,
    Doctor,
    DoctorCreate,
    DoctorSummary,
    DoctorUpdate,
    LocationType,
    UsageForecast,
)

DB_PATH = os.getenv("ALIVIAMED_DB_PATH", "aliviamed.db")
FLEET_TARGET = int(os.getenv("ALIVIAMED_FLEET_TARGET", "147"))

CARE_PLAYBOOK = {
    "AAA": {
        "visit": "1x per week",
        "contact": "1-2x per week",
    },
    "AA": {
        "visit": "1x every 2 weeks",
        "contact": "1x per week",
    },
    "A": {
        "visit": "1x per month",
        "contact": "1x every 2 weeks",
    },
}

EVENT_STATUS_MAP = {
    DeviceEventType.install: DeviceStatus.installed,
    DeviceEventType.remove: DeviceStatus.available,
    DeviceEventType.check_in: DeviceStatus.available,
    DeviceEventType.check_out: DeviceStatus.in_transit,
    DeviceEventType.maintenance: DeviceStatus.maintenance,
    DeviceEventType.transfer: DeviceStatus.in_transit,
    DeviceEventType.inventory: DeviceStatus.available,
}

app = FastAPI(
    title="AliviaMed Device Ops API",
    description="Device tracking, case logging, and usage forecasts for post-op knee devices.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)


@app.on_event("startup")
def on_startup() -> None:
    init_db(DB_PATH)


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def add_months(value: datetime, months: int) -> datetime:
    total_month = (value.year * 12) + (value.month - 1) + months
    year = total_month // 12
    month = (total_month % 12) + 1
    return datetime(year, month, 1, tzinfo=timezone.utc)


def month_window(month: str | None) -> tuple[datetime, datetime, str]:
    now = utc_now()
    if month:
        try:
            year_str, month_str = month.split("-")
            year = int(year_str)
            month_value = int(month_str)
            start = datetime(year, month_value, 1, tzinfo=timezone.utc)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail="month must be in YYYY-MM format",
            ) from exc
    else:
        start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    end = add_months(start, 1)
    return start, end, start.strftime("%Y-%m")


def classify_doctor(cases_count: int) -> str:
    if cases_count >= 5:
        return "AAA"
    if cases_count >= 1:
        return "AA"
    return "A"


def build_month_series(end_month: datetime, months: int) -> list[datetime]:
    months = max(1, months)
    start = add_months(end_month, -(months - 1))
    return [add_months(start, offset) for offset in range(months)]


def linear_forecast(counts: list[int], horizon: int) -> tuple[list[float], float]:
    if not counts:
        return [0.0 for _ in range(horizon)], 0.0
    n = len(counts)
    mean_x = (n - 1) / 2
    mean_y = sum(counts) / n
    denom = sum((x - mean_x) ** 2 for x in range(n))
    slope = 0.0
    if denom:
        slope = sum(
            (x - mean_x) * (y - mean_y) for x, y in enumerate(counts)
        ) / denom
    forecast = []
    for step in range(1, horizon + 1):
        future_x = (n - 1) + step
        value = mean_y + slope * (future_x - mean_x)
        forecast.append(max(0.0, value))
    return forecast, slope


def require_device(conn, device_id: str) -> dict:
    device = fetch_one(conn, "SELECT * FROM devices WHERE device_id = ?", (device_id,))
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    return device


def require_doctor(conn, doctor_id: str) -> dict:
    doctor = fetch_one(conn, "SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,))
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return doctor


@app.get("/")
def root() -> dict:
    return {
        "service": "AliviaMed Device Ops API",
        "version": "1.0.0",
        "status": "operational",
        "endpoints": {
            "health": "/health",
            "devices": "/api/v1/devices",
            "doctors": "/api/v1/doctors",
            "cases": "/api/v1/cases",
            "device_events": "/api/v1/device-events",
            "analytics": "/api/v1/analytics",
            "forecast": "/api/v1/forecast/usage",
        },
    }


@app.get("/health")
def health_check() -> dict:
    return {"status": "healthy", "service": "aliviamed-device-ops"}


@app.post("/api/v1/devices", response_model=Device, status_code=201)
def create_device(device: DeviceCreate) -> dict:
    device_id = str(uuid.uuid4())
    now = utc_now()
    with get_conn(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO devices (
                device_id,
                serial_number,
                status,
                location_type,
                location_name,
                assigned_doctor_id,
                assigned_patient,
                last_event_at,
                notes,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                device_id,
                device.serial_number,
                device.status.value,
                device.location_type.value if device.location_type else None,
                device.location_name,
                device.assigned_doctor_id,
                device.assigned_patient,
                to_iso(now),
                device.notes,
                to_iso(now),
            ),
        )
        event_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO device_events (
                event_id,
                device_id,
                event_type,
                timestamp,
                location_type,
                location_name,
                doctor_id,
                case_id,
                notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                device_id,
                DeviceEventType.inventory.value,
                to_iso(now),
                device.location_type.value if device.location_type else None,
                device.location_name,
                device.assigned_doctor_id,
                None,
                "Initial inventory record",
            ),
        )
        stored = fetch_one(conn, "SELECT * FROM devices WHERE device_id = ?", (device_id,))
    return stored


@app.get("/api/v1/devices", response_model=list[Device])
def list_devices(
    status: DeviceStatus | None = None,
    location_type: LocationType | None = None,
    doctor_id: str | None = None,
) -> list[dict]:
    query = "SELECT * FROM devices WHERE 1 = 1"
    params: list = []
    if status:
        query += " AND status = ?"
        params.append(status.value)
    if location_type:
        query += " AND location_type = ?"
        params.append(location_type.value)
    if doctor_id:
        query += " AND assigned_doctor_id = ?"
        params.append(doctor_id)
    query += " ORDER BY created_at DESC"
    with get_conn(DB_PATH) as conn:
        return fetch_all(conn, query, tuple(params))


@app.get("/api/v1/devices/{device_id}", response_model=Device)
def get_device(device_id: str) -> dict:
    with get_conn(DB_PATH) as conn:
        device = require_device(conn, device_id)
    return device


@app.patch("/api/v1/devices/{device_id}", response_model=Device)
def update_device(device_id: str, update: DeviceUpdate) -> dict:
    updates: dict[str, str | None] = {}
    if update.serial_number is not None:
        updates["serial_number"] = update.serial_number
    if update.status is not None:
        updates["status"] = update.status.value
    if update.location_type is not None:
        updates["location_type"] = update.location_type.value
    if update.location_name is not None:
        updates["location_name"] = update.location_name
    if update.assigned_doctor_id is not None:
        updates["assigned_doctor_id"] = update.assigned_doctor_id
    if update.assigned_patient is not None:
        updates["assigned_patient"] = update.assigned_patient
    if update.notes is not None:
        updates["notes"] = update.notes
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    updates["last_event_at"] = to_iso(utc_now())
    set_clause = ", ".join(f"{key} = ?" for key in updates.keys())
    values = list(updates.values()) + [device_id]
    with get_conn(DB_PATH) as conn:
        require_device(conn, device_id)
        conn.execute(
            f"UPDATE devices SET {set_clause} WHERE device_id = ?",
            tuple(values),
        )
        stored = fetch_one(conn, "SELECT * FROM devices WHERE device_id = ?", (device_id,))
    return stored


@app.post("/api/v1/doctors", response_model=Doctor, status_code=201)
def create_doctor(doctor: DoctorCreate) -> dict:
    doctor_id = str(uuid.uuid4())
    now = utc_now()
    with get_conn(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO doctors (
                doctor_id,
                name,
                specialty,
                region,
                city,
                is_active,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doctor_id,
                doctor.name,
                doctor.specialty,
                doctor.region,
                doctor.city,
                1 if doctor.is_active else 0,
                to_iso(now),
            ),
        )
        stored = fetch_one(conn, "SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,))
        if stored:
            stored["is_active"] = bool(stored["is_active"])
    return stored


@app.get("/api/v1/doctors", response_model=list[Doctor])
def list_doctors(
    region: str | None = None,
    city: str | None = None,
    is_active: bool | None = None,
) -> list[dict]:
    query = "SELECT * FROM doctors WHERE 1 = 1"
    params: list = []
    if region:
        query += " AND region = ?"
        params.append(region)
    if city:
        query += " AND city = ?"
        params.append(city)
    if is_active is not None:
        query += " AND is_active = ?"
        params.append(1 if is_active else 0)
    query += " ORDER BY name ASC"
    with get_conn(DB_PATH) as conn:
        rows = fetch_all(conn, query, tuple(params))
    for row in rows:
        row["is_active"] = bool(row["is_active"])
    return rows


@app.get("/api/v1/doctors/{doctor_id}", response_model=Doctor)
def get_doctor(doctor_id: str) -> dict:
    with get_conn(DB_PATH) as conn:
        doctor = require_doctor(conn, doctor_id)
        doctor["is_active"] = bool(doctor["is_active"])
    return doctor


@app.patch("/api/v1/doctors/{doctor_id}", response_model=Doctor)
def update_doctor(doctor_id: str, update: DoctorUpdate) -> dict:
    updates: dict[str, str | int] = {}
    if update.name is not None:
        updates["name"] = update.name
    if update.specialty is not None:
        updates["specialty"] = update.specialty
    if update.region is not None:
        updates["region"] = update.region
    if update.city is not None:
        updates["city"] = update.city
    if update.is_active is not None:
        updates["is_active"] = 1 if update.is_active else 0
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    set_clause = ", ".join(f"{key} = ?" for key in updates.keys())
    values = list(updates.values()) + [doctor_id]
    with get_conn(DB_PATH) as conn:
        require_doctor(conn, doctor_id)
        conn.execute(
            f"UPDATE doctors SET {set_clause} WHERE doctor_id = ?",
            tuple(values),
        )
        stored = fetch_one(conn, "SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,))
        if stored:
            stored["is_active"] = bool(stored["is_active"])
    return stored


@app.post("/api/v1/device-events", response_model=DeviceEvent, status_code=201)
def create_device_event(event: DeviceEventCreate) -> dict:
    event_id = str(uuid.uuid4())
    timestamp = event.timestamp or utc_now()
    with get_conn(DB_PATH) as conn:
        device = require_device(conn, event.device_id)
        conn.execute(
            """
            INSERT INTO device_events (
                event_id,
                device_id,
                event_type,
                timestamp,
                location_type,
                location_name,
                doctor_id,
                case_id,
                notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                event.device_id,
                event.event_type.value,
                to_iso(timestamp),
                event.location_type.value if event.location_type else None,
                event.location_name,
                event.doctor_id,
                event.case_id,
                event.notes,
            ),
        )

        new_status = event.device_status or EVENT_STATUS_MAP.get(event.event_type)
        location_type = (
            event.location_type.value if event.location_type else device.get("location_type")
        )
        location_name = event.location_name or device.get("location_name")
        assigned_doctor_id = event.doctor_id or device.get("assigned_doctor_id")

        updates = {
            "status": new_status.value if new_status else device.get("status"),
            "location_type": location_type,
            "location_name": location_name,
            "assigned_doctor_id": assigned_doctor_id,
            "last_event_at": to_iso(timestamp),
        }
        conn.execute(
            """
            UPDATE devices
            SET status = ?, location_type = ?, location_name = ?, assigned_doctor_id = ?, last_event_at = ?
            WHERE device_id = ?
            """,
            (
                updates["status"],
                updates["location_type"],
                updates["location_name"],
                updates["assigned_doctor_id"],
                updates["last_event_at"],
                event.device_id,
            ),
        )
        stored = fetch_one(
            conn,
            "SELECT * FROM device_events WHERE event_id = ?",
            (event_id,),
        )
    return stored


@app.get("/api/v1/device-events", response_model=list[DeviceEvent])
def list_device_events(
    device_id: str | None = None,
    doctor_id: str | None = None,
    case_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    query = "SELECT * FROM device_events WHERE 1 = 1"
    params: list = []
    if device_id:
        query += " AND device_id = ?"
        params.append(device_id)
    if doctor_id:
        query += " AND doctor_id = ?"
        params.append(doctor_id)
    if case_id:
        query += " AND case_id = ?"
        params.append(case_id)
    query += " ORDER BY timestamp DESC LIMIT ?"
    params.append(limit)
    with get_conn(DB_PATH) as conn:
        return fetch_all(conn, query, tuple(params))


@app.post("/api/v1/cases", response_model=Case, status_code=201)
def create_case(case: CaseCreate) -> dict:
    case_id = str(uuid.uuid4())
    installed_at = case.installed_at or utc_now()
    with get_conn(DB_PATH) as conn:
        require_device(conn, case.device_id)
        require_doctor(conn, case.doctor_id)

        active_case = fetch_one(
            conn,
            "SELECT case_id FROM cases WHERE device_id = ? AND status = ?",
            (case.device_id, CaseStatus.active.value),
        )
        if active_case:
            raise HTTPException(status_code=409, detail="Device already has an active case")

        conn.execute(
            """
            INSERT INTO cases (
                case_id,
                device_id,
                doctor_id,
                patient_name,
                procedure_name,
                area,
                hospital,
                installed_at,
                removed_at,
                status,
                therapy_days,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                case_id,
                case.device_id,
                case.doctor_id,
                case.patient_name,
                case.procedure_name,
                case.area,
                case.hospital,
                to_iso(installed_at),
                None,
                CaseStatus.active.value,
                case.therapy_days,
                to_iso(utc_now()),
            ),
        )

        location_type = (
            LocationType.hospital.value if case.hospital else LocationType.patient.value
        )
        location_name = case.hospital or case.patient_name
        conn.execute(
            """
            UPDATE devices
            SET status = ?, location_type = ?, location_name = ?, assigned_doctor_id = ?, assigned_patient = ?, last_event_at = ?
            WHERE device_id = ?
            """,
            (
                DeviceStatus.installed.value,
                location_type,
                location_name,
                case.doctor_id,
                case.patient_name,
                to_iso(installed_at),
                case.device_id,
            ),
        )

        event_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO device_events (
                event_id,
                device_id,
                event_type,
                timestamp,
                location_type,
                location_name,
                doctor_id,
                case_id,
                notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                case.device_id,
                DeviceEventType.install.value,
                to_iso(installed_at),
                location_type,
                location_name,
                case.doctor_id,
                case_id,
                "Case installed",
            ),
        )
        stored = fetch_one(conn, "SELECT * FROM cases WHERE case_id = ?", (case_id,))
    return stored


@app.get("/api/v1/cases", response_model=list[Case])
def list_cases(
    status: CaseStatus | None = None,
    doctor_id: str | None = None,
    device_id: str | None = None,
    month: str | None = None,
) -> list[dict]:
    query = "SELECT * FROM cases WHERE 1 = 1"
    params: list = []
    if status:
        query += " AND status = ?"
        params.append(status.value)
    if doctor_id:
        query += " AND doctor_id = ?"
        params.append(doctor_id)
    if device_id:
        query += " AND device_id = ?"
        params.append(device_id)
    if month:
        start, end, _ = month_window(month)
        query += " AND installed_at >= ? AND installed_at < ?"
        params.extend([to_iso(start), to_iso(end)])
    query += " ORDER BY installed_at DESC"
    with get_conn(DB_PATH) as conn:
        return fetch_all(conn, query, tuple(params))


@app.patch("/api/v1/cases/{case_id}/complete", response_model=Case)
def complete_case(case_id: str, close: CaseClose) -> dict:
    removed_at = close.removed_at or utc_now()
    with get_conn(DB_PATH) as conn:
        case = fetch_one(conn, "SELECT * FROM cases WHERE case_id = ?", (case_id,))
        if not case:
            raise HTTPException(status_code=404, detail="Case not found")
        if case["status"] != CaseStatus.active.value:
            raise HTTPException(status_code=409, detail="Case is not active")

        conn.execute(
            """
            UPDATE cases
            SET status = ?, removed_at = ?
            WHERE case_id = ?
            """,
            (
                CaseStatus.completed.value,
                to_iso(removed_at),
                case_id,
            ),
        )

        location_type = (
            close.return_location_type.value
            if close.return_location_type
            else LocationType.warehouse.value
        )
        location_name = close.return_location_name or "warehouse"

        conn.execute(
            """
            UPDATE devices
            SET status = ?, location_type = ?, location_name = ?, assigned_patient = ?, last_event_at = ?
            WHERE device_id = ?
            """,
            (
                DeviceStatus.available.value,
                location_type,
                location_name,
                None,
                to_iso(removed_at),
                case["device_id"],
            ),
        )

        event_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO device_events (
                event_id,
                device_id,
                event_type,
                timestamp,
                location_type,
                location_name,
                doctor_id,
                case_id,
                notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                case["device_id"],
                DeviceEventType.remove.value,
                to_iso(removed_at),
                location_type,
                location_name,
                case["doctor_id"],
                case_id,
                close.notes or "Case completed",
            ),
        )
        stored = fetch_one(conn, "SELECT * FROM cases WHERE case_id = ?", (case_id,))
    return stored


@app.get("/api/v1/analytics/device-summary", response_model=DeviceSummary)
def device_summary() -> dict:
    with get_conn(DB_PATH) as conn:
        rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) as count FROM devices GROUP BY status",
        )
    counts = {row["status"]: row["count"] for row in rows}
    total = sum(counts.values())
    installed = counts.get(DeviceStatus.installed.value, 0)
    available = counts.get(DeviceStatus.available.value, 0)
    maintenance = counts.get(DeviceStatus.maintenance.value, 0)
    in_transit = counts.get(DeviceStatus.in_transit.value, 0)
    retired = counts.get(DeviceStatus.retired.value, 0)
    utilization = installed / total if total else 0.0
    return {
        "fleet_target": FLEET_TARGET,
        "total_devices": total,
        "installed_devices": installed,
        "available_devices": available,
        "maintenance_devices": maintenance,
        "in_transit_devices": in_transit,
        "retired_devices": retired,
        "utilization_rate": round(utilization, 4),
    }


@app.get("/api/v1/analytics/doctor-summary", response_model=list[DoctorSummary])
def doctor_summary(month: str | None = None) -> list[dict]:
    start, end, _ = month_window(month)
    with get_conn(DB_PATH) as conn:
        rows = fetch_all(
            conn,
            """
            SELECT
                d.doctor_id,
                d.name,
                d.region,
                d.city,
                d.is_active,
                COUNT(c.case_id) as cases_count,
                MAX(c.installed_at) as last_case_at
            FROM doctors d
            LEFT JOIN cases c
                ON d.doctor_id = c.doctor_id
                AND c.installed_at >= ?
                AND c.installed_at < ?
            GROUP BY d.doctor_id
            ORDER BY cases_count DESC, d.name ASC
            """,
            (to_iso(start), to_iso(end)),
        )
    summaries = []
    for row in rows:
        cases_count = int(row["cases_count"])
        classification = classify_doctor(cases_count)
        playbook = CARE_PLAYBOOK[classification]
        summaries.append(
            {
                "doctor_id": row["doctor_id"],
                "name": row["name"],
                "region": row["region"],
                "city": row["city"],
                "cases_count": cases_count,
                "classification": classification,
                "recommended_visit_frequency": playbook["visit"],
                "recommended_contact_frequency": playbook["contact"],
                "last_case_at": row["last_case_at"],
                "is_active": bool(row["is_active"]),
            }
        )
    return summaries


@app.get("/api/v1/analytics/area-summary", response_model=list[AreaSummary])
def area_summary(
    dimension: str = Query(default="region", pattern="^(region|city|hospital|area)$"),
    month: str | None = None,
) -> list[dict]:
    start, end, _ = month_window(month)
    if dimension in {"region", "city"}:
        query = f"""
            SELECT
                COALESCE(d.{dimension}, 'Unknown') as value,
                COUNT(c.case_id) as cases_count,
                COUNT(DISTINCT c.doctor_id) as active_doctors
            FROM cases c
            LEFT JOIN doctors d ON c.doctor_id = d.doctor_id
            WHERE c.installed_at >= ? AND c.installed_at < ?
            GROUP BY value
            ORDER BY cases_count DESC, value ASC
        """
    else:
        query = f"""
            SELECT
                COALESCE(c.{dimension}, 'Unknown') as value,
                COUNT(c.case_id) as cases_count,
                COUNT(DISTINCT c.doctor_id) as active_doctors
            FROM cases c
            WHERE c.installed_at >= ? AND c.installed_at < ?
            GROUP BY value
            ORDER BY cases_count DESC, value ASC
        """
    with get_conn(DB_PATH) as conn:
        rows = fetch_all(conn, query, (to_iso(start), to_iso(end)))
    return [
        {
            "dimension": dimension,
            "value": row["value"],
            "cases_count": int(row["cases_count"]),
            "active_doctors": int(row["active_doctors"]),
        }
        for row in rows
    ]


@app.get("/api/v1/forecast/usage", response_model=UsageForecast)
def usage_forecast(
    doctor_id: str | None = None,
    region: str | None = None,
    city: str | None = None,
    hospital: str | None = None,
    area: str | None = None,
    months: int = Query(default=6, ge=1, le=24),
    horizon: int = Query(default=3, ge=1, le=12),
) -> dict:
    end_month = datetime(utc_now().year, utc_now().month, 1, tzinfo=timezone.utc)
    month_starts = build_month_series(end_month, months)
    start = month_starts[0]
    end = add_months(end_month, 1)

    joins = ""
    where = "WHERE c.installed_at >= ? AND c.installed_at < ?"
    params: list = [to_iso(start), to_iso(end)]

    if doctor_id:
        where += " AND c.doctor_id = ?"
        params.append(doctor_id)
    if hospital:
        where += " AND c.hospital = ?"
        params.append(hospital)
    if area:
        where += " AND c.area = ?"
        params.append(area)
    if region or city:
        joins = "LEFT JOIN doctors d ON c.doctor_id = d.doctor_id"
    if region:
        where += " AND d.region = ?"
        params.append(region)
    if city:
        where += " AND d.city = ?"
        params.append(city)

    query = f"""
        SELECT substr(c.installed_at, 1, 7) as month, COUNT(*) as cases
        FROM cases c
        {joins}
        {where}
        GROUP BY month
        ORDER BY month ASC
    """

    with get_conn(DB_PATH) as conn:
        rows = fetch_all(conn, query, tuple(params))

    counts_by_month = {row["month"]: int(row["cases"]) for row in rows}
    history = []
    history_counts: list[int] = []
    for month_start in month_starts:
        key = month_start.strftime("%Y-%m")
        value = counts_by_month.get(key, 0)
        history.append({"month": key, "cases": value})
        history_counts.append(value)

    forecast_values, slope = linear_forecast(history_counts, horizon)
    forecast = []
    for index, value in enumerate(forecast_values):
        forecast_month = add_months(end_month, index + 1).strftime("%Y-%m")
        forecast.append({"month": forecast_month, "expected_cases": round(value, 2)})

    recent_slice = history_counts[-3:] if history_counts else []
    recent_average = sum(recent_slice) / len(recent_slice) if recent_slice else 0.0

    return {
        "filters": {
            "doctor_id": doctor_id,
            "region": region,
            "city": city,
            "hospital": hospital,
            "area": area,
            "months": months,
            "horizon": horizon,
        },
        "history": history,
        "forecast": forecast,
        "method": "linear_trend",
        "recent_average": round(recent_average, 2),
        "trend_per_month": round(slope, 2),
        "generated_at": utc_now(),
    }

