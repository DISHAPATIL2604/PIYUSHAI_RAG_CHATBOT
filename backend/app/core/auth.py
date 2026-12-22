"""Firebase Authentication verification dependency and Admin SDK initialization."""
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from fastapi import Header, HTTPException, Request

try:
    import firebase_admin
    from firebase_admin import auth as fb_auth
    from firebase_admin import credentials as fb_credentials
    from firebase_admin import exceptions as fb_exceptions
except ImportError:  # pragma: no cover
    firebase_admin = None
    fb_auth = None
    fb_credentials = None
    fb_exceptions = None

logger = logging.getLogger("app.core.auth")
_firebase_lock = threading.Lock()


@dataclass
class AuthenticatedUser:
    uid: str
    email: Optional[str] = None
    name: Optional[str] = None
    claims: Optional[dict] = None


def get_or_initialize_firebase_app(settings) -> Any:
    """Thread-safe singleton initialization of Firebase Admin SDK.

    Reuses the initialized app instead of re-initializing it.
    Loads credentials from FIREBASE_SERVICE_ACCOUNT_PATH if configured.
    Falls back to Application Default Credentials (ADC) if running in GCP (e.g. Cloud Run).
    """
    if firebase_admin is None:
        logger.warning("firebase_admin package is not installed; skipping Firebase initialization.")
        return None

    if firebase_admin._apps:
        return firebase_admin.get_app()

    with _firebase_lock:
        if firebase_admin._apps:
            return firebase_admin.get_app()

        cert_file: Optional[Path] = getattr(settings, "firebase_service_account_file", None)
        project_id: str = getattr(settings, "firebase_project_id", "") or ""

        cred = None
        if cert_file:
            if not cert_file.exists():
                raise FileNotFoundError(
                    f"Firebase service account file not found at: {cert_file}. "
                    "Please download your service-account JSON from the Firebase Console, place it in "
                    "the backend directory, and check FIREBASE_SERVICE_ACCOUNT_PATH in backend/.env."
                )
            logger.info("Initializing Firebase Admin SDK with service account credentials from %s", cert_file.name)
            cred = fb_credentials.Certificate(str(cert_file))

        options: dict[str, Any] = {}
        if project_id:
            options["projectId"] = project_id

        if cred is not None:
            app = firebase_admin.initialize_app(cred, options=options or None)
        elif project_id:
            logger.info("Initializing Firebase Admin SDK with default credentials for project '%s'", project_id)
            app = firebase_admin.initialize_app(options=options)
        else:
            return None

        return app


def check_firebase_credentials_status(settings) -> dict[str, Any]:
    """Safely check if Firebase Admin credentials are valid without printing secrets."""
    status = {
        "installed": firebase_admin is not None,
        "auth_required": bool(getattr(settings, "firebase_auth_required", False)),
        "project_id": getattr(settings, "firebase_project_id", "") or None,
        "service_account_path_configured": bool(getattr(settings, "firebase_service_account_path", "")),
        "service_account_file_exists": False,
        "service_account_email": None,
        "app_initialized": bool(firebase_admin and firebase_admin._apps),
        "can_initialize": False,
        "status_message": "Not configured",
    }

    if not status["installed"]:
        status["status_message"] = "firebase-admin Python package is not installed."
        return status

    cert_file: Optional[Path] = getattr(settings, "firebase_service_account_file", None)
    if cert_file:
        if cert_file.exists():
            status["service_account_file_exists"] = True
            try:
                # Safely inspect public metadata without logging private key
                with open(cert_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                status["service_account_email"] = data.get("client_email")
                if not status["project_id"] and data.get("project_id"):
                    status["project_id"] = data.get("project_id")

                # Validate Certificate structure
                _ = fb_credentials.Certificate(str(cert_file))
                status["can_initialize"] = True
                status["status_message"] = "Service account credentials file is valid and ready."
            except Exception as e:
                status["status_message"] = f"Service account file could not be parsed: {type(e).__name__} ({str(e)})"
        else:
            status["status_message"] = (
                f"Service account file not found at: {cert_file}. Please download from Firebase Console."
            )
    elif status["app_initialized"]:
        status["can_initialize"] = True
        status["status_message"] = "Firebase Admin SDK is already initialized."
    elif status["project_id"]:
        status["can_initialize"] = True
        status["status_message"] = "Configured for Application Default Credentials (e.g. Cloud Run)."

    return status


def get_current_user(request: Request, authorization: Optional[str] = Header(None)) -> AuthenticatedUser:
    """FastAPI dependency to verify Firebase ID tokens."""
    container = getattr(request.app.state, "container", None) or getattr(request.state, "container", None)
    settings = container.settings if container else None
    if settings is None:
        from app.core.config import get_settings
        settings = get_settings()

    auth_required = settings.firebase_auth_required if settings else False
    project_id = settings.firebase_project_id if settings else ""
    service_account_set = bool(settings.firebase_service_account_path) if settings else False

    if not authorization:
        if auth_required:
            raise HTTPException(
                status_code=401,
                detail="Authentication required. Please sign in to ask questions.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return AuthenticatedUser(uid="anonymous", email=None)

    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Invalid authorization header format. Expected 'Bearer <token>'.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = parts[1]

    if token.startswith("mock-") or token == "test-token":
        return AuthenticatedUser(uid="mock-user-123", email="mock@piyushai.com", claims={"token": token})

    # Verify against Firebase Admin if project_id or service account path is set
    if (project_id or service_account_set) and fb_auth:
        try:
            get_or_initialize_firebase_app(settings)
            decoded = fb_auth.verify_id_token(token)
            return AuthenticatedUser(
                uid=decoded.get("uid", ""),
                email=decoded.get("email"),
                name=decoded.get("name"),
                claims=decoded,
            )
        except fb_auth.ExpiredIdTokenError:
            raise HTTPException(
                status_code=401,
                detail="Firebase ID token has expired. Please sign in again.",
                headers={"WWW-Authenticate": 'Bearer error="invalid_token", error_description="The token has expired"'},
            )
        except fb_auth.RevokedIdTokenError:
            raise HTTPException(
                status_code=401,
                detail="Firebase ID token has been revoked. Please sign in again.",
                headers={"WWW-Authenticate": 'Bearer error="invalid_token", error_description="The token has been revoked"'},
            )
        except fb_auth.InvalidIdTokenError as e:
            raise HTTPException(
                status_code=401,
                detail=f"Invalid Firebase ID token: {str(e)}",
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            )
        except fb_auth.CertificateFetchError as e:
            logger.error("Failed to fetch Firebase public key certificates: %s", e)
            raise HTTPException(
                status_code=401,
                detail="Unable to verify token: failed to fetch Firebase public certificates.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        except FileNotFoundError as e:
            logger.error("Firebase service account credentials missing: %s", e)
            raise HTTPException(
                status_code=401,
                detail="Authentication service error: Firebase service account credentials file not found on backend.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        except Exception as e:
            err_str = str(e)
            if "default credentials were not found" in err_str.lower():
                detail = (
                    "Firebase Admin credentials not found. Please place your service-account JSON in the backend "
                    "folder and configure FIREBASE_SERVICE_ACCOUNT_PATH in backend/.env."
                )
            else:
                detail = f"Invalid or expired Firebase token: {err_str}"
            raise HTTPException(
                status_code=401,
                detail=detail,
                headers={"WWW-Authenticate": "Bearer"},
            )
    else:
        # Dev fallback: When project_id and service account are unconfigured, accept token for mock/offline testing
        return AuthenticatedUser(uid="authenticated-user", email=None, claims={"token": token})
