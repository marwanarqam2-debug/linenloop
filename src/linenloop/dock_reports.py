"""Dock reporting: utilisation per door and competing requests.

Utilisation counts reserving and completed appointments against a
door's operating minutes for one day, in basis points, alongside
late arrivals, no-shows and detention charged. Conflicts are the
requested appointments that overlap a reserving appointment (or
each other) on the same door: they cannot all be confirmed, and
the report names the pairs instead of letting confirmation fail
one at a time. A report with conflicts is a negative answer.
"""

from __future__ import annotations

from typing import Any

from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row


def dock_report(db: Database, plant_code: str, on_date: str) -> dict[str, Any]:
    plant = sc.plant_ref(db, plant_code, active=False)
    day = v.parse_date(on_date, "date").isoformat()
    doors = db.query(
        "SELECT d.*, p.code AS plant_code FROM dock_doors d"
        " JOIN plants p ON p.id = d.plant_id WHERE d.plant_id = ? ORDER BY d.code",
        (plant["id"],),
    )
    appointments = db.query(
        "SELECT a.*, d.code AS door_code FROM dock_appointments a"
        " JOIN dock_doors d ON d.id = a.door_id"
        " WHERE d.plant_id = ? AND substr(a.scheduled_start, 1, 10) = ?"
        " ORDER BY a.scheduled_start, a.code",
        (plant["id"], day),
    )
    door_rows: list[Row] = []
    for door in doors:
        mine = [row for row in appointments if int(row["door_id"]) == int(door["id"])]
        booked = sum(
            sc.minutes_between(
                sc.parse_moment(str(row["scheduled_start"]), "start"),
                sc.parse_moment(str(row["scheduled_end"]), "end"),
            )
            for row in mine
            if row["status"] in ("confirmed", "checked_in", "unloading", "completed")
        )
        operating = sc.time_minutes(str(door["close_time"]), "close time") - sc.time_minutes(
            str(door["open_time"]), "open time"
        )
        door_rows.append(
            {
                "door_code": door["code"],
                "kind": door["kind"],
                "status": door["status"],
                "operating_minutes": operating,
                "booked_minutes": booked,
                "utilisation_bps": sc.bps(booked, operating),
                "appointments": len(mine),
                "requested": sum(1 for row in mine if row["status"] == "requested"),
                "completed": sum(1 for row in mine if row["status"] == "completed"),
                "no_shows": sum(1 for row in mine if row["status"] == "no_show"),
                "late_arrivals": sum(1 for row in mine if int(row["late_minutes"]) > 0),
                "pallets": sum(
                    int(row["pallets"])
                    for row in mine
                    if row["status"] in ("confirmed", "checked_in", "unloading", "completed")
                ),
                "detention_cents": sum(int(row["detention_cents"]) for row in mine),
            }
        )
    conflicts: list[Row] = []
    active = [
        row
        for row in appointments
        if row["status"] in ("requested", "confirmed", "checked_in", "unloading")
    ]
    for index, left in enumerate(active):
        for right in active[index + 1 :]:
            if int(left["door_id"]) != int(right["door_id"]):
                continue
            if "requested" not in (left["status"], right["status"]):
                continue  # reserving pairs cannot overlap; the domain refuses them
            if str(left["scheduled_start"]) < str(right["scheduled_end"]) and str(
                right["scheduled_start"]
            ) < str(left["scheduled_end"]):
                conflicts.append(
                    {
                        "door_code": left["door_code"],
                        "appointment": left["code"],
                        "appointment_status": left["status"],
                        "competing": right["code"],
                        "competing_status": right["status"],
                        "overlap_start": max(
                            str(left["scheduled_start"]), str(right["scheduled_start"])
                        ),
                        "overlap_end": min(str(left["scheduled_end"]), str(right["scheduled_end"])),
                    }
                )
    return {
        "plant_code": plant_code,
        "date": day,
        "doors": door_rows,
        "conflicts": conflicts,
        "detention_cents": sum(int(row["detention_cents"]) for row in door_rows),
        "booked_minutes": sum(int(row["booked_minutes"]) for row in door_rows),
    }
