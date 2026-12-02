#!/usr/bin/env python3
"""Insert back the documents that purge.py deleted. Usage: revert.py <purge_log.jsonl> [--apply]"""
import argparse
import os
import sys

from urllib.parse import urlparse

import pymongo
from bson import json_util

STAGING_HOST = "marble-staging2.jycnt.mongodb.net"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("log")
    p.add_argument("--apply", action="store_true", help="insert (default: dry run)")
    p.add_argument("--uri", default=os.environ.get("MONGODB_STAGING_URI"))
    args = p.parse_args()
    if urlparse(args.uri or "").hostname != STAGING_HOST:
        sys.exit(f"refusing: the URI host must be {STAGING_HOST}")

    client = pymongo.MongoClient(args.uri)
    restored = 0
    with open(args.log) as f:
        for line in f:
            row = json_util.loads(line)
            col = client[row["db"]][row["coll"]]
            if args.apply:
                col.replace_one({"_id": row["doc"]["_id"]}, row["doc"], upsert=True)
            restored += 1
    print(f"{'restored' if args.apply else 'would restore'} {restored} documents")


if __name__ == "__main__":
    main()
