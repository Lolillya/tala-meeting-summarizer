from importlib.metadata import version
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


class Health(BaseModel):
    status: Literal["ok"]
    version: str
    api_version: Literal["1.0"]


@router.get("/health")
def health() -> Health:
    return Health(status="ok", version=version("tala"), api_version="1.0")
