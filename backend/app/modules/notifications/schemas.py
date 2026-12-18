from datetime import datetime

from pydantic import BaseModel, ConfigDict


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
