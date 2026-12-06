from pydantic import BaseModel, Field


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)
