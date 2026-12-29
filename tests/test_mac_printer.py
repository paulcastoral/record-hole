"""Printing on a Mac, with the real script talking to a real server and stand-ins for the Mac's own commands."""
import os
import subprocess
import threading
import time

import pytest
import uvicorn

from test_e2e import c  # noqa: F401 (sets up the temp database first)
from app import db, labels, printers
from app.main import app

FAKES = {
    "uname": "echo Darwin", "id": "echo 501", "scutil": 'echo "Paul\'s Mac & co"',
    "lpinfo": '[ -e "$F/off" ] || echo "direct usb://Zebra%20Technologies/ZTC%20GX420d?serial=1"; echo "network http"',
    "lpstat": 'case $1 in -v) [ -e "$F/added" ] && echo "device for Zebra_Labels: usb://Zebra%20Technologies/ZTC%20GX420d?serial=1";; -o) [ -e "$F/stuck" ] && echo "Zebra_Labels-7 paul 1024";; esac; true',
    "lpadmin": 'touch "$F/added"', "cupsenable": "", "cupsaccept": "", "cancel": 'echo "$1" > "$F/canceled"', "sleep": "/bin/sleep 0.05",
    "lp": 'for x; do :; done; cp "$x" "$F/printed"; echo "$@" > "$F/lpargs"; echo "request id is Zebra_Labels-7 (1 file(s))"',
    "launchctl": 'case $1 in bootstrap) nohup /bin/bash "$HOME/Library/Application Support/Record Hole Printer/print.sh" run >/dev/null 2>&1 & echo $! > "$F/pid";; bootout) [ -e "$F/pid" ] && kill $(cat "$F/pid"); rm -f "$F/pid";; esac; true',
}


@pytest.fixture
def mac(tmp_path, monkeypatch):
    monkeypatch.setattr(printers, "ASK", 1)
    monkeypatch.setattr(printers, "GONE", 2)
    printers.MACS.clear()
    bin_, f = tmp_path / "bin", tmp_path / "f"
    bin_.mkdir()
    f.mkdir()
    for name, body in FAKES.items():
        (bin_ / name).write_text(f'#!/bin/bash\nF="{f}"\n{body}\n')
        (bin_ / name).chmod(0o755)
    srv = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.02)
    url = f"http://127.0.0.1:{srv.servers[0].sockets[0].getsockname()[1]}"
    # the script pins its own PATH, so put the stand-ins in front of it
    monkeypatch.setattr(printers, "SCRIPT", str(tmp_path / "s.sh"))
    real = os.path.join(os.path.dirname(printers.__file__), "helper", "record_hole_printer.sh")
    (tmp_path / "s.sh").write_text(open(real).read().replace('PATH="/usr/bin', f'PATH="{bin_}:/usr/bin'))
    env = {**os.environ, "HOME": str(tmp_path / "home"), "no_proxy": "*"}
    (tmp_path / "home").mkdir()

    def sh(*args):
        return subprocess.run(["bash", "-c", f"curl -fsS {url}/api/printer/setup | bash -s {' '.join(args)}"], env=env, capture_output=True, text=True, timeout=60)
    yield sh, f, tmp_path / "home"
    sh("remove")
    srv.should_exit = True


def test_set_up_print_and_remove(mac):
    sh, f, home = mac
    (f / "off").touch()
    r = sh()
    assert r.returncode == 1 and "No Zebra found" in r.stdout and not (home / "Library").exists()
    (f / "off").unlink()
    r = sh()
    assert r.returncode == 0 and "Ready." in r.stdout, r.stdout + r.stderr
    on = c.get("/api/printers").json()
    assert on == [{"id": on[0]["id"], "name": "Paul's Mac & co", "on": True}]
    at = on[0]["id"]

    uid = db.x("INSERT INTO users(name, username, token) VALUES('Mac', 'mac', 'x')")
    c.put(f"/api/users/{uid}/label-cfg", json={"w": 4, "h": 2, "printer": at})
    r = c.post(f"/api/users/{uid}/release/1003/label/print", json={"w": 4, "h": 2, "printer": at, "copies": 2})
    assert r.status_code == 200, r.text
    assert (f / "printed").read_bytes() == labels.zpl(labels.for_printer(labels.render(c.get(f"/api/users/{uid}/release/1003").json(), 4, 2)), 2)
    assert "-o raw" in (f / "lpargs").read_text()
    assert c.post("/api/printer/line-up", json={"w": 4, "h": 2, "printer": at}).status_code == 200
    assert b"^PW812^LL406" in (f / "printed").read_bytes() and b"~JC" in (f / "printed").read_bytes()

    (f / "stuck").touch()                                   # switched off: say so, and don't print it later
    r = c.post("/api/printer/line-up", json={"w": 4, "h": 2, "printer": at})
    assert r.status_code == 400 and "isn't taking the label" in r.json()["detail"] and "-7" in (f / "canceled").read_text()
    (f / "stuck").unlink()
    assert sh().returncode == 0, "running it again is fine"
    assert "Removed" in sh("remove").stdout
    assert not (home / "Library/LaunchAgents/com.recordhole.printer.plist").exists()
    time.sleep(3.5)
    t = time.time()
    r = c.post("/api/printer/line-up", json={"w": 4, "h": 2, "printer": at})
    assert r.status_code == 400 and "isn't answering" in r.json()["detail"] and time.time() - t < 1
    c.delete(f"/api/users/{uid}")


def test_a_label_nobody_takes_is_dropped(monkeypatch):
    monkeypatch.setattr(printers, "ANSWER", 0.2)
    m = printers.MACS["asleep"] = printers.Mac()
    m.seen = time.time()
    with pytest.raises(labels.LabelError, match="didn't answer"):
        printers.submit("mac:asleep", b"x")
    assert not m.waiting
    printers.MACS.clear()


def test_the_address_in_the_script_is_checked():
    assert c.get("/api/printer/setup", headers={"host": 'x";rm -rf ~;"'}).status_code == 400
    assert 'SERVER="http://192.168.8.215:8077"' in c.get("/api/printer/setup", headers={"host": "192.168.8.215:8077"}).text


def test_line_up_turns_with_the_label():
    assert b"^PW203^LL812" in labels.line_up(4, 1, True) and b"^PW609^LL1218" in labels.line_up(6, 3)
