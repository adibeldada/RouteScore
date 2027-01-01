"""
backfill.py

Rebuilds the DynamoDB stats table from every saved arrivals/ file in S3.

Counts everything in memory first, then SETs each row to its exact total,
so it's safe to rerun (no double counting). Uses aggregate from src/stats.py.
Route rows are keyed by route NUMBER ("ROUTE#01"), looked up from static/routes.txt,
so every id a route has had (5828, 5933, ...) lands in one row.
Only runs between :10 and :55 so it never overlaps the hourly Lambda.

Run from my laptop: python backfill.py
"""


import csv                                     # read static/routes.txt
import gzip                                    # unzip each arrivals file
import io                                      # treat text like a file (for csv)
import json                                    # turn each line into a dict
import time                                    # time how long the rebuild takes
from concurrent.futures import ThreadPoolExecutor   # read + write many files/rows at once
from datetime import datetime                  # safety check on the time

import boto3                                   # talk to S3 + DynamoDB
from src.stats import aggregate                # count arrivals into scoreboard rows

BUCKET = "routescorestack-rawfeedbucket504cf208-nsj9oprvyysm"
TABLE_NAME = "RouteScoreStack-StatsTableV4F98C2DF2-1RSS6MT4DD9HD"

s3 = boto3.client("s3")
dynamodb = boto3.client("dynamodb")            # ONE client shared by all threads (clients are thread-safe)


def list_arrival_files():
    """Return the names of EVERY arrivals file, oldest first.

    One list_objects_v2 call returns at most 1,000 files, so use a paginator:
    it keeps asking S3 for the next page (continuation token) until there are none left.
    Returns e.g. ["arrivals/2026/10/15/18.jsonl.gz", ..., "arrivals/2027/01/01/18.jsonl.gz"]
    """
    paginator = s3.get_paginator("list_objects_v2")

    keys = []
    for page in paginator.paginate(Bucket=BUCKET, Prefix="arrivals/"):   # one page = up to 1,000 files
        for item in page.get("Contents", []):  # each item = one file's info
            keys.append(item["Key"])           # just its name

    keys.sort()                                # oldest first (names are time-based)
    return keys


def load_route_numbers():
    """Read static/routes.txt from S3 and return {route_id: route_short_name}, e.g. {"5933": "01"}."""
    obj = s3.get_object(Bucket=BUCKET, Key="static/routes.txt")
    text = obj["Body"].read().decode("utf-8")

    numbers = {}
    for row in csv.DictReader(io.StringIO(text)):   # one row per route id
        numbers[row["route_id"]] = row["route_short_name"]
    return numbers


def read_arrivals(key):
    """Download one arrivals file and return its arrivals (list of dicts, one per arrival)."""
    obj = s3.get_object(Bucket=BUCKET, Key=key)   # {"Body": <StreamingBody>, "ContentLength": ..., ...}

    data = obj["Body"].read()            # the file's bytes, still gzipped
    unzipped = gzip.decompress(data)     # real bytes
    text = unzipped.decode("utf-8")      # bytes -> string
    lines = text.split("\n")             # one string per arrival

    arrivals = []
    for line in lines:
        if not line:                     # empty file (3-4am) or blank line
            continue
        arrivals.append(json.loads(line))   # one JSON line -> one dict
    return arrivals


def merge(all_totals, totals):
    """Add one hour's totals into the grand totals (both: (pk, sk) -> {early, on_time, late, total})."""
    for key, counts in totals.items():
        if key not in all_totals:                       # first time seeing this row
            all_totals[key] = {"early": 0, "on_time": 0, "late": 0, "total": 0}
        for field in ["early", "on_time", "late", "total"]:
            all_totals[key][field] += counts[field]     # add this hour's numbers on top


def set_row(item):
    """Write ONE row's final totals. SET overwrites, so rerunning is safe (no double counting)."""
    (pk, sk), counts = item
    # The low-level client needs types: "S" = string, "N" = number (sent as text)
    dynamodb.update_item(
        TableName=TABLE_NAME,
        Key={"pk": {"S": pk}, "sk": {"S": sk}},
        UpdateExpression="SET early = :e, on_time = :o, late = :l, #t = :t",
        ExpressionAttributeNames={"#t": "total"},       # "total" is a reserved word
        ExpressionAttributeValues={
            ":e": {"N": str(counts["early"])},
            ":o": {"N": str(counts["on_time"])},
            ":l": {"N": str(counts["late"])},
            ":t": {"N": str(counts["total"])},
        },
    )


def rebuild():
    """Recount every arrivals file from scratch, then write the correct totals to the table."""
    if not TABLE_NAME:
        print("Set TABLE_NAME to the new table's name first.")
        return

    # Safety: the hourly Lambda writes around :05. Don't overlap with it.
    minute = datetime.now().minute
    if minute < 10 or minute > 55:
        print(f"It's :{minute:02d} - run between :10 and :55 so the hourly Lambda doesn't overlap.")
        return

    start = time.time()

    keys = list_arrival_files()
    print(f"{len(keys)} files: {keys[0]} -> {keys[-1]}")

    route_numbers = load_route_numbers()           # built once, used for every file
    print(f"{len(route_numbers)} route ids -> numbers\n")

    # Step 1 + 2: download each file and count it right away, 16 files at a time.
    # Each file is counted as soon as it's downloaded and then thrown away, so only the
    # small counts stay in memory (not ~20M arrivals at once).
    def count_file(key):
        arrivals = read_arrivals(key)
        return aggregate(arrivals, route_numbers), len(arrivals)

    all_totals = {}
    total_arrivals = 0
    with ThreadPoolExecutor(max_workers=16) as pool:
        for totals, n in pool.map(count_file, keys):    # nothing written to DynamoDB yet
            merge(all_totals, totals)
            total_arrivals += n
    print(f"Read and counted {len(keys)} files in {time.time() - start:.0f}s")

    print(f"Counted {total_arrivals} arrivals into {len(all_totals)} rows. Writing...")

    # Step 3: write each row once, 16 at a time
    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(set_row, all_totals.items()))     # list() waits for all, and re-raises any error

    print(f"Done: {len(keys)} files, {total_arrivals} arrivals, {len(all_totals)} rows written "
          f"in {time.time() - start:.0f}s")

    # Safety check: did it finish before the next hourly run?
    if datetime.now().minute < 10 and datetime.now().minute >= 5:
        print("WARNING: finished after :05 - the hourly run may have overlapped. Rerun between :10 and :55.")


if __name__ == "__main__":
    rebuild()