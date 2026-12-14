"""KAN-107: tabelele pentru evaluări (`facility_ratings`) și sesizări
(`facility_reports`) și constrângerile lor din baza de date.

Fiecare test încearcă direct în baza de date o valoare greșită și verifică
numele constrângerii care o oprește.
"""

from datetime import datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.models import (
    Booking,
    BookingStatus,
    FacilityRating,
    FacilityReport,
    ReportStatus,
)
from app.models.facility_feedback import PHOTO_CONTENT_TYPES, PHOTO_MAX_BYTES
from tests.conftest import ADMIN, ANDREI, TEREN, make_booking

PAST = datetime(2030, 1, 3, 10)  # o rezervare încheiată


def violated(db, item) -> str:
    """Numele constrângerii încălcate la salvarea lui `item`."""
    db.add(item)
    with pytest.raises(IntegrityError) as error:
        db.flush()
    db.rollback()
    return error.value.orig.diag.constraint_name


def report(**overrides) -> FacilityReport:
    values = {
        "user_id": ANDREI,
        "facility_id": TEREN,
        "description": "Plasa porții din stânga este ruptă.",
    }
    return FacilityReport(**{**values, **overrides})


# ---------- evaluări ----------


def test_a_rating_is_saved(db):
    booking = make_booking(db, start=PAST, status=BookingStatus.COMPLETED)
    db.add(FacilityRating(booking_id=booking.id, score=5, comment="Teren foarte bun."))
    db.commit()
    rating = db.scalar(select(FacilityRating))
    assert (rating.score, rating.booking.facility_id) == (5, TEREN)
    assert rating.created_at is not None


def test_only_one_rating_per_booking(db):
    booking = make_booking(db, start=PAST, status=BookingStatus.COMPLETED)
    db.add(FacilityRating(booking_id=booking.id, score=4))
    db.commit()
    second = FacilityRating(booking_id=booking.id, score=2)
    assert violated(db, second) == "uq_ratings_booking"


@pytest.mark.parametrize("score", [0, 6, -1])
def test_the_score_is_between_1_and_5(db, score):
    booking = make_booking(db, start=PAST, status=BookingStatus.COMPLETED)
    rating = FacilityRating(booking_id=booking.id, score=score)
    assert violated(db, rating) == "ck_ratings_score"


def test_an_empty_comment_is_stored_as_missing_not_blank(db):
    booking = make_booking(db, start=PAST, status=BookingStatus.COMPLETED)
    rating = FacilityRating(booking_id=booking.id, score=3, comment="   ")
    assert violated(db, rating) == "ck_ratings_comment"


def test_a_rating_needs_an_existing_booking(db):
    rating = FacilityRating(booking_id=999_999, score=3)
    assert violated(db, rating) == "facility_ratings_booking_id_fkey"


def test_deleting_the_booking_deletes_its_rating(db):
    booking = make_booking(db, start=PAST, status=BookingStatus.COMPLETED)
    db.add(FacilityRating(booking_id=booking.id, score=4))
    db.commit()
    db.delete(db.get(Booking, booking.id))
    db.commit()
    assert db.scalar(select(FacilityRating)) is None


# ---------- sesizări ----------


def test_a_report_is_saved_as_new_without_photo(db):
    db.add(report())
    db.commit()
    saved = db.scalar(select(FacilityReport))
    assert saved.status == ReportStatus.NEW
    assert saved.photo is None and saved.resolved_at is None


def test_the_description_has_at_least_10_characters(db):
    assert violated(db, report(description="   Rupt.  ")) == "ck_reports_description"


def test_a_photo_needs_its_type_and_the_type_needs_a_photo(db):
    assert violated(db, report(photo=b"\xff\xd8\xff")) == "ck_reports_photo"
    assert violated(db, report(photo_content_type="image/png")) == "ck_reports_photo"


@pytest.mark.parametrize("content_type", ["image/gif", "application/pdf", "text/html"])
def test_only_jpeg_png_and_webp_photos(db, content_type):
    item = report(photo=b"x", photo_content_type=content_type)
    assert violated(db, item) == "ck_reports_photo_type"


def test_photos_are_at_most_2_mb(db):
    db.add(report(photo=b"x" * PHOTO_MAX_BYTES, photo_content_type="image/jpeg"))
    db.commit()  # exact 2 MB: acceptat
    too_big = report(photo=b"x" * (PHOTO_MAX_BYTES + 1), photo_content_type="image/png")
    assert violated(db, too_big) == "ck_reports_photo_size"


def test_resolved_at_goes_together_with_the_resolved_status(db):
    resolved_without_date = report(status=ReportStatus.RESOLVED)
    assert violated(db, resolved_without_date) == "ck_reports_resolved"
    new_with_date = report(resolved_at=datetime(2030, 1, 7, 9))
    assert violated(db, new_with_date) == "ck_reports_resolved"

    db.add(
        report(
            status=ReportStatus.RESOLVED,
            resolved_at=datetime(2030, 1, 7, 9),
            resolved_by_user_id=ADMIN,
            admin_note="Plasa a fost înlocuită.",
        )
    )
    db.commit()


def test_a_report_may_point_to_a_booking_which_can_disappear(db):
    booking = make_booking(db, start=PAST, status=BookingStatus.COMPLETED)
    db.add(report(booking_id=booking.id))
    db.commit()
    db.delete(db.get(Booking, booking.id))
    db.commit()
    db.expire_all()
    assert db.scalar(select(FacilityReport)).booking_id is None


def test_the_photo_is_not_loaded_with_the_list(db):
    db.add(report(photo=b"\x89PNG", photo_content_type="image/png"))
    db.commit()
    db.expire_all()
    loaded = db.scalar(select(FacilityReport))
    assert "photo" not in loaded.__dict__  # citită doar la cerere
    assert loaded.photo == b"\x89PNG"


def test_python_and_database_values_match(db):
    labels = db.scalars(
        text("SELECT unnest(enum_range(NULL::report_status))::text")
    ).all()
    assert labels == [status.value for status in ReportStatus]
    assert set(PHOTO_CONTENT_TYPES) == {"image/jpeg", "image/png", "image/webp"}
