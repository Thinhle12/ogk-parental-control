from pydantic import BaseModel, Field, field_validator

from app import clock


class ChildCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    birth_year: int = Field(ge=2000)

    @field_validator("birth_year")
    @classmethod
    def _not_future(cls, v: int) -> int:
        if v > clock.utcnow().year:
            raise ValueError("birth_year cannot be in the future")
        return v


class ChildOut(BaseModel):
    id: int
    name: str
    birth_year: int

    model_config = {"from_attributes": True}
