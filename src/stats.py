"""
stats.py

Turns arrivals into reliability counts and saves them to DynamoDB.

aggregate:   counts each arrival into 4 rows (route all-time, route by hour,
             stop all-time, route by day). Skips arrivals with no scheduled time.
             routes rows are keyed by route number (01)
save_totals: ADDs those counts to the running totals in the table.

Only counts are stored. Percentages are worked out when reading (report.py / api.py).
Used by process.py (every hour) and backfill.py (rebuild).
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import boto3
dynamodb = boto3.resource("dynamodb")
# Rush hours (Toronto time), picked from the hour charts: morning + afternoon commute
RUSH_HOURS = {"06", "07", "08", "15", "16", "17"}

def aggregate(final, route_numbers):
    """Count arrivals into scoreboard rows: (pk, sk) -> {early, on_time, late, total}."""
    totals = {}

    for arrival in final:

        # skip placeholder arrivals with no scheduled time (feed sends 0 = Dec 31, 1969).
        if (arrival["scheduled_time"] ==  0):
            continue
        
        number = route_numbers.get(arrival["route_id"], arrival["route_id"])   # "5933" -> "01"
        # Unix seconds -> Toronto time (used by the hour and day keys)
        when = datetime.fromtimestamp(arrival["scheduled_time"], ZoneInfo("America/Toronto"))
        month = when.strftime("%Y-%m")                                      # "2026-10"
        hour = when.strftime("%H")                                          # "17"

        route_all = ("ROUTE#" + number, "ALL")                              # route overall
        route_hour = ("ROUTE#" + number, "HOUR#" + hour)                    # route at that hour
        stop_all = ("STOP#" + arrival["stop_id"], "ALL")                    # stop overall
        day_route = ("DAY#" + when.strftime("%Y-%m-%d"), "ROUTE#" + number) # route on that day
        month_all = ("MONTH#" + month, "ALL")                               # all of Hamilton that month
        month_route = ("MONTH#" + month, "ROUTE#" + number)                 # route that month

        keys = [route_all, route_hour, stop_all, day_route, month_all, month_route]

        # Rush row only counts arrivals scheduled in a rush hour
        if hour in RUSH_HOURS:
            month_rush = ("MONTH#" + month, "ROUTE#" + number + "#RUSH")   # route that month, rush hours only
            month_all_rush = ("MONTH#" + month, "RUSH")
            keys.append(month_rush)
            keys.append(month_all_rush)

        # "on time" -> "on_time" (the counter names can't have spaces)
        status = arrival["status"].replace(" ", "_")

        # This one arrival adds +1 to every row it belongs to (6, or 7 in rush hour)
        for key in keys:
            if key not in totals:                                   # first time seeing this row -> start at zero
                totals[key] = {"early": 0, "on_time": 0, "late": 0, "total": 0}
            totals[key][status] += 1                                # +1 early / on_time / late
            totals[key]["total"] += 1                               # +1 total

    return totals

def save_totals(table_name, totals):
    """Add this hour's counts onto the running totals in DynamoDB (one update_item per row)."""
    # table_name = which DynamoDB table (from the TABLE_NAME env var, set by CDK)
    # totals = the dict from aggregate: (pk, sk) -> {early, on_time, late, total}
    table = dynamodb.Table(table_name)

    for (pk, sk), counts in totals.items():          # unpack the tuple key, same trick as save_arrivals
        table.update_item(
            Key={"pk": pk, "sk": sk},
            UpdateExpression="ADD early :e, on_time :o, late :l, #t :t",   # total -> #t
            ExpressionAttributeNames={"#t": "total"},                       # new: #t means the "total" column
            ExpressionAttributeValues={
                ":e": counts["early"],
                ":o": counts["on_time"],
                ":l": counts["late"],
                ":t": counts["total"],
            },
        )
        
    print(f"Added {len(totals)} rows to {table_name}")

if __name__ == "__main__":
    records = [
        {"trip_id": "3324573", "stop_sequence": 14, "route_id": "5780", "stop_id": "2345", "time": 1760551920, "scheduled_time": 1760551680, "offset": 240, "status": "on time"},
        {"trip_id": "3324573", "stop_sequence": 15, "route_id": "5780", "stop_id": "2346", "time": 1760552400, "scheduled_time": 1760551800, "offset": 600, "status": "late"},
        {"trip_id": "3324999", "stop_sequence": 3,  "route_id": "5828", "stop_id": "1100", "time": 1760551320, "scheduled_time": 1760551500, "offset": -180, "status": "early"},
        {"trip_id": "999", "stop_sequence": 1, "route_id": "5780", "stop_id": "2345", "time": 0, "scheduled_time": 0, "offset": 0, "status": "on time"},
    ]

    totals = aggregate(records, {"5780": "02", "5828": "01"})
    for key, counts in totals.items():
        print(key, counts)