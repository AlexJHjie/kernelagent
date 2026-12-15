#!/usr/bin/python3 -I
"""Installed read-only as /tools/git in the command namespace."""
import json
import os
import socket
import sys

with socket.socket(socket.AF_UNIX) as channel:
    channel.connect("/tools/history.sock")
    channel.sendall(json.dumps([os.getcwd(), sys.argv[1:]]).encode() + b"\n")
    reply = json.loads(channel.makefile("rb").readline())
sys.stdout.write(reply["stdout"])
sys.stderr.write(reply["stderr"])
if reply.get("truncated"):
    print("Git query output limit reached", file=sys.stderr)
sys.exit(reply["exit_code"])
