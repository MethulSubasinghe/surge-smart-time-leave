from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, field_validator


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    event: str
    ref_type: str
    ref_id: str
    message: str
    link: str
    read_at: datetime | None
    created_at: datetime

    @field_validator("read_at", "created_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        # SQLite returns naive UTC; without a zone the browser would show it as local time.
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value
