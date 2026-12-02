#!/usr/bin/env python3
"""Unset the installment addons that installment_addon_backfill.py wrote."""

import argparse
import json
import os
import sys

from bson import ObjectId
from pymongo import MongoClient

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("revert_file")
parser.add_argument("--apply", action="store_true")
args = parser.parse_args()

uri = os.environ.get("MONGODB_PRODUCTION_URI")
if not uri:
    sys.exit("Set MONGODB_PRODUCTION_URI (prod Mongo needs the VPN).")

coll = MongoClient(uri).get_database("catalog").get_collection("servicescatalog")
entries = json.load(open(args.revert_file))["unset"]
print(f"{len(entries)} field(s) to unset")
if not args.apply:
    sys.exit("Dry run. Pass --apply to write.")
for entry in entries:
    coll.update_one({"_id": ObjectId(entry["_id"])}, {"$unset": {entry["field"]: ""}})
print(f"Unset {len(entries)} field(s).")
