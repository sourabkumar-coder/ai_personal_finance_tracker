from datetime import datetime, timedelta, timezone
from typing import Any
import secrets
import pyotp
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.config import settings
from app.database.database import get_db
from app.database.models import Student
from app.schemas.totp import (
    TOTPSetupResponse,
    TOTPEnableRequest,
    TOTPEnableResponse,
    TOTPDisableRequest,
    TOTPChallengeRequest,
    TOTPChallengeResponse,
    TOTPStatusResponse,
    BackupCodesResponse,
)
from app.utils.auth import create_access_token, get_current_student

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

router = APIRouter(prefix="/api/auth/2fa", tags=["2FA / TOTP"])


def _generate_backup_codes(count: int = 8) -> list[str]:
    """Generate random backup codes for account recovery."""
    return [secrets.token_hex(4).upper() for _ in range(count)]


def _get_totp_provisioning_url(secret: str, email: str, issuer: str = "SmartFinance") -> str:
    """Generate TOTP provisioning URL for QR code scanning."""
    return pyotp.totp.TOTP(secret).provisioning_uri(name=email, issuer_name=issuer)


@router.get("/status", response_model=TOTPStatusResponse)
def get_2fa_status(
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Check if 2FA is enabled for the current student."""
    return TOTPStatusResponse(
        is_2fa_enabled=bool(current_student.is_2fa_enabled),
        has_backup_codes=bool(current_student.totp_secret),
    )


@router.post("/setup", response_model=TOTPSetupResponse)
def setup_2fa(
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Generate TOTP secret and QR code for 2FA setup.

    Returns a secret key, provisioning URL (QR code), and 8 backup codes.
    The secret is stored but 2FA is NOT enabled until /enable is called
    with a valid verification code.
    """
    if current_student.is_2fa_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA is already enabled.",
        )

    secret = pyotp.random_base32()
    provisioning_url = _get_totp_provisioning_url(secret, current_student.email)
    backup_codes = _generate_backup_codes(8)

    # Store secret but keep is_2fa_enabled=False until verification
    current_student.totp_secret = secret
    db.add(current_student)
    db.commit()

    return TOTPSetupResponse(
        secret=secret,
        provisioning_url=provisioning_url,
        backup_codes=backup_codes,
    )


@router.post("/enable", response_model=TOTPEnableResponse)
def enable_2fa(
    request: TOTPEnableRequest,
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Verify TOTP code and permanently enable 2FA.

    Requires a valid TOTP code from the authenticator app.
    Once enabled, future logins will require a TOTP challenge.
    """
    if not current_student.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA setup not initialized. Call /setup first.",
        )
    if current_student.is_2fa_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA is already enabled.",
        )

    totp = pyotp.TOTP(current_student.totp_secret)
    if not totp.verify(request.code, valid_window=1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid TOTP code. Please check your authenticator app.",
        )

    # Generate new backup codes (invalidate old ones)
    backup_codes = _generate_backup_codes(8)

    # Store backup codes encoded in totp_secret field alongside the secret
    # Format: "SECRET|CODE1|CODE2|...|CODE8"
    stored_value = f"{current_student.totp_secret}|" + "|".join(backup_codes)
    current_student.totp_secret = stored_value
    current_student.is_2fa_enabled = True
    db.add(current_student)
    db.commit()

    return TOTPEnableResponse(
        message="2FA enabled successfully. Save your backup codes!",
        backup_codes=backup_codes,
    )


@router.post("/disable")
def disable_2fa(
    request: TOTPDisableRequest,
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Disable 2FA after verifying a TOTP code."""
    if not current_student.is_2fa_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA is not enabled.",
        )

    # Extract secret from stored value (format: "SECRET|CODE1|...")
    stored_value = current_student.totp_secret or ""
    parts = stored_value.split("|")
    secret = parts[0] if parts else ""

    totp = pyotp.TOTP(secret)
    if not totp.verify(request.code, valid_window=1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid TOTP code.",
        )

    current_student.totp_secret = None
    current_student.is_2fa_enabled = False
    db.add(current_student)
    db.commit()

    return {"message": "2FA disabled successfully."}


@router.post("/challenge", response_model=TOTPChallengeResponse)
def challenge_2fa(
    request: TOTPChallengeRequest,
    authorization: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Verify TOTP code during 2FA challenge (used after password login).

    This endpoint is called when a student with 2FA enabled logs in
    with email/password but needs to complete 2FA verification.
    Returns a full access token upon successful verification.
    """
    # Verify the token is a 2FA challenge token (not a regular access token)
    try:
        payload = jwt.decode(
            authorization, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
        if not payload.get("2fa_challenge"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid token type. A 2FA challenge token is required.",
            )
    except (JWTError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired challenge token. Please log in again.",
        )
    if not current_student.is_2fa_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA is not enabled for this account.",
        )

    # Extract secret from stored value
    stored_value = current_student.totp_secret or ""
    parts = stored_value.split("|")
    secret = parts[0] if parts else ""

    totp = pyotp.TOTP(secret)
    if not totp.verify(request.code, valid_window=1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid TOTP code.",
        )

    # Also accept backup codes
    backup_codes = parts[1:] if len(parts) > 1 else []
    if request.code in backup_codes:
        # Remove used backup code
        remaining_codes = [c for c in backup_codes if c != request.code]
        new_stored = f"{secret}|" + "|".join(remaining_codes) if remaining_codes else secret
        current_student.totp_secret = new_stored
        db.add(current_student)
        db.commit()

    access_token = create_access_token(
        data={"sub": str(current_student.id)},
        expires_delta=timedelta(minutes=settings.jwt_access_token_expire_minutes),
    )
    return TOTPChallengeResponse(
        access_token=access_token,
        token_type="bearer",
        message="2FA verification successful.",
    )


@router.post("/backup-codes", response_model=BackupCodesResponse)
def regenerate_backup_codes(
    db: Session = Depends(get_db),
    current_student: Student = Depends(get_current_student),
) -> Any:
    """Regenerate backup codes for 2FA recovery."""
    if not current_student.is_2fa_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA is not enabled.",
        )

    stored_value = current_student.totp_secret or ""
    parts = stored_value.split("|")
    secret = parts[0] if parts else ""

    new_codes = _generate_backup_codes(8)
    new_stored = f"{secret}|" + "|".join(new_codes)
    current_student.totp_secret = new_stored
    db.add(current_student)
    db.commit()

    return BackupCodesResponse(backup_codes=new_codes)
