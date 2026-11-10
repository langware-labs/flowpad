from pydantic import BaseModel


class SignupInfo(BaseModel):
    name: str | None = None
    picture: str | None = None
    email: str
    password: str | None
