from pydantic import BaseModel, ConfigDict


class FeatureFlags(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    devLogins: bool
    trackingPixel: bool
    domains: bool
    googleSafeBrowsing: bool


class Version(BaseModel):
    version: str


class EmptyResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
