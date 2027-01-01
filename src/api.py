"""
api.py

API for the v0.4 dashboard. The middleman between the website and DynamoDB.

The browser can't read DynamoDB directly, so these functions read the stats
table and return only what each page needs (as dicts, later sent as JSON).

get_route(route_id):          overall % + hour-by-hour % for one route (route page)
get_route_day(route_id, day): one route on one day (Days tab)
get_home():                   all of Hamilton combined (main screen)
get_leaderboard():            main routes, best to worst (main screen)
get_stop(stop_id):            one stop, all routes combined (stop lookup)
Coming: lambda_handler
"""

# Paths the website can call (I designed these; frontend must use the same ones):
#   /home                          -> get_home()                    all of Hamilton
#   /leaderboard                   -> get_leaderboard()             main routes, best -> worst
#   /routes/<route_id>             -> get_route(route_id)           e.g. /routes/01
#   /routes/<route_id>/days/<day>  -> get_route_day(route_id, day)  e.g. /routes/01/days/2026-10-21
#   /stops/<stop_id>               -> get_stop(stop_id)             e.g. /stops/2345
#   /stops                         -> get_stops()                   every stop id + name
#   anything else                  -> 404 {"error": "not found"}

import boto3                                        # talk to DynamoDB
from boto3.dynamodb.conditions import Key, Attr     # Key = query conditions, Attr = scan filters

import json 
import os
import csv
import io

dynamodb = boto3.resource("dynamodb")                                         # connect to DynamoDB
table = dynamodb.Table(os.environ.get("TABLE_NAME", "RouteScoreStack-StatsTableV4F98C2DF2-1RSS6MT4DD9HD"))

s3 = boto3.client("s3")
BUCKET = os.environ.get("BUCKET_NAME", "routescorestack-rawfeedbucket504cf208-nsj9oprvyysm")

MIN_ROUTE_ARRIVALS = 10000      # leaderboard only counts main routes (skips tiny/special services)

def read_s3_text(key):
    obj = s3.get_object(Bucket=BUCKET, Key=key)
    return obj["Body"].read().decode("utf-8")

def load_routes(text):
    """Read routes.txt text into a dict of route number -> 'short long' name, e.g. "01" -> "01 KING"."""
    routes = {}

    reader = csv.DictReader(io.StringIO(text))          # text acts like a file; first line = column names
    for row in reader:
        route_number = row["route_short_name"]
        route_name = f"{row['route_short_name']} {row['route_long_name']}"   # e.g. "02 BARTON"
        routes[route_number] = route_name

    return routes

def load_stops(text):
    """Read stops.txt text into a dict of stop_id -> stop name."""
    stops = {}

    reader = csv.DictReader(io.StringIO(text))          # text acts like a file
    for row in reader:
        stop_id = row["stop_id"]
        stop_name = row["stop_name"]                    # e.g. "MELVIN at ADAIR"
        stops[stop_id] = stop_name

    return stops

routes = load_routes(read_s3_text("static/routes.txt"))
stops = load_stops(read_s3_text("static/stops.txt"))

def pct(part, total):
    """Percent, safe if total is 0."""
    return round(part / total * 100, 1) if total else 0


def scan_all(filter_expression):
    """Scan the whole table, following LastEvaluatedKey so nothing is missed.

    DynamoDB returns at most 1 MB per scan call (measured BEFORE the filter),
    so one call can quietly return only part of the table.
    """
    response = table.scan(FilterExpression=filter_expression)
    rows = response["Items"]
    while "LastEvaluatedKey" in response:                      # more data left?
        response = table.scan(FilterExpression=filter_expression,
                              ExclusiveStartKey=response["LastEvaluatedKey"])   # continue where it stopped
        rows.extend(response["Items"])                         # add this page's rows to the list
    return rows


def get_route(route_id):
    response = table.query(KeyConditionExpression=Key("pk").eq("ROUTE#" + route_id))
    rows = response["Items"]

    overall = None      # None = no ALL row found yet (null in JSON)
    hours = []

    for row in rows:
        sk = row["sk"]
        early = int(row["early"])                      # DynamoDB gives Decimal -> int
        on_time = int(row["on_time"])
        late = int(row["late"])
        total = int(row["total"])

        if sk == "ALL":
            overall = {
                "on_time": pct(on_time, total),
                "late": pct(late, total),
                "early": pct(early, total),
                "total": total,
            }

        elif sk.startswith("HOUR#"):
            hours.append({
                "hour": sk.replace("HOUR#", ""),
                "on_time": pct(on_time, total),
                "late": pct(late, total),
                "early": pct(early, total),
                "total": total,
            })

    result = {
        "route_id": route_id,
        "name": routes.get(route_id, "Unknown"),
        "overall": overall,
        "hours": hours,
    }

    return result


def get_route_day(route_id, day):
    response = table.query(KeyConditionExpression=Key("pk").eq("DAY#" + day) & Key("sk").eq("ROUTE#" + route_id))
    rows = response["Items"]

    if not rows:
        return None

    row = rows[0]       # pk + sk match at most one row

    early = int(row["early"])                      # DynamoDB gives Decimal -> int
    on_time = int(row["on_time"])
    late = int(row["late"])
    total = int(row["total"])

    result = {
        "route_id": route_id,
        "name": routes.get(route_id, "Unknown"),
        "day": day,
        "on_time": pct(on_time, total),
        "late": pct(late, total),
        "early": pct(early, total),
        "total": total,
    }

    return result


def get_home():
    rows = scan_all(Attr("pk").begins_with("ROUTE#") & Attr("sk").eq("ALL"))   # every route's all-time row

    system = {"early": 0, "on_time": 0, "late": 0, "total": 0}   # all of Hamilton combined
    for row in rows:
        system["early"] += int(row["early"])       # DynamoDB gives Decimal -> int
        system["on_time"] += int(row["on_time"])
        system["late"] += int(row["late"])
        system["total"] += int(row["total"])

    system_result = {
        "on_time": pct(system["on_time"], system["total"]),
        "late": pct(system["late"], system["total"]),
        "early": pct(system["early"], system["total"]),
        "total": system["total"],
    }

    return system_result


def get_leaderboard():
    rows = scan_all(Attr("pk").begins_with("ROUTE#") & Attr("sk").eq("ALL"))   # every route's all-time row

    leaderboard = []

    for row in rows:
        total = int(row["total"])
        if total < MIN_ROUTE_ARRIVALS:              # skip tiny/special routes
            continue

        early = int(row["early"])                  # DynamoDB gives Decimal -> int
        on_time = int(row["on_time"])
        late = int(row["late"])
        route_id = row["pk"].replace("ROUTE#", "") # "ROUTE#01" -> "01"

        leaderboard.append({
            "route_id": route_id,   
            "name": routes.get(route_id, "Unknown"),
            "on_time": pct(on_time, total),
            "late": pct(late, total),
            "early": pct(early, total),
            "total": total,
        })

    leaderboard.sort(key=lambda r: r["on_time"], reverse=True)   # best -> worst
    return leaderboard

def get_stops():
    all_stops = []

    for pair in stops.items():
        stop_id = pair[0]
        stop_name = pair[1]
        id_name = {
            "stop_id": stop_id,
            "name": stop_name,
        }
        all_stops.append(id_name)

    return all_stops

        

def get_stop(stop_id):
    # Both keys are known, so ask for exactly this stop's row (no scan)
    response = table.query(KeyConditionExpression=Key("pk").eq("STOP#" + stop_id) & Key("sk").eq("ALL"))
    rows = response["Items"]

    if not rows:
        return None

    row = rows[0]       # pk + sk match at most one row

    early = int(row["early"])                      # DynamoDB gives Decimal -> int
    on_time = int(row["on_time"])
    late = int(row["late"])
    total = int(row["total"])

    result = {
        "stop_id": stop_id,
        "name": stops.get(stop_id, "Unknown"),
        "on_time": pct(on_time, total),
        "late": pct(late, total),
        "early": pct(early, total),
        "total": total,
    }

    return result

def get_all_months():
    rows = scan_all(Attr("pk").begins_with("MONTH#") & (Attr("sk").eq("ALL") | Attr("sk").eq("RUSH")))

    months = {}     # "2026-10" -> {"month": "2026-10", "all": {...}, "rush": {...}}

    for row in rows:
        sk = row["sk"]
        month = row["pk"].replace("MONTH#", "")        # "MONTH#2026-10" -> "2026-10"

        if month not in months:                        # first row for this month -> start its entry
            months[month] = {"month": month}

        early = int(row["early"])                      # DynamoDB gives Decimal -> int
        on_time = int(row["on_time"])
        late = int(row["late"])
        total = int(row["total"])

        if sk == "ALL":
            months[month]["all"] = {
                "on_time": pct(on_time, total),
                "late": pct(late, total),
                "early": pct(early, total),
                "total": total,
            }

        elif sk == "RUSH":
            months[month]["rush"] = {
                "on_time": pct(on_time, total),
                "late": pct(late, total),
                "early": pct(early, total),
                "total": total,
            }

    return sorted(months.values(), key=lambda m: m["month"])   # oldest month first

def get_route_month(route_id, month):
    # One month, one route: the ROUTE#01 row (all day) + the ROUTE#01#RUSH row (rush hours)
    response = table.query(KeyConditionExpression=Key("pk").eq("MONTH#" + month) & Key("sk").begins_with("ROUTE#" + route_id))
    rows = response["Items"]

    if not rows:
        return None

    overall = None      # None = no row found (null in JSON)
    rush = None

    for row in rows:
        sk = row["sk"]
        early = int(row["early"])                      # DynamoDB gives Decimal -> int
        on_time = int(row["on_time"])
        late = int(row["late"])
        total = int(row["total"])

        if sk == "ROUTE#" + route_id:                  # all day
            overall = {
                "on_time": pct(on_time, total),
                "late": pct(late, total),
                "early": pct(early, total),
                "total": total,
            }

        elif sk == "ROUTE#" + route_id + "#RUSH":      # rush hours only (06-08, 15-17)
            rush = {
                "on_time": pct(on_time, total),
                "late": pct(late, total),
                "early": pct(early, total),
                "total": total,
            }

    if overall is None:                                # only matched some other route (e.g. 1 vs 10)
        return None

    result = {
        "route_id": route_id,
        "name": routes.get(route_id, "Unknown"),
        "month": month,
        "overall": overall,
        "rush": rush,
    }

    return result


def respond(status, body):
    """Wrap data in the format API Gateway expects. its a helper funciton"""
    return {
        "statusCode": status,                              # 200 = OK, 404 = not found
        "headers": {"Access-Control-Allow-Origin": "*"},   # CORS: let the website read it
        "body": json.dumps(body),                          # body must be text, not a dict
    }


# event = the request, built by API Gateway, e.g. for https://.../routes/5828:
# {
#     "resource": "/{proxy+}",
#     "path": "/routes/5828",                   ← the only part I use
#     "httpMethod": "GET",                      ← GET = just reading
#     "headers": {"Host": "abc123.execute-api.ca-central-1.amazonaws.com", ...},
#     "queryStringParameters": None,            ← anything after ? in the URL (none here)
#     "pathParameters": {"proxy": "routes/5828"},
#     "requestContext": {"stage": "prod", ...}, ← info about the request
#     "body": None,                             ← GET requests have no body
# }
#
# context = info about this Lambda run (request id, time left). Not used.
#
# To test on my laptop, a fake event with just the path is enough:
#     lambda_handler({"path": "/routes/5807"}, None)
def lambda_handler(event, context):
    parts = event["path"].strip("/").split("/")    # "/routes/5828" -> ["routes", "5828"]

    # /home -> get_home()
    if len(parts) == 1 and parts[0] == "home":
        result = get_home()
        return respond(200, result)

    # /leaderboard -> get_leaderboard()
    elif len(parts) == 1 and parts[0] == "leaderboard":
        result = get_leaderboard()
        return respond(200, result)

    # /routes/<route_id> -> get_route(route_id)
    elif len(parts) == 2 and parts[0] == "routes":
        route_id = parts[1]
        result = get_route(route_id)
        if result["overall"] is None:                       # no such route
            return respond(404, {"error": "not found"})
        return respond(200, result)

    # /routes/<route_id>/days/<day> -> get_route_day(route_id, day)
    elif len(parts) == 4 and parts[0] == "routes" and parts[2] == "days":
        route_id = parts[1]
        day = parts[3]
        result = get_route_day(route_id, day)
        if result is None:                                  # no data that day
            return respond(404, {"error": "not found"})
        return respond(200, result)

    # /stops/<stop_id> -> get_stop(stop_id)
    elif len(parts) == 2 and parts[0] == "stops":
        stop_id = parts[1]
        result = get_stop(stop_id)
        if result is None:                                  # no such stop
            return respond(404, {"error": "not found"})
        return respond(200, result)
    
    # /stop -> get_stops()
    elif len(parts) == 1 and parts[0] == "stops":
        result = get_stops()
        return respond(200, result)
    
    # /months -> get_all_months
    elif len(parts) == 1 and parts[0] == "months":
        result = get_all_months()
        return respond(200, result)
    
    # /routes/<route_id>/month/<month> -> get_route_month(route_id, month) 
    elif len(parts) == 4 and parts[0] == "routes" and parts[2] == "months":
        route_id = parts[1]
        month = parts[3]
        result = get_route_month(route_id, month)
        if result is None:                                  # no data that day
            return respond(404, {"error": "not found"})
        return respond(200, result)

    return respond(404, {"error": "not found"})             # path didn't match anything
    

if __name__ == "__main__":
    # --- data functions ---
    print(get_route("44"))
    print(get_route_day("44", "2026-10-21"))
    print(get_route_day("44", "2020-01-01"))     # no data -> None
    print(get_home())
    print(get_leaderboard())
    print(get_stop("1001"))
    print(get_stop("0"))                         # not a stop -> None
    print(len(get_stops()))                      # ~2,380 stops
    print(get_stops()[:3])                       # first 3: [{"stop_id": ..., "name": ...}, ...]

    # --- lambda_handler (fake API Gateway events) ---
    print(lambda_handler({"path": "/home"}, None))
    print(lambda_handler({"path": "/leaderboard"}, None))
    print(lambda_handler({"path": "/routes/44"}, None))
    print(lambda_handler({"path": "/routes/44/days/2026-10-21"}, None))
    print(lambda_handler({"path": "/stops/1001"}, None))       # real stop id
    print(lambda_handler({"path": "/stops/0"}, None))          # → 404
    print(lambda_handler({"path": "/stops"}, None)["statusCode"])   # → 200 (just the code; the body is huge)
    print(lambda_handler({"path": "/banana"}, None))           # → 404
    print(lambda_handler({"path": "/months"}, None))
    print(lambda_handler({"path": "/routes/01/months/2026-12"}, None))   # → 200
    print(lambda_handler({"path": "/routes/01/months/2020-01"}, None))   # → 404
    
    months = get_all_months()
    print(len(months))                           # 4 (Oct, Nov, Dec, Jan)
    print([m["month"] for m in months])          # ['2026-10', '2026-11', '2026-12', '2027-01'] (oldest first)
    print(months[0])                             # October: {"month": "2026-10", "all": {...}, "rush": {...}}
    print(get_route_month("01", "2026-12"))      # 01 KING in December: overall + rush
    print(get_route_month("01", "2020-01"))      # no data -> None