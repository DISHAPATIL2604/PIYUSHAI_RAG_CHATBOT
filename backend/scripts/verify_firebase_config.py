"""Safe verification script for Firebase Admin SDK configuration.

Run with:
    python -m scripts.verify_firebase_config

This script checks that credentials can be loaded without displaying private keys or secrets.
"""
import json
import sys
from pathlib import Path

from app.core.auth import check_firebase_credentials_status
from app.core.config import get_settings


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    settings = get_settings()
    print("=" * 60)
    print(" PiyushAI Chatbot - Firebase Admin SDK Verification Check")
    print("=" * 60)

    print(f"[*] Firebase Auth Required: {settings.firebase_auth_required}")
    print(f"[*] Firebase Project ID:    {settings.firebase_project_id or '(Not specified in .env)'}")
    print(f"[*] Service Account Path:   {settings.firebase_service_account_path or '(Not specified in .env)'}")

    cert_file = settings.firebase_service_account_file
    if cert_file:
        print(f"[*] Resolved File Path:     {cert_file}")
    print("-" * 60)

    status = check_firebase_credentials_status(settings)

    if not status["installed"]:
        print("[FAIL] firebase-admin package is NOT installed.")
        print("       Install with: pip install firebase-admin")
        return 1

    print("[PASS] firebase-admin package is installed.")

    if not settings.firebase_service_account_path:
        if settings.firebase_auth_required:
            print("[WARN] FIREBASE_SERVICE_ACCOUNT_PATH is not set in backend/.env.")
            print("       If running locally, Firebase ID token verification requires credentials.")
            print("       To fix:")
            print("         1. Go to Firebase Console -> Project Settings -> Service accounts.")
            print("         2. Click 'Generate new private key' and save as 'firebase-credentials.json'.")
            print("         3. Place the file in the 'backend/' directory.")
            print("         4. Add FIREBASE_SERVICE_ACCOUNT_PATH=firebase-credentials.json to backend/.env.")
            return 1
        else:
            print("[INFO] Auth not required and no service account configured (running in mock/dev mode).")
            return 0

    if not status["service_account_file_exists"]:
        print(f"[FAIL] Credentials file does NOT exist at: {cert_file}")
        print("       Action required:")
        print("         1. Go to Firebase Console (https://console.firebase.google.com).")
        print("         2. Select your project -> Project Settings -> Service accounts tab.")
        print("         3. Click 'Generate new private key' -> download the JSON file.")
        print(f"         4. Place it at: {cert_file}")
        print("         5. Never commit this JSON file to version control!")
        return 1

    print("[PASS] Service account credentials file found.")

    if not status["can_initialize"]:
        print(f"[FAIL] Could not initialize credentials: {status['status_message']}")
        return 1

    print(f"[PASS] Service account certificate is valid.")
    if status.get("service_account_email"):
        print(f"[*] Service Account Client Email: {status['service_account_email']}")
    if status.get("project_id"):
        print(f"[*] Verified Project ID:          {status['project_id']}")

    print("-" * 60)
    print("[SUCCESS] Firebase Admin SDK credentials are configured properly and safe to use.")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
