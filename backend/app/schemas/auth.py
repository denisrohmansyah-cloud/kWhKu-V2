from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    pin: str = Field(..., min_length=4, max_length=128)


class LoginResponse(BaseModel):
    ok: bool = True
    accessToken: str
    tokenType: str = "bearer"
    expiresInSeconds: int
    role: str
    username: str
    name: str
    customerId: str = ""


class UserMeResponse(BaseModel):
    ok: bool = True
    username: str
    name: str
    role: str
    customerId: str = ""
    permissions: list[str] = []


class ChangePinRequest(BaseModel):
    currentPin: str = Field(..., min_length=4, max_length=128)
    newPin: str = Field(..., min_length=4, max_length=128)
