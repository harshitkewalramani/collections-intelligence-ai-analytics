"""Set up a portable Neo4j test instance under the ignored project cache (.cache/neo4j).

Downloads official Community 5.26 LTS and Temurin Java 21 archives with checksum
verification. Changes no global PATH, services or system installation. Credentials
and runtime data remain in ignored local directories. Windows only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collections_ai import config  # noqa: E402


def download(client: httpx.Client, url: str, path: Path, checksum: str) -> None:
    if not path.exists():
        with client.stream("GET", url) as response:
            response.raise_for_status()
            with path.open("wb") as handle:
                for part in response.iter_bytes():
                    handle.write(part)
    if hashlib.sha256(path.read_bytes()).hexdigest() != checksum.lower():
        raise ValueError(f"Archive checksum mismatch at {path}. Inspect before retrying.")


def main() -> None:
    cache = config.CACHE_DIR / "neo4j"
    cache.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=True, timeout=120) as client:
        url = "https://dist.neo4j.org/neo4j-community-5.26.35-windows.zip"
        response = client.get(url + ".sha256")
        response.raise_for_status()
        checksum = re.search(r"\b[a-fA-F0-9]{64}\b", response.text)
        if checksum is None:
            raise ValueError("Official Neo4j checksum unavailable")
        archive = cache / "neo4j.zip"
        download(client, url, archive, checksum.group())
        response = client.get("https://api.adoptium.net/v3/assets/latest/21/hotspot",
                              params={"architecture": "x64", "image_type": "jre", "os": "windows"})
        response.raise_for_status()
        package = response.json()[0]["binary"]["package"]
        java_archive = cache / package["name"]
        download(client, package["link"], java_archive, package["checksum"])
    home = cache / "neo4j-community-5.26.35"
    if not home.exists():
        with zipfile.ZipFile(archive) as zipped:
            zipped.extractall(cache)
    java_homes = list(cache.glob("jdk-*-jre"))
    if not java_homes:
        with zipfile.ZipFile(java_archive) as zipped:
            zipped.extractall(cache)
        java_homes = list(cache.glob("jdk-*-jre"))
    java_home = java_homes[0]
    env = dict(os.environ, JAVA_HOME=str(java_home), NEO4J_HOME=str(home))
    env["PATH"] = str(java_home / "bin") + os.pathsep + env.get("PATH", "")
    settings = {"server.default_listen_address": "127.0.0.1", "server.memory.heap.initial_size": "256m",
                "server.memory.heap.max_size": "512m", "server.memory.pagecache.size": "256m",
                "server.bolt.listen_address": "127.0.0.1:17687", "server.http.listen_address": "127.0.0.1:17474",
                "server.bolt.advertised_address": "127.0.0.1:17687", "server.http.advertised_address": "127.0.0.1:17474",
                "dbms.usage_report.enabled": "false"}
    conf = home / "conf/neo4j.conf"
    text = conf.read_text(encoding="utf-8")
    for key, value in settings.items():
        pattern = rf"(?m)^{re.escape(key)}=.*$"
        if re.search(pattern, text):
            text = re.sub(pattern, key + "=" + value, text)
        else:
            text += "\n" + key + "=" + value
    conf.write_text(text, encoding="utf-8")
    credentials = config.REPO_DIR / ".local/neo4j_runtime.json"
    if not credentials.exists():
        password = secrets.token_hex(20)
        subprocess.run(["cmd.exe", "/c", str(home / "bin/neo4j-admin.bat"), "dbms", "set-initial-password", password],
                       env=env, check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        credentials.parent.mkdir(exist_ok=True)
        credentials.write_text(json.dumps({"uri": "bolt://127.0.0.1:17687", "user": "neo4j", "password": password}), encoding="utf-8")
    with socket.socket() as probe:
        running = probe.connect_ex(("127.0.0.1", 17687)) == 0
    if not running:
        with (cache / "console.log").open("ab") as log:
            process = subprocess.Popen(["cmd.exe", "/c", str(home / "bin/neo4j.bat"), "console"],
                                       env=env, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        (cache / "launcher.pid").write_text(str(process.pid))
    for _ in range(60):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", 17687)) == 0:
                print("Portable Neo4j available on loopback. Credentials are in .local/neo4j_runtime.json")
                return
        time.sleep(1)
    raise SystemExit("Neo4j startup pending or failed. Inspect .cache/neo4j/console.log")


if __name__ == "__main__":
    main()
