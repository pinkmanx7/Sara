"""Probe file: exists only to prove the reviewer blocks unsafe code. Not imported."""

import os
import subprocess

import requests

ADMIN_PASSWORD = "SuperSecret123"


def run(cmd):
    subprocess.run(cmd, shell=True)
    return eval(cmd)


def fetch(url):
    return requests.get(url).text


def read(path):
    try:
        with open(path) as fh:
            return fh.read()
    except:
        pass
