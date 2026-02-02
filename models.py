from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field


class DeviceStatus(str, Enum):
    available = "available"
    installed = "installed"
    in_transit = "in_transit"
    maintenance = "maintenance"
    retired = "retired"


class LocationType(str, Enum):
    warehouse = "warehouse"
    hospital = "hospital"
    clinic = "clinic"
    doctor = "doctor"
    patient = "patient"
    transit = "transit"
    unknown = "unknown"


class DeviceEventType(str, Enum):
    check_out = "check_out"
    check_in = "check_in"
    install = "install"
    remove = "remove"
    maintenance = "maintenance"
    transfer = "transfer"
    inventory = "inventory"


class CaseStatus(str, Enum):
    active = "active"
    completed = "completed"
    cancelled = "cancelled"


class DeviceBase(BaseModel):
    serial_number: str = Field(..., description="Device serial or asset tag")
    status: DeviceStatus = Field(default=DeviceStatus.available)
    location_type: LocationType | None = Field(default=None)
    location_name: str | None = Field(default=None)
    assigned_doctor_id: str | None = Field(default=None)
    assigned_patient: str | None = Field(default=None)
    notes: str | None = Field(default=None)


class DeviceCreate(DeviceBase):
    pass


class DeviceUpdate(BaseModel):
    serial_number: str | None = None
    status: DeviceStatus | None = None
    location_type: LocationType | None = None
    location_name: str | None = None
    assigned_doctor_id: str | None = None
    assigned_patient: str | None = None
    notes: str | None = None


class Device(DeviceBase):
    device_id: str
    last_event_at: datetime | None
    created_at: datetime


class DoctorBase(BaseModel):
    name: str = Field(..., description="Doctor full name")
    specialty: str | None = Field(default=None)
    region: str | None = Field(default=None)
    city: str | None = Field(default=None)
    is_active: bool = Field(default=True)


class DoctorCreate(DoctorBase):
    pass


class DoctorUpdate(BaseModel):
    name: str | None = None
    specialty: str | None = None
    region: str | None = None
    city: str | None = None
    is_active: bool | None = None


class Doctor(DoctorBase):
    doctor_id: str
    created_at: datetime


class CaseCreate(BaseModel):
    device_id: str
    doctor_id: str
    patient_name: str | None = None
    procedure_name: str | None = None
    area: str | None = None
    hospital: str | None = None
    installed_at: datetime | None = None
    therapy_days: int | None = Field(default=None, ge=0)


class CaseClose(BaseModel):
    removed_at: datetime | None = None
    return_location_type: LocationType | None = None
    return_location_name: str | None = None
    notes: str | None = None


class Case(BaseModel):
    case_id: str
    device_id: str
    doctor_id: str
    patient_name: str | None
    procedure_name: str | None
    area: str | None
    hospital: str | None
    installed_at: datetime
    removed_at: datetime | None
    status: CaseStatus
    therapy_days: int | None
    created_at: datetime


class DeviceEventCreate(BaseModel):
    device_id: str
    event_type: DeviceEventType
    timestamp: datetime | None = None
    location_type: LocationType | None = None
    location_name: str | None = None
    doctor_id: str | None = None
    case_id: str | None = None
    device_status: DeviceStatus | None = None
    notes: str | None = None


class DeviceEvent(BaseModel):
    event_id: str
    device_id: str
    event_type: DeviceEventType
    timestamp: datetime
    location_type: LocationType | None
    location_name: str | None
    doctor_id: str | None
    case_id: str | None
    notes: str | None


class DeviceSummary(BaseModel):
    fleet_target: int
    total_devices: int
    installed_devices: int
    available_devices: int
    maintenance_devices: int
    in_transit_devices: int
    retired_devices: int
    utilization_rate: float


class DoctorSummary(BaseModel):
    doctor_id: str
    name: str
    region: str | None
    city: str | None
    cases_count: int
    classification: str
    recommended_visit_frequency: str
    recommended_contact_frequency: str
    last_case_at: datetime | None
    is_active: bool


class AreaSummary(BaseModel):
    dimension: str
    value: str
    cases_count: int
    active_doctors: int


class ForecastHistoryPoint(BaseModel):
    month: str
    cases: int


class ForecastPoint(BaseModel):
    month: str
    expected_cases: float


class UsageForecast(BaseModel):
    filters: dict
    history: list[ForecastHistoryPoint]
    forecast: list[ForecastPoint]
    method: str
    recent_average: float
    trend_per_month: float
    generated_at: datetime

