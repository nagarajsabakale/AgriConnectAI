"""Explicit, one-time CLI command for the initial administrator account."""

import click
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..extensions import db
from ..models import EMAIL_PATTERN, PHONE_PATTERN, User


def register_admin_command(app):
    @app.cli.command("create-admin")
    def create_admin():
        """Create the first administrator; prompts never echo the password."""
        try:
            existing_admins = db.session.scalar(
                select(func.count()).select_from(User).where(User.role == "ADMIN")
            )
        except SQLAlchemyError:
            db.session.rollback()
            raise click.ClickException(
                "Administrator setup failed; check database availability."
            ) from None
        if existing_admins:
            raise click.ClickException(
                "An administrator already exists; initial setup is one-time only."
            )

        full_name = click.prompt("Administrator full name").strip()
        email = click.prompt("Administrator email").strip().lower()
        phone = click.prompt("Administrator phone (10 digits)").strip()
        password = click.prompt(
            "Administrator password (minimum 8 characters)", hide_input=True,
            confirmation_prompt=True,
        )

        if not full_name or len(full_name) > 120:
            raise click.ClickException("Full name must contain between 1 and 120 characters.")
        if not EMAIL_PATTERN.fullmatch(email):
            raise click.ClickException("A valid email address is required.")
        if not PHONE_PATTERN.fullmatch(phone):
            raise click.ClickException("Phone must contain exactly 10 digits.")
        if len(password) < 8:
            raise click.ClickException("Password must contain at least 8 characters.")
        try:
            if db.session.scalar(select(User.id).where(User.email == email)):
                raise click.ClickException("An account with this email already exists.")
            if db.session.scalar(select(User.id).where(User.phone == phone)):
                raise click.ClickException("An account with this phone number already exists.")
            db.session.add(User(
                full_name=full_name,
                email=email,
                phone=phone,
                password_hash=User.hash_password(password),
                role="ADMIN",
            ))
            db.session.commit()
        except IntegrityError as exc:
            db.session.rollback()
            raise click.ClickException("An account with this email or phone already exists.") from exc
        except SQLAlchemyError as exc:
            db.session.rollback()
            raise click.ClickException("Administrator setup failed; check database availability.") from None

        click.echo("Initial administrator account created.")
