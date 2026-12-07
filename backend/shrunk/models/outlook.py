"""GitHub webhook fields used by the Outlook release updater."""

from pydantic import BaseModel, ConfigDict


class OutlookEvent(BaseModel):
    model_config = ConfigDict(strict=True)
    ref_type: str | None = None
