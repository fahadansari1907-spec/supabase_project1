import os
from uuid import UUID

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from postgrest import APIError
from supabase import Client, create_client

load_dotenv()

app = Flask(__name__)

supabase_url = os.environ.get("SUPABASE_URL")
supabase_key = os.environ.get("SUPABASE_PUBLISHABLE_KEY")
supabase: Client | None = None
if supabase_url and supabase_key:
    supabase = create_client(supabase_url, supabase_key)


@app.after_request
def allow_cross_origin(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    response.headers["Access-Control-Max-Age"] = "86400"
    return response


def db():
    if supabase is None:
        return None, (jsonify(error="Backend database is not configured"), 503)
    return supabase, None


def valid_uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def database_error(error):
    return jsonify(error="Database request failed", details=getattr(error, "message", str(error))), 500


@app.get("/")
def index():
    return jsonify(service="events-api", endpoints=[
        "GET /api/events",
        "GET /api/events/<id>",
        "POST /api/registrations",
        "GET /api/me/registrations?user_id=<uuid>",
        "GET /api/events/<id>/registrations?organizer_id=<uuid>",
    ])


@app.get("/api/events")
def list_events():
    client, error = db()
    if error:
        return error
    try:
        result = client.table("events").select("*").execute()
        return jsonify(result.data)
    except APIError as exc:
        return database_error(exc)


@app.get("/api/events/<event_id>")
def get_event(event_id):
    event_id = valid_uuid(event_id)
    if not event_id:
        return jsonify(error="id must be a valid UUID"), 400
    client, error = db()
    if error:
        return error
    try:
        result = client.table("events").select("*").eq("id", event_id).limit(1).execute()
        if not result.data:
            return jsonify(error="Event not found"), 404
        return jsonify(result.data[0])
    except APIError as exc:
        return database_error(exc)


@app.post("/api/registrations")
def create_registration():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Request body must be a JSON object"), 400
    user_id = valid_uuid(body.get("user_id"))
    event_id = valid_uuid(body.get("event_id"))
    if not user_id or not event_id:
        return jsonify(error="user_id and event_id must be valid UUIDs"), 400

    client, error = db()
    if error:
        return error
    try:
        event_result = client.table("events").select("id,capacity,status").eq("id", event_id).limit(1).execute()
        if not event_result.data:
            return jsonify(error="Event not found"), 404
        event = event_result.data[0]
        status = (event.get("status") or "").lower()
        if status in ("closed", "cancelled", "canceled", "full"):
            return jsonify(error="Event is not open for registration"), 409

        existing = client.table("registrations").select("id").eq("user_id", user_id).eq("event_id", event_id).limit(1).execute()
        if existing.data:
            return jsonify(error="User is already registered for this event"), 409

        capacity = event.get("capacity")
        if capacity is not None:
            count_result = client.table("registrations").select("id", count="exact").eq("event_id", event_id).execute()
            if count_result.count is not None and count_result.count >= capacity:
                return jsonify(error="Event has reached capacity"), 409

        result = client.table("registrations").insert({"user_id": user_id, "event_id": event_id}).execute()
        registration = result.data[0] if result.data else {"user_id": user_id, "event_id": event_id}
        return jsonify(registration), 201
    except APIError as exc:
        return database_error(exc)


@app.get("/api/me/registrations")
def list_my_registrations():
    user_id = valid_uuid(request.args.get("user_id"))
    if not user_id:
        return jsonify(error="user_id query parameter must be a valid UUID"), 400
    client, error = db()
    if error:
        return error
    try:
        result = client.table("registrations").select("*, events(*)").eq("user_id", user_id).execute()
        return jsonify(result.data)
    except APIError as exc:
        return database_error(exc)


@app.get("/api/events/<event_id>/registrations")
def list_event_registrations(event_id):
    event_id = valid_uuid(event_id)
    organizer_id = valid_uuid(request.args.get("organizer_id"))
    if not event_id:
        return jsonify(error="id must be a valid UUID"), 400
    if not organizer_id:
        return jsonify(error="organizer_id query parameter must be a valid UUID"), 400
    client, error = db()
    if error:
        return error
    try:
        event_result = client.table("events").select("id,organizer_id").eq("id", event_id).limit(1).execute()
        if not event_result.data:
            return jsonify(error="Event not found"), 404
        if event_result.data[0].get("organizer_id") != organizer_id:
            return jsonify(error="Organizer does not match this event"), 403
        result = client.table("registrations").select("*, users(id,email)").eq("event_id", event_id).execute()
        return jsonify(result.data)
    except APIError as exc:
        return database_error(exc)


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "false").lower() == "true")
