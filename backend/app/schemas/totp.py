from typing import Optional
from pydantic import BaseModel, Field


class TOTPSetupResponse(BaseModel):
    """Response for TOTP setup - contains secret and QR code provisioning URL."""
    secret: str = Field(..., description="TOTP secret key (base32)")
    provisioning_url: str = Field(..., description="OTPAuth URL for QR code scanning")
    backup_codes: list[str] = Field(..., description="8 backup codes for account recovery")


class TOTPEnableRequest(BaseModel):
    """Request to enable 2FA after verifying a TOTP code."""
    code: str = Field(..., min_length=6, max_length=6, examples=["123456"])


class TOTPEnableResponse(BaseModel):
    """Response after enabling 2FA."""
    message: str
    backup_codes: list[str]


class TOTPDisableRequest(BaseModel):
    """Request to disable 2FA."""
    code: str = Field(..., min_length=6, max_length=6, examples=["123456"])


class TOTPChallengeRequest(BaseModel):
    """Request to verify TOTP code during login challenge."""
    code: str = Field(..., min_length=6, max_length=6, examples=["123456"])


class TOTPChallengeResponse(BaseModel):
    """Response after successful TOTP challenge - contains access token."""
    access_token: str
    token_type: str = "bearer"
    message: str


class TOTPStatusResponse(BaseModel):
    """Response for 2FA status check."""
    is_2fa_enabled: bool
    has_backup_codes: bool


class BackupCodesResponse(BaseModel):
    """Response for backup codes."""
    backup_codes: list[str]
