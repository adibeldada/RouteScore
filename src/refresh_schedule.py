"""
refresh_schedule.py

Refresh Lambda: runs once a day.
Downloads the city's latest GTFS schedule, merges routes.txt and stops.txt
with the copies in S3 (keeps old IDs the city dropped), and saves them back
to static/ only if something changed.
"""

import csv
import io
import os
import zipfile

import boto3
import requests

GTFS_URL = "https://opendata.hamilton.ca/GTFS-Static/google_transit.zip"
BUCKET = os.environ.get("BUCKET_NAME")
s3 = boto3.client("s3")

def download_schedule():
    """Download the city's GTFS zip and return {"routes.txt": text, "stops.txt": text}."""
    response = requests.get(GTFS_URL, timeout=30)               # download the zip
    response.raise_for_status()                                  # stop if the site errored
    zip_file = zipfile.ZipFile(io.BytesIO(response.content))     # open the zip in memory

    routes_text = zip_file.read("routes.txt").decode("utf-8-sig")
    stops_text = zip_file.read("stops.txt").decode("utf-8-sig")
    return {"routes.txt": routes_text, "stops.txt": stops_text}
    
def merge(old_text, new_text, id_col):
    """Every row from new_text, plus old rows whose id isn't in new_text. Returns CSV text."""
    # --- new file: keep all of it ---
    new_reader = csv.DictReader(io.StringIO(new_text))   # read the new CSV text like a file
    cols = new_reader.fieldnames                          # column names, in the new file's order
    new_rows = list(new_reader)                           # every new row (a reader can only be read once)

    new_ids = set()                                       # every id in the new file
    for row in new_rows:
        new_ids.add(row[id_col])

    # --- old file: add back any id the new file dropped ---
    old_reader = csv.DictReader(io.StringIO(old_text))
    for row in old_reader:
        if row[id_col] not in new_ids:                          # the new file dropped this id
            new_rows.append({c: row.get(c, "") for c in cols})  # keep it, in the new column order

    # --- write it all back out as CSV text ---
    out = io.StringIO()                                   # empty in-memory "file"
    writer = csv.DictWriter(out, fieldnames=cols)
    writer.writeheader()                                  # first line: column names
    writer.writerows(new_rows)                            # new rows + old ones kept
    return out.getvalue()                                 # the finished CSV as one string

def lambda_handler(event, context):
    """Download the schedule, merge each file with S3's copy, save only if it changed."""
    new_files = download_schedule()                              # {"routes.txt": ..., "stops.txt": ...}

    for filename, id_col in [("routes.txt", "route_id"), ("stops.txt", "stop_id")]:
        new_text = new_files[filename]                           # this file's new text
        key = "static/" + filename                               # where it lives in S3, e.g. static/routes.txt

        # read the current copy from S3 (the "old" file)
        obj = s3.get_object(Bucket=BUCKET, Key=key)
        old_text = obj["Body"].read().decode("utf-8")

        # new rows + any old ids the city dropped
        merged = merge(old_text, new_text, id_col)

        if merged == old_text:                                   # nothing new since last time
            print(f"{key}: no change")
            continue                                             # skip the write, go to the next file

        s3.put_object(Bucket=BUCKET, Key=key, Body=merged.encode("utf-8"))
        print(f"{key}: updated ({merged.count(chr(10)) - 1} rows)")   # chr(10) = newline, minus the header