"""Flask front desk. Business rules stay in HotelSystem."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from hms.models.enums import (
    BookingStatus,
    PaymentMethod,
    RoomStatus,
    RoomStyle,
)
from hms.seed import DEFAULT_DB_PATH, load_or_create_system
from hms.services.hotel_system import HotelSystem

ROLES = ("guest", "receptionist", "housekeeper", "manager")
ROOM_PHOTOS = {
    "STANDARD": "images/standard.jpg",
    "DELUXE": "images/deluxe.jpg",
    "FAMILY": "images/family.jpg",
    "BUSINESS_SUITE": "images/suite.jpg",
}


def create_app(db_path: str | Path | None = None) -> Flask:
    app = Flask(__name__)
    app.secret_key = os.environ.get("HOTEL_SECRET", "grand-cape-local-demo")
    system, _created = load_or_create_system(db_path or DEFAULT_DB_PATH)

    def hotel() -> HotelSystem:
        return system

    def room_photo(style) -> str:
        name = style.name if hasattr(style, "name") else str(style)
        filename = ROOM_PHOTOS.get(name, "images/standard.jpg")
        return url_for("static", filename=filename)

    def room_highlights():
        seen: set[RoomStyle] = set()
        picks = []
        for room in system.hotel.rooms:
            if room.style in seen:
                continue
            seen.add(room.style)
            picks.append(room)
        return picks

    @app.context_processor
    def inject_hotel():
        return {
            "hotel": system.hotel,
            "role": session.get("role"),
            "styles": list(RoomStyle),
            "statuses": list(RoomStatus),
            "methods": list(PaymentMethod),
            "result": session.get("result"),
            "room_photo": room_photo,
            "hotel_photo": url_for("static", filename="images/hotel.jpg"),
        }

    def fail(endpoint: str, **params):
        def respond(exc: Exception):
            flash(str(exc), "error")
            return redirect(url_for(endpoint, **params))

        return respond

    def call(endpoint: str, action, **params):
        try:
            action()
        except (ValueError, KeyError, PermissionError) as exc:
            return fail(endpoint, **params)(exc)
        return redirect(url_for(endpoint, **params))

    def require(role: str):
        if session.get("role") != role:
            flash("Choose that role from the front page.", "error")
            return redirect(url_for("home"))
        return None

    @app.get("/")
    def home():
        counts = system.hotel.occupancy_report()
        return render_template(
            "index.html", counts=counts, highlights=room_highlights()
        )

    @app.get("/enter/<role>")
    def enter(role: str):
        if role not in ROLES:
            flash("Unknown role.", "error")
            return redirect(url_for("home"))
        session["role"] = role
        session.pop("result", None)
        return redirect(url_for(role if role != "receptionist" else "desk"))

    @app.get("/leave")
    def leave():
        session.clear()
        return redirect(url_for("home"))

    @app.get("/guest")
    def guest():
        if session.get("role") != "guest" and request.args.get("check_in"):
            session["role"] = "guest"
        blocked = require("guest")
        if blocked:
            return blocked
        email = session.get("guest_email", "")
        rooms = []
        check_in = request.args.get("check_in", "")
        check_out = request.args.get("check_out", "")
        style_name = request.args.get("style", "")
        if request.args.get("work") == "yes" and not style_name:
            style_name = "BUSINESS_SUITE"
        max_price = request.args.get("max_price", "")
        if check_in and check_out:
            try:
                rooms = hotel().search_rooms(
                    _date(check_in),
                    _date(check_out),
                    style=RoomStyle[style_name] if style_name else None,
                    max_price=_amount(max_price) if max_price else None,
                )
            except (ValueError, KeyError) as exc:
                flash(str(exc), "error")
        mine = [
            booking
            for booking in hotel().list_bookings()
            if email and booking.guest_email == email
        ]
        bills = [
            invoice
            for invoice in hotel().list_invoices()
            if email and invoice.guest_email == email
        ]
        return render_template(
            "guest.html",
            rooms=rooms,
            check_in=check_in,
            check_out=check_out,
            style_name=style_name,
            max_price=max_price,
            email=email,
            guest_name=session.get("guest_name", ""),
            bookings=mine,
            invoices=bills,
            checked_in=[
                booking
                for booking in mine
                if booking.booking_status == BookingStatus.CHECKED_IN
            ],
        )

    @app.post("/guest/book")
    def guest_book():
        blocked = require("guest")
        if blocked:
            return blocked

        def action():
            booking = hotel().make_booking(
                request.form["room_number"].strip(),
                request.form["guest_name"].strip(),
                request.form["guest_email"].strip(),
                _date(request.form["check_in"]),
                _date(request.form["check_out"]),
                request.form.get("phone", "").strip(),
            )
            session["guest_email"] = booking.guest_email
            session["guest_name"] = booking.guest_name
            session["result"] = (
                f"Booking ID: {booking.booking_id}\n"
                f"Room {booking.room_number}, {booking.check_in} to {booking.check_out}."
            )
            flash(f"Booking {booking.booking_id} confirmed.", "ok")

        return call("guest", action)

    @app.post("/guest/cancel")
    def guest_cancel():
        blocked = require("guest")
        if blocked:
            return blocked

        def action():
            booking = hotel().cancel_booking(
                request.form["booking_id"], request.form["guest_email"]
            )
            session["guest_email"] = booking.guest_email
            session["result"] = f"Booking {booking.booking_id} cancelled."
            flash(session["result"], "ok")

        return call("guest", action)

    @app.post("/guest/service")
    def guest_service():
        blocked = require("guest")
        if blocked:
            return blocked

        def action():
            charge = hotel().request_room_service(
                request.form["booking_id"].strip(),
                request.form["description"].strip(),
                _amount(request.form["amount"]),
            )
            session["result"] = str(charge)
            flash("Room service added to the stay.", "ok")

        return call("guest", action)

    @app.post("/guest/pay")
    def guest_pay():
        blocked = require("guest")
        if blocked:
            return blocked
        return _pay("guest")

    @app.get("/desk")
    def desk():
        blocked = require("receptionist")
        if blocked:
            return blocked
        return render_template(
            "receptionist.html",
            bookings=hotel().list_bookings(),
            invoices=hotel().list_invoices(),
            rooms=hotel().hotel.rooms,
        )

    @app.post("/desk/book")
    def desk_book():
        blocked = require("receptionist")
        if blocked:
            return blocked

        def action():
            booking = hotel().make_booking(
                request.form["room_number"].strip(),
                request.form["guest_name"].strip(),
                request.form["guest_email"].strip(),
                _date(request.form["check_in"]),
                _date(request.form["check_out"]),
                request.form.get("phone", "").strip(),
            )
            session["result"] = f"Booking ID: {booking.booking_id}"
            flash(f"Walk-in booking {booking.booking_id} confirmed.", "ok")

        return call("desk", action)

    @app.post("/desk/check-in")
    def desk_check_in():
        blocked = require("receptionist")
        if blocked:
            return blocked

        def action():
            booking, key = hotel().check_in(request.form["booking_id"].strip())
            session["result"] = f"{booking}\nRoom key: {key}"
            flash(f"Checked in. Room key {key.barcode}.", "ok")

        return call("desk", action)

    @app.post("/desk/check-out")
    def desk_check_out():
        blocked = require("receptionist")
        if blocked:
            return blocked

        def action():
            invoice = hotel().check_out(request.form["booking_id"].strip())
            session["result"] = invoice.summary()
            flash(f"Invoice {invoice.invoice_id} total R{invoice.total_amount:.2f}.", "ok")

        return call("desk", action)

    @app.post("/desk/pay")
    def desk_pay():
        blocked = require("receptionist")
        if blocked:
            return blocked
        return _pay("desk")

    @app.post("/desk/room")
    def desk_room():
        blocked = require("receptionist")
        if blocked:
            return blocked

        def action():
            status_name = request.form.get("status", "")
            price_raw = request.form.get("price", "").strip()
            room = hotel().hotel.update_room(
                request.form["room_number"].strip(),
                price=_amount(price_raw) if price_raw else None,
                status=RoomStatus[status_name] if status_name else None,
            )
            hotel().save()
            session["result"] = str(room)
            flash(f"Room {room.number} updated.", "ok")

        return call("desk", action)

    @app.get("/housekeeper")
    def housekeeper():
        blocked = require("housekeeper")
        if blocked:
            return blocked
        return render_template("housekeeper.html", rooms=hotel().hotel.rooms)

    @app.post("/housekeeper")
    def housekeeper_log():
        blocked = require("housekeeper")
        if blocked:
            return blocked

        def action():
            mark_available = request.form.get("mark_available") == "yes"
            status_name = request.form.get("status", "")
            entry = hotel().log_housekeeping(
                request.form["room_number"].strip(),
                request.form["staff_name"].strip(),
                "Clean" if mark_available else request.form["activity"].strip(),
                "Marked available" if mark_available else request.form.get("notes", ""),
                set_status=RoomStatus.AVAILABLE
                if mark_available
                else (RoomStatus[status_name] if status_name else None),
                mark_cleaned=mark_available,
            )
            session["result"] = entry
            flash("Housekeeping log saved.", "ok")

        return call("housekeeper", action)

    @app.get("/manager")
    def manager():
        blocked = require("manager")
        if blocked:
            return blocked
        return render_template(
            "manager.html",
            counts=hotel().hotel.occupancy_report(),
            notes=hotel().notifications,
            staff=hotel().list_staff(),
        )

    @app.post("/manager/staff")
    def manager_staff():
        blocked = require("manager")
        if blocked:
            return blocked

        def action():
            member = hotel().add_staff(
                request.form["role"],
                request.form["name"].strip(),
                request.form["email"].strip(),
            )
            session["result"] = str(member)
            flash(f"Added {member.role()} {member.name}.", "ok")

        return call("manager", action)

    @app.post("/manager/assign")
    def manager_assign():
        blocked = require("manager")
        if blocked:
            return blocked

        def action():
            member = hotel().assign_staff(
                request.form["staff_id"].strip(),
                request.form["assignment"].strip(),
            )
            session["result"] = str(member)
            flash(f"Assigned {member.name}.", "ok")

        return call("manager", action)

    def _pay(endpoint: str):
        def action():
            method = PaymentMethod[request.form["method"]]
            invoice = hotel().pay_invoice(request.form["invoice_id"].strip(), method)
            session["result"] = invoice.summary()
            flash(
                f"Paid invoice {invoice.invoice_id} by {method.value}.",
                "ok",
            )

        return call(endpoint, action)

    return app


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError("Enter a date as YYYY-MM-DD.") from exc


def _amount(value: str) -> float:
    try:
        amount = float(value.strip())
    except ValueError as exc:
        raise ValueError("Enter a number.") from exc
    if amount < 0:
        raise ValueError("Amount cannot be negative.")
    return amount


def main() -> None:
    db = os.environ.get("HOTEL_DB")
    app = create_app(Path(db) if db else None)
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")))
