"""The website uses the same hotel rules as the command-line desk."""

from __future__ import annotations

from datetime import date, timedelta

from hms.web.app import create_app


def _client(tmp_path):
    app = create_app(tmp_path / "hotel.db")
    app.config["TESTING"] = True
    return app.test_client()


def test_guest_books_and_cannot_check_in_early(tmp_path):
    client = _client(tmp_path)
    start = date.today() + timedelta(days=10)
    end = start + timedelta(days=2)

    home = client.get("/")
    assert home.status_code == 200
    assert b"Grand Cape Hotel" in home.data

    client.get("/enter/guest")
    booked = client.post(
        "/guest/book",
        data={
            "room_number": "102",
            "guest_name": "Ada Lovelace",
            "guest_email": "ada@example.com",
            "phone": "",
            "check_in": start.isoformat(),
            "check_out": end.isoformat(),
        },
        follow_redirects=True,
    )
    assert b"confirmed" in booked.data
    booking_id = booked.data.split(b"Booking ID: ")[1][:8].decode()

    client.get("/enter/receptionist")
    denied = client.post(
        "/desk/check-in",
        data={"booking_id": booking_id},
        follow_redirects=True,
    )
    assert b"check in only from" in denied.data


def test_guest_cannot_cancel_someone_elses_booking(tmp_path):
    client = _client(tmp_path)
    start = date.today() + timedelta(days=4)
    end = start + timedelta(days=2)
    client.get("/enter/guest")
    booked = client.post(
        "/guest/book",
        data={
            "room_number": "301",
            "guest_name": "Grace Hopper",
            "guest_email": "grace@example.com",
            "phone": "",
            "check_in": start.isoformat(),
            "check_out": end.isoformat(),
        },
        follow_redirects=True,
    )
    booking_id = booked.data.split(b"Booking ID: ")[1][:8].decode()
    denied = client.post(
        "/guest/cancel",
        data={"booking_id": booking_id, "guest_email": "other@example.com"},
        follow_redirects=True,
    )
    assert b"your own booking" in denied.data
