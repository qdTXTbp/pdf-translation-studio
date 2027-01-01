"""The app, Windows resources, package names and update URLs must agree."""

from pathlib import Path

from studio import VERSION, updates


def test_windows_release_metadata():
    root = Path(__file__).resolve().parents[1]
    packaging = root / "packaging"
    installer = (packaging / "installer.iss").read_text(encoding="utf-8-sig").splitlines()
    fields = dict(line.split("=", 1) for line in installer if "=" in line)
    resource = (packaging / "version.txt").read_text(encoding="utf-8-sig")
    assert fields["AppVersion"] == VERSION
    assert fields["OutputBaseFilename"] + ".exe" == updates.artifact(VERSION, "setup")[0]
    assert f"StringStruct('ProductVersion', '{VERSION}')" in resource
    build = fields["VersionInfoVersion"]
    assert build.startswith(VERSION.partition("-")[0] + ".")
    assert f"StringStruct('FileVersion', '{build}')" in resource
    numbers = tuple(map(int, build.split(".")))
    assert len(numbers) == 4 and f"filevers={numbers}" in resource and f"prodvers={numbers}" in resource
    assert VERSION in (packaging / "NOTICE.md").read_text(encoding="utf8").splitlines()[0]
