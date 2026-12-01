"""Invoice and transaction report tests using isolated SQLite data."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
from app.models import Bid, CropListing, Invoice, Payment, TradeAllocation, User
from app.services.invoices import ensure_paid_invoice
from app.services.payments import PaymentStateError, VerifiedPaymentEvidence, transition_payment


@pytest.fixture
def transaction_app():
    app = create_app("testing", {
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SECRET_KEY": "transactions-test-secret-at-least-thirty-two-bytes",
        "JWT_SECRET_KEY": "transactions-test-jwt-secret-at-least-thirty-two-bytes",
    })
    with app.app_context():
        @event.listens_for(db.engine, "connect")
        def enable_sqlite_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        db.create_all()
        users = [
            User(full_name="Farmer One", email="farmer@example.test", phone="9120000001",
                 password_hash=User.hash_password("TestPassword123"), role="FARMER"),
            User(full_name="Buyer One", email="buyer@example.test", phone="9120000002",
                 password_hash=User.hash_password("TestPassword123"), role="BUYER"),
            User(full_name="Buyer Two", email="buyer2@example.test", phone="9120000003",
                 password_hash=User.hash_password("TestPassword123"), role="BUYER"),
            User(full_name="Admin One", email="admin@example.test", phone="9120000004",
                 password_hash=User.hash_password("TestPassword123"), role="ADMIN"),
            User(full_name="Farmer Two", email="farmer2@example.test", phone="9120000005",
                 password_hash=User.hash_password("TestPassword123"), role="FARMER"),
        ]
        db.session.add_all(users)
        db.session.flush()
        farmer, buyer, other_buyer, admin, other_farmer = users
        listing = CropListing(
            farmer_id=farmer.id, crop_name="Tomato", variety="Arka Rakshak",
            total_quantity=Decimal("20"), accepted_quantity=Decimal("2"),
            remaining_quantity=Decimal("18"), quantity_unit="kg", quality_grade="A",
            expected_price=Decimal("30"), minimum_price=Decimal("20"), location="Mysuru",
            expiry_time=datetime.now(timezone.utc) + timedelta(days=1),
        )
        db.session.add(listing)
        db.session.flush()
        bid = Bid(listing_id=listing.id, buyer_id=buyer.id, bid_price=Decimal("25"),
                  requested_quantity=Decimal("2"), status="ACCEPTED")
        db.session.add(bid)
        db.session.flush()
        allocation = TradeAllocation(
            listing_id=listing.id, bid_id=bid.id, buyer_id=buyer.id, farmer_id=farmer.id,
            accepted_quantity=Decimal("2"), price_per_unit=Decimal("25"), total_amount=Decimal("50"),
        )
        db.session.add(allocation)
        db.session.commit()
        extra_ids = []
        for index in (2, 3, 4, 5):
            extra_listing = CropListing(
                farmer_id=farmer.id, crop_name=f"Test crop {index}", total_quantity=Decimal("5"),
                accepted_quantity=Decimal("1"), remaining_quantity=Decimal("4"), quantity_unit="kg",
                expected_price=Decimal("30"), minimum_price=Decimal("20"), location="Mysuru",
                expiry_time=datetime.now(timezone.utc) + timedelta(days=1),
            )
            db.session.add(extra_listing)
            db.session.flush()
            extra_bid = Bid(listing_id=extra_listing.id, buyer_id=buyer.id, bid_price=Decimal("25"),
                            requested_quantity=Decimal("1"), status="ACCEPTED")
            db.session.add(extra_bid)
            db.session.flush()
            extra_allocation = TradeAllocation(
                listing_id=extra_listing.id, bid_id=extra_bid.id, buyer_id=buyer.id, farmer_id=farmer.id,
                accepted_quantity=Decimal("1"), price_per_unit=Decimal("25"), total_amount=Decimal("25"),
            )
            db.session.add(extra_allocation)
            db.session.flush()
            extra_ids.append(extra_allocation.id)
        db.session.commit()
        ids = {"farmer": farmer.id, "buyer": buyer.id, "other_buyer": other_buyer.id,
               "other_farmer": other_farmer.id,
               "admin": admin.id, "allocation": allocation.id, "listing": listing.id,
               "allocation2": extra_ids[0], "allocation3": extra_ids[1],
               "allocation4": extra_ids[2], "allocation5": extra_ids[3]}
        tokens = {user.role + str(user.id): create_access_token(identity=str(user.id)) for user in users}
        tokens.update({key: create_access_token(identity=str(value.id)) for key, value in
                       zip(("farmer", "buyer", "other_buyer", "admin", "other_farmer"), users)})
    yield app, tokens, ids
    with app.app_context():
        db.drop_all()


def auth(token):
    return {"Authorization": "Bearer " + token}


def create_payment(app, ids, *, status="PENDING", amount="50.00", sandbox_mode="provider", days_ago=0,
                   allocation_key="allocation"):
    with app.app_context():
        payment = Payment(
            allocation_id=ids[allocation_key], buyer_id=ids["buyer"], farmer_id=ids["farmer"],
            expected_amount=Decimal(amount), currency="INR", gateway_merchant_reference="farmer-merchant",
            gateway_order_reference=f"ORDER-{status}-{sandbox_mode}", client_order_id=f"client-{status}-{sandbox_mode}",
            gateway_environment="SANDBOX", gateway_payment_provider="phonepe_pg",
            gateway_sandbox_mode=sandbox_mode, status="CREATED",
        )
        db.session.add(payment)
        db.session.flush()
        if status == "PAID":
            transition_payment(payment, "PENDING", gateway_status="pending")
            payment.gateway_order_reference = f"ORDER-{payment.id}"
            payment.client_order_id = f"client-{payment.id}"
            transition_payment(payment, "PAID", evidence=VerifiedPaymentEvidence(
                payment_id=payment.id, gateway_merchant_reference=payment.gateway_merchant_reference,
                gateway_order_reference=payment.gateway_order_reference, client_order_id=payment.client_order_id,
                amount=Decimal(amount), currency="INR", environment="SANDBOX", provider="phonepe_pg",
                gateway_status="paid", transaction_reference=f"UTR-{payment.id}",
            ))
            payment.paid_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
        else:
            payment.status = status
            payment.created_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
        db.session.commit()
        return payment.id


def test_invoice_requires_paid_payment_and_paid_transition_issues_once(transaction_app):
    app, _tokens, ids = transaction_app
    create_payment(app, ids, status="PENDING")
    with app.app_context():
        payment = db.session.scalar(select(Payment))
        with pytest.raises(ValueError, match="verified paid"):
            ensure_paid_invoice(payment)
        assert db.session.scalar(select(Invoice)) is None

    paid_id = create_payment(app, ids, status="PAID", allocation_key="allocation2")
    with app.app_context():
        payment = db.session.get(Payment, paid_id)
        invoice = db.session.scalar(select(Invoice).where(Invoice.payment_id == paid_id))
        assert invoice is not None
        assert ensure_paid_invoice(payment).id == invoice.id
        assert db.session.query(Invoice).filter_by(payment_id=paid_id).count() == 1
        assert invoice.snapshot["payment_status"] == "PAID · gateway verified"
        assert invoice.snapshot["document_label"] == "SANDBOX PAYMENT RECORD · NO REAL TRANSFER"
        duplicate = Invoice(payment_id=paid_id, invoice_number=invoice.invoice_number,
                            issued_at=invoice.issued_at, snapshot=invoice.snapshot)
        db.session.add(duplicate)
        with pytest.raises(IntegrityError):
            db.session.flush()
        db.session.rollback()
        assert db.session.query(Invoice).filter_by(payment_id=paid_id).count() == 1


def test_invoice_snapshot_is_stable_and_party_authorization(transaction_app):
    app, tokens, ids = transaction_app
    payment_id = create_payment(app, ids, status="PAID")
    client = app.test_client()
    with app.app_context():
        invoice = db.session.scalar(select(Invoice).where(Invoice.payment_id == payment_id))
        invoice_id = invoice.id
        assert invoice.snapshot["buyer"]["name"] == "Buyer One"
        buyer = db.session.get(User, ids["buyer"])
        listing = db.session.get(CropListing, ids["listing"])
        buyer.full_name = "Edited Buyer Name"
        listing.crop_name = "Edited Crop"
        db.session.commit()

    response = client.get(f"/api/invoices/{invoice_id}", headers=auth(tokens["buyer"]))
    assert response.status_code == 200
    snapshot = response.get_json()["data"]["invoice"]["snapshot"]
    assert snapshot["buyer"]["name"] == "Buyer One"
    assert snapshot["crop"]["name"] == "Tomato"
    assert client.get(f"/api/invoices/{invoice_id}", headers=auth(tokens["farmer"])).status_code == 200
    assert client.get(f"/api/invoices/{invoice_id}", headers=auth(tokens["admin"])).status_code == 200
    assert client.get(f"/api/invoices/{invoice_id}", headers=auth(tokens["other_buyer"])).status_code == 403
    assert client.get(f"/api/invoices/{invoice_id}", headers=auth(tokens["other_farmer"])).status_code == 403
    assert client.get("/api/invoices", headers=auth(tokens["other_buyer"])).get_json()["data"]["items"] == []
    assert client.patch(f"/api/invoices/{invoice_id}", headers=auth(tokens["admin"]), json={}).status_code == 405


def test_invoice_pdf_is_authorized_and_safe_filename(transaction_app):
    app, tokens, ids = transaction_app
    create_payment(app, ids, status="PAID")
    client = app.test_client()
    invoice_id = client.get("/api/invoices", headers=auth(tokens["buyer"])).get_json()["data"]["items"][0]["id"]
    pdf = client.get(f"/api/invoices/{invoice_id}/pdf", headers=auth(tokens["buyer"]))
    assert pdf.status_code == 200
    assert pdf.mimetype == "application/pdf"
    assert pdf.data.startswith(b"%PDF-")
    assert "AGRI-" in pdf.headers["Content-Disposition"]
    assert client.get(f"/api/invoices/{invoice_id}/pdf", headers=auth(tokens["other_buyer"])).status_code == 403


def test_simulator_cannot_transition_to_paid_or_issue_final_invoice(transaction_app):
    app, _tokens, ids = transaction_app
    with app.app_context():
        payment = Payment(
            allocation_id=ids["allocation"], buyer_id=ids["buyer"], farmer_id=ids["farmer"],
            expected_amount=Decimal("50.00"), currency="INR", gateway_merchant_reference="simulated",
            gateway_order_reference="sim-order", client_order_id="sim-client", gateway_environment="SANDBOX",
            gateway_payment_provider="phonepe_pg", gateway_sandbox_mode="simulator", status="PENDING",
        )
        db.session.add(payment)
        db.session.flush()
        evidence = VerifiedPaymentEvidence(
            payment_id=payment.id, gateway_merchant_reference=payment.gateway_merchant_reference,
            gateway_order_reference=payment.gateway_order_reference, client_order_id=payment.client_order_id,
            amount=Decimal("50.00"), currency="INR", environment="SANDBOX", provider="phonepe_pg",
            gateway_status="paid", transaction_reference="SIMULATED",
        )
        with pytest.raises(PaymentStateError, match="verified official-provider evidence"):
            transition_payment(payment, "PAID", evidence=evidence)
        assert db.session.scalar(select(Invoice)) is None
        db.session.rollback()


def test_reports_totals_filter_dates_and_exclude_simulator_and_unverified(transaction_app):
    app, tokens, ids = transaction_app
    paid_id = create_payment(app, ids, status="PAID", days_ago=3)
    create_payment(app, ids, status="PENDING", days_ago=2, allocation_key="allocation2")
    create_payment(app, ids, status="FAILED", days_ago=1, allocation_key="allocation3")
    # Legacy invalid data must not inflate completed totals or include internal simulator rows.
    with app.app_context():
        db.session.add(Payment(
            allocation_id=ids["allocation4"], buyer_id=ids["buyer"], farmer_id=ids["farmer"],
            expected_amount=Decimal("75.00"), currency="INR", gateway_merchant_reference="legacy",
            client_order_id="legacy-unverified", gateway_environment="SANDBOX", status="PAID",
            paid_at=datetime.now(timezone.utc),
        ))
        db.session.add(Payment(
            allocation_id=ids["allocation5"], buyer_id=ids["buyer"], farmer_id=ids["farmer"],
            expected_amount=Decimal("900.00"), currency="INR", gateway_merchant_reference="simulator",
            client_order_id="simulator-order", gateway_environment="SANDBOX", status="PAID",
            gateway_payment_provider="phonepe_pg", gateway_sandbox_mode="simulator",
            provider_transaction_reference="simulator-ref", paid_at=datetime.now(timezone.utc),
        ))
        db.session.commit()

    client = app.test_client()
    response = client.get("/api/transactions/report?period=custom&start_date=2026-11-25&end_date=2026-12-01",
                          headers=auth(tokens["admin"]))
    assert response.status_code == 200
    result = response.get_json()["data"]
    assert result["summary"]["transaction_count"] == 4
    assert result["summary"]["verified_paid_count"] == 1
    assert result["summary"]["verified_paid_value"] == "50.00"
    assert result["summary"]["live_paid_count"] == 0
    assert result["summary"]["live_paid_value"] == "0.00"
    assert result["summary"]["pending_count"] == 1
    assert result["summary"]["failed_count"] == 1
    assert client.get("/api/transactions/report?period=custom&start_date=bad&end_date=2026-12-01",
                      headers=auth(tokens["admin"])).status_code == 400
    buyer_report = client.get("/api/transactions/report?period=custom&start_date=2026-11-25&end_date=2026-12-01",
                              headers=auth(tokens["other_buyer"])).get_json()["data"]
    assert buyer_report["items"] == []
    farmer_report = client.get("/api/transactions/report?period=custom&start_date=2026-11-25&end_date=2026-12-01",
                               headers=auth(tokens["farmer"])).get_json()["data"]
    assert farmer_report["summary"]["transaction_count"] == 4


def test_transaction_csv_and_pdf_exports(transaction_app):
    app, tokens, ids = transaction_app
    create_payment(app, ids, status="PAID")
    client = app.test_client()
    query = "period=custom&start_date=2026-11-25&end_date=2026-12-01"
    csv_response = client.get("/api/transactions/export.csv?" + query, headers=auth(tokens["buyer"]))
    pdf_response = client.get("/api/transactions/export.pdf?" + query, headers=auth(tokens["buyer"]))
    assert csv_response.status_code == 200
    assert "text/csv" in csv_response.mimetype
    assert b"verified_paid" in csv_response.data
    assert pdf_response.status_code == 200
    assert pdf_response.data.startswith(b"%PDF-")
    assert client.get("/api/transactions/export.csv?" + query, headers=auth(tokens["other_buyer"])).status_code == 200
