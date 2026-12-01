"""Registration, login, and temporary role-verification endpoints."""

from functools import wraps
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import hashlib
import logging
import secrets
import smtplib
import ssl
import re
from urllib.parse import quote

from flask import Blueprint, current_app, g, jsonify, request, send_file
from flask_jwt_extended import create_access_token, get_jwt, get_jwt_identity, verify_jwt_in_request
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..extensions import db, jwt
from ..models import EMAIL_PATTERN, PHONE_PATTERN, FarmerPaymentMerchant, PasswordResetAttempt, User
from ..services.auth import find_user_by_email, find_user_by_id, find_user_by_phone
from ..services.profile_photos import (
    PROFILE_PHOTO_PATTERN, ProfilePhotoError, remove_profile_photo, save_profile_photo,
)

auth_blueprint = Blueprint("auth", __name__)
PASSWORD_MIN_LENGTH = 8
RESET_PASSWORD_MIN_LENGTH = 12
PROFILE_EDITABLE_FIELDS = {"full_name", "email", "phone"}
RESET_GENERIC_MESSAGE = "If an account matches that email, password reset instructions will be sent."
logger = logging.getLogger(__name__)


def _success(message: str, data: dict, status_code: int = 200):
    return jsonify(status="success", message=message, data=data), status_code


def _error(message: str, status_code: int):
    return jsonify(status="error", message=message), status_code


def _json_object():
    if not request.is_json:
        return None
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _jwt_error(message: str):
    return _error(message, 401)


@jwt.unauthorized_loader
def _missing_token(_reason):
    return _jwt_error("Authentication is required.")


@jwt.invalid_token_loader
def _invalid_token(_reason):
    return _jwt_error("Authentication token is invalid.")


@jwt.expired_token_loader
def _expired_token(_header, _payload):
    return _jwt_error("Authentication token has expired.")


def roles_required(*allowed_roles: str):
    """Verify a JWT, load an active user, then optionally enforce a role."""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            verify_jwt_in_request()
            identity = get_jwt_identity()
            try:
                user_id = int(identity)
            except (TypeError, ValueError):
                return _jwt_error("Authentication token is invalid.")

            try:
                user = find_user_by_id(user_id)
            except SQLAlchemyError:
                logger.warning("Authentication user lookup failed.")
                return _error("Authentication could not be verified. Please try again.", 503)
            if user is None or not user.is_active:
                return _jwt_error("Authentication is no longer valid.")
            if get_jwt().get("auth_version", 0) != (getattr(user, "auth_version", 0) or 0):
                return _jwt_error("Your session is no longer valid. Please sign in again.")
            if allowed_roles and user.role not in allowed_roles:
                return _error("You do not have permission to access this resource.", 403)

            g.current_user = user
            return view(*args, **kwargs)

        return wrapped

    return decorator


@auth_blueprint.post("/register")
def register():
    body = _json_object()
    if body is None:
        return _error("A JSON object is required.", 400)

    required = ("full_name", "email", "phone", "password", "role")
    if any(key not in body for key in required):
        return _error("full_name, email, phone, password, and role are required.", 400)

    full_name = body["full_name"].strip() if isinstance(body["full_name"], str) else ""
    email = body["email"].strip().lower() if isinstance(body["email"], str) else ""
    phone = body["phone"].strip() if isinstance(body["phone"], str) else ""
    password = body["password"]
    role = body["role"].strip().upper() if isinstance(body["role"], str) else ""

    if not full_name or len(full_name) > 120:
        return _error("full_name must contain between 1 and 120 characters.", 400)
    if not EMAIL_PATTERN.fullmatch(email):
        return _error("A valid email address is required.", 400)
    if not PHONE_PATTERN.fullmatch(phone):
        return _error("phone must contain exactly 10 digits.", 400)
    if not isinstance(password, str) or len(password) < PASSWORD_MIN_LENGTH:
        return _error("password must contain at least 8 characters.", 400)
    if role not in {"FARMER", "BUYER"}:
        if role == "ADMIN":
            return _error("ADMIN accounts must be created through the controlled setup command.", 403)
        return _error("role must be FARMER or BUYER.", 400)

    user = User(
        full_name=full_name,
        email=email,
        phone=phone,
        password_hash=User.hash_password(password),
        role=role,
    )
    try:
        if find_user_by_email(email):
            return _error("An account with this email already exists.", 409)
        if find_user_by_phone(phone):
            return _error("An account with this phone number already exists.", 409)
        db.session.add(user)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _error("An account with this email or phone number already exists.", 409)
    except SQLAlchemyError:
        db.session.rollback()
        return _error("The account could not be created. Please try again.", 500)

    return _success("Account registered successfully.", {"user": user.to_safe_dict()}, 201)


@auth_blueprint.post("/login")
def login():
    body = _json_object()
    if body is None:
        return _error("A JSON object is required.", 400)
    email = body.get("email")
    password = body.get("password")
    if not isinstance(email, str) or not email.strip() or not isinstance(password, str) or not password:
        return _error("email and password are required.", 400)

    try:
        user = find_user_by_email(email.strip().lower())
    except SQLAlchemyError:
        logger.warning("Login user lookup failed.")
        return _error("Login is temporarily unavailable. Please try again.", 503)
    if user is None or not user.verify_password(password):
        return _error("Invalid email or password.", 401)
    if not user.is_active:
        return _error("This account is inactive.", 403)

    token = create_access_token(
        identity=str(user.id),
        additional_claims={"role": user.role, "auth_version": getattr(user, "auth_version", 0) or 0},
    )
    return _success("Login successful.", {"access_token": token, "user": user.to_safe_dict()})


@auth_blueprint.get("/me")
@roles_required()
def me():
    return _success("Authenticated user.", {"user": g.current_user.to_safe_dict()})


def _profile_completion(user):
    fields = [
        ("name", "Add your full name", bool(user.full_name and user.full_name.strip())),
        ("email", "Add a valid email address", bool(user.email and EMAIL_PATTERN.fullmatch(user.email))),
        ("phone", "Add a 10-digit phone number", bool(user.phone and PHONE_PATTERN.fullmatch(user.phone))),
        ("photo", "Upload a profile photo", bool(user.profile_photo_filename)),
    ]
    merchant = None
    if user.role == "FARMER":
        merchant = db.session.scalar(select(FarmerPaymentMerchant).where(
            FarmerPaymentMerchant.farmer_id == user.id
        ))
        approved = bool(merchant and merchant.status == "ACTIVE"
                        and merchant.ownership_verified_at and merchant.credentials_configured)
        fields.append(("payment_setup", "Complete administrator-approved farmer payment setup", approved))
    complete_count = sum(1 for _key, _label, complete in fields if complete)
    status_labels = {
        None: "Not submitted", "PENDING_REVIEW": "Pending verification",
        "PENDING_VERIFICATION": "Pending verification", "ACTIVE": "Approved",
        "REJECTED": "Rejected", "SUSPENDED": "Suspended",
    }
    return {
        "percentage": round(complete_count * 100 / len(fields)),
        "completed_items": complete_count,
        "total_items": len(fields),
        "missing_items": [label for _key, label, complete in fields if not complete],
        "items": [{"key": key, "label": label, "complete": complete} for key, label, complete in fields],
        "merchant_mapping_status": status_labels[merchant.status if merchant else None] if user.role == "FARMER" else None,
    }


@auth_blueprint.get("/profile")
@roles_required("FARMER", "BUYER")
def get_profile():
    return _success("Your profile.", {"user": g.current_user.to_safe_dict(),
                                      "completion": _profile_completion(g.current_user)})


@auth_blueprint.patch("/profile")
@roles_required("FARMER", "BUYER")
def update_profile():
    body = _json_object()
    if body is None or not body or set(body) - PROFILE_EDITABLE_FIELDS:
        return _error("Provide one or more editable profile fields: full_name, email, phone.", 400)
    user = g.current_user
    name = body.get("full_name", user.full_name)
    email = body.get("email", user.email)
    phone = body.get("phone", user.phone)
    name = name.strip() if isinstance(name, str) else ""
    email = email.strip().lower() if isinstance(email, str) else ""
    phone = phone.strip() if isinstance(phone, str) else ""
    if not name or len(name) > 120:
        return _error("full_name must contain between 1 and 120 characters.", 400)
    if not EMAIL_PATTERN.fullmatch(email):
        return _error("A valid email address is required.", 400)
    if not PHONE_PATTERN.fullmatch(phone):
        return _error("phone must contain exactly 10 digits.", 400)
    email_owner = db.session.scalar(select(User.id).where(User.email == email, User.id != user.id))
    if email_owner is not None:
        return _error("That email address is already in use.", 409)
    phone_owner = db.session.scalar(select(User.id).where(User.phone == phone, User.id != user.id))
    if phone_owner is not None:
        return _error("That phone number is already in use.", 409)
    email_changed = email != user.email
    user.full_name, user.email, user.phone = name, email, phone
    if email_changed:
        db.session.execute(
            PasswordResetAttempt.__table__.update()
            .where(PasswordResetAttempt.user_id == user.id, PasswordResetAttempt.used_at.is_(None))
            .values(used_at=datetime.now(timezone.utc))
        )
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _error("That email address or phone number is already in use.", 409)
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("Profile update failed.")
        return _error("Profile could not be updated. Please try again.", 503)
    return _success("Profile updated.", {"user": user.to_safe_dict(),
                                         "completion": _profile_completion(user)})


@auth_blueprint.post("/profile/photo")
@roles_required("FARMER", "BUYER")
def upload_profile_photo():
    old_filename = g.current_user.profile_photo_filename
    try:
        filename = save_profile_photo(request.files.get("photo"), current_app.config["PROFILE_PHOTO_FOLDER"])
    except ProfilePhotoError as exc:
        return _error(str(exc), 400)
    g.current_user.profile_photo_filename = filename
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        remove_profile_photo(filename, current_app.config["PROFILE_PHOTO_FOLDER"])
        logger.warning("Profile photo update failed.")
        return _error("Profile photo could not be updated.", 503)
    if old_filename != filename:
        remove_profile_photo(old_filename, current_app.config["PROFILE_PHOTO_FOLDER"])
    return _success("Profile photo updated.", {"user": g.current_user.to_safe_dict(),
                                                "completion": _profile_completion(g.current_user)})


@auth_blueprint.get("/profile/photo")
@roles_required("FARMER", "BUYER")
def get_profile_photo():
    filename = g.current_user.profile_photo_filename
    if not filename or not PROFILE_PHOTO_PATTERN.fullmatch(filename):
        return _error("Profile photo was not found.", 404)
    response = send_file(current_app.config["PROFILE_PHOTO_FOLDER"] + "/" + filename,
                         mimetype="image/jpeg", conditional=False, max_age=0)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@auth_blueprint.delete("/profile/photo")
@roles_required("FARMER", "BUYER")
def delete_profile_photo():
    filename = g.current_user.profile_photo_filename
    if not filename:
        return _error("No profile photo is set.", 404)
    g.current_user.profile_photo_filename = None
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("Profile photo removal failed.")
        return _error("Profile photo could not be removed.", 503)
    remove_profile_photo(filename, current_app.config["PROFILE_PHOTO_FOLDER"])
    return _success("Profile photo removed.", {"user": g.current_user.to_safe_dict(),
                                                "completion": _profile_completion(g.current_user)})


def _strong_password(value):
    return (isinstance(value, str) and len(value) >= RESET_PASSWORD_MIN_LENGTH
            and any(char.islower() for char in value) and any(char.isupper() for char in value)
            and any(char.isdigit() for char in value))


@auth_blueprint.post("/password/change")
@roles_required("FARMER", "BUYER")
def change_password():
    body = _json_object()
    if body is None or set(body) != {"current_password", "new_password"}:
        return _error("current_password and new_password are required.", 400)
    if not g.current_user.verify_password(body["current_password"] if isinstance(body["current_password"], str) else ""):
        return _error("Current password is incorrect.", 400)
    if not _strong_password(body["new_password"]):
        return _error("New password must be at least 12 characters and include uppercase, lowercase, and a number.", 400)
    if g.current_user.verify_password(body["new_password"]):
        return _error("Choose a new password different from your current password.", 400)
    g.current_user.password_hash = User.hash_password(body["new_password"])
    g.current_user.auth_version += 1
    db.session.execute(
        PasswordResetAttempt.__table__.update()
        .where(PasswordResetAttempt.user_id == g.current_user.id, PasswordResetAttempt.used_at.is_(None))
        .values(used_at=datetime.now(timezone.utc))
    )
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("Password change failed.")
        return _error("Password could not be changed. Please try again.", 503)
    return _success("Password changed. Sign in again with your new password.", {})


def _send_reset_email(email, token):
    host = current_app.config.get("MAIL_SERVER")
    sender = current_app.config.get("MAIL_DEFAULT_SENDER")
    if not host or not sender:
        raise RuntimeError("Password reset email is not configured.")
    if not current_app.config["MAIL_USE_TLS"]:
        raise RuntimeError("Password reset email requires SMTP TLS.")
    url = current_app.config["PUBLIC_APP_URL"]
    if not (url.startswith("https://") or url.startswith("http://localhost") or url.startswith("http://127.0.0.1")):
        raise RuntimeError("Password reset URL must use HTTPS outside local development.")
    message = EmailMessage()
    message["Subject"] = "AgriConnect password reset"
    message["From"] = sender
    message["To"] = email
    message.set_content(
        "A password reset was requested for your AgriConnect account.\n\n"
        f"Open this link within 30 minutes to choose a new password:\n{url}/#reset={quote(token)}\n\n"
        "If you did not request this, you can ignore this email."
    )
    port = current_app.config["MAIL_PORT"]
    with smtplib.SMTP(host, port, timeout=10) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        username, password = current_app.config.get("MAIL_USERNAME"), current_app.config.get("MAIL_PASSWORD")
        if bool(username) != bool(password):
            raise RuntimeError("Both SMTP username and password must be configured together.")
        if username and password:
            smtp.login(username, password)
        smtp.send_message(message)


@auth_blueprint.post("/password/forgot")
def forgot_password():
    body = _json_object()
    email = body.get("email") if body else None
    if not isinstance(email, str) or not EMAIL_PATTERN.fullmatch(email.strip().lower()):
        return _error("A valid email address is required.", 400)
    if not current_app.config.get("MAIL_SERVER") or not current_app.config.get("MAIL_DEFAULT_SENDER"):
        return _error("Password reset email is not configured. Contact the application administrator.", 503)

    now = datetime.now(timezone.utc)
    ip_fingerprint = hashlib.sha256((request.remote_addr or "unknown").encode("utf-8")).hexdigest()
    db.session.execute(delete(PasswordResetAttempt).where(
        PasswordResetAttempt.requested_at < now - timedelta(hours=24)
    ))
    recent = db.session.scalar(select(func.count()).select_from(PasswordResetAttempt).where(
        PasswordResetAttempt.ip_fingerprint == ip_fingerprint,
        PasswordResetAttempt.requested_at >= now - timedelta(minutes=15),
    )) or 0
    if recent >= 5:
        db.session.commit()
        return _success(RESET_GENERIC_MESSAGE, {}, 202)

    user = db.session.scalar(select(User).where(
        User.email == email.strip().lower(), User.is_active.is_(True)
    ).with_for_update())
    token = secrets.token_urlsafe(32) if user else None
    attempt = PasswordResetAttempt(
        user_id=user.id if user else None,
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest() if token else None,
        ip_fingerprint=ip_fingerprint,
        requested_at=now,
        expires_at=now + timedelta(minutes=30) if token else None,
    )
    if user:
        db.session.execute(
            PasswordResetAttempt.__table__.update()
            .where(PasswordResetAttempt.user_id == user.id, PasswordResetAttempt.used_at.is_(None))
            .values(used_at=now)
        )
    db.session.add(attempt)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("Password reset request could not be saved.")
        return _error("Password reset is temporarily unavailable. Please try later.", 503)
    if token:
        try:
            _send_reset_email(user.email, token)
        except Exception:
            db.session.query(PasswordResetAttempt).filter_by(id=attempt.id).update({"used_at": datetime.now(timezone.utc)})
            db.session.commit()
            logger.warning("Password reset email delivery failed.")
            return _success(RESET_GENERIC_MESSAGE, {}, 202)
    return _success(RESET_GENERIC_MESSAGE, {}, 202)


@auth_blueprint.post("/password/reset")
def reset_password():
    body = _json_object()
    token = body.get("token") if body else None
    password = body.get("new_password") if body else None
    if not isinstance(token, str) or not token or not _strong_password(password):
        return _error("A valid reset token and a new password of at least 12 characters with uppercase, lowercase, and a number are required.", 400)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    attempt = db.session.scalar(select(PasswordResetAttempt).where(
        PasswordResetAttempt.token_hash == token_hash,
        PasswordResetAttempt.used_at.is_(None),
        PasswordResetAttempt.expires_at > now,
    ))
    if attempt is None or attempt.user_id is None:
        return _error("Reset link is invalid or expired. Request a new one.", 400)
    user = db.session.scalar(select(User).where(User.id == attempt.user_id, User.is_active.is_(True)).with_for_update())
    if user is None:
        return _error("Reset link is invalid or expired. Request a new one.", 400)
    attempt = db.session.scalar(select(PasswordResetAttempt).where(
        PasswordResetAttempt.id == attempt.id,
        PasswordResetAttempt.used_at.is_(None),
        PasswordResetAttempt.expires_at > now,
    ).with_for_update())
    if attempt is None:
        return _error("Reset link is invalid or expired. Request a new one.", 400)
    attempt.used_at = now
    user.password_hash = User.hash_password(password)
    user.auth_version += 1
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("Password reset operation failed.")
        return _error("Password could not be reset. Request a new link and try again.", 503)
    return _success("Password reset complete. Sign in with your new password.", {})


@auth_blueprint.get("/admin-test")
@roles_required("ADMIN")
def admin_test():
    return _success("Administrator access granted.", {"role": g.current_user.role})


@auth_blueprint.get("/farmer-test")
@roles_required("FARMER")
def farmer_test():
    return _success("Farmer access granted.", {"role": g.current_user.role})


@auth_blueprint.get("/buyer-test")
@roles_required("BUYER")
def buyer_test():
    return _success("Buyer access granted.", {"role": g.current_user.role})
