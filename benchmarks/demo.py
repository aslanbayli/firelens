"""Capture an offline retrieval example on FireLens v1. Only a temporary copy is edited."""

import argparse
import io
import json
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

from benchmarks.fixtures.repository import git

BASE = "7a8b1dbceffb334048be85f92c2359bd67693079"
TARGET = "SQLiteIndexStore._ensure_column"
FIRST = [
    "context",
    "--symbol",
    TARGET,
    "--task",
    "refactor",
    "--include",
    "definition,callers,tests",
    "--budget",
    "800",
    "--json",
]
DURATIONS = [7, 10, 9]


def materialize(root):
    """Use only public Python files from the specified commit, without importing them."""
    archive = subprocess.check_output(["git", "archive", BASE, "app", "tests"])
    root.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        for info in tar:
            name = Path(info.name)
            if (
                not info.isfile()
                or name.suffix != ".py"
                or name.is_absolute()
                or ".." in name.parts
            ):
                continue
            target = root / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(tar.extractfile(info).read())
    git(root, "init", "-q", "-b", "main")
    path = root / "app/storage/database.py"
    git(root, "add", "--", "app", "tests")
    original = path.read_text()
    updated = original.replace(
        'row["name"] for row in connection.execute(f"PRAGMA table_info({table})")',
        'row["name"].lower() for row in connection.execute(f"PRAGMA table_info({table})")',
        1,
    )
    updated = updated.replace(
        "if column not in columns:", "if column.lower() not in columns:", 1
    )
    if updated == original:
        raise ValueError("The demo requires the pinned revision")
    path.write_text(updated)
    return git(
        root,
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--",
        "app/storage/database.py",
    )


def capture(executable):
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        root = home / "project"
        diff = materialize(root)
        env = {
            "HOME": str(home),
            "PATH": os.defpath,
            "FIRELENS_DATA_DIR": str(home / "data"),
        }

        def cli(args):
            proc = subprocess.run(
                [executable, *args],
                cwd=root,
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=90,
            )
            return json.loads(proc.stdout)

        result = cli(FIRST)
        items = result["items"]
        definition, caller, test = (
            next(i for i in items if i["group"] == group)
            for group in ("definition", "caller", "test")
        )
        followup = [
            "context",
            "--ref",
            test["ref"],
            "--detail",
            "implementation",
            "--budget",
            "800",
            "--json",
        ]
        expanded = cli(followup)
        body = expanded["items"][0]["source"]
        if (
            len(test["via"]) != 3
            or "store.initialize()" not in body
            or "_ensure_column" in body
            or test["confidence"] != "inferred"
            or test["via"][1] != caller["name"]
            or test["via"][-1] != definition["name"]
            or expanded["items"][0]["detail"] != "implementation"
        ):
            raise ValueError(
                "The real result did not contain the expected indirect test"
            )
        location, line = caller["site"].rsplit(":", 1)
        if (
            "_ensure_column"
            not in (root / location).read_text().splitlines()[int(line) - 1]
        ):
            raise ValueError("Missing real caller at the cited line")
        return diff, result, expanded


def screens(diff, result, expanded):
    # Present selected fields from the actual CLI JSON. Replace the opaque
    # reference in the command with a local shell variable for legibility.
    items = result["items"]
    primary, caller, test = (
        next(i for i in items if i["group"] == group)
        for group in ("definition", "caller", "test")
    )
    changes = [("command", "$ git diff -- app/storage/database.py"), ("normal", "")]
    for line in diff.splitlines():
        style = "normal"
        if line.startswith("-"):
            style = "removed"
        elif line.startswith("+"):
            style = "added"
        elif line.startswith(("@@", "index ", "diff ")):
            style = "dim"
        changes.append((style, line))
    trail = [
        ("command", "$ firelens " + " ".join(FIRST[:5]) + " \\"),
        ("command", "    " + " ".join(FIRST[5:])),
        ("normal", ""),
        ("accent", "Definition   " + primary["location"]),
        *(("normal", line) for line in primary["source"].splitlines()),
        ("normal", ""),
        ("accent", "Caller       " + caller["site"] + "   ·   " + caller["confidence"]),
        ("normal", "             " + caller["name"]),
        ("normal", ""),
        ("accent", "Test         " + test["location"] + "   ·   " + test["confidence"]),
    ]
    for i, name in enumerate(test["via"]):
        trail.append(
            (
                "normal",
                ("             " if i == 0 else "             → ")
                + name.rsplit(".", 1)[-1],
            )
        )
    trail.extend(
        [
            ("normal", ""),
            (
                "dim",
                "First item per group, with the test reference saved as $test_ref.",
            ),
        ]
    )
    body = expanded["items"][0]
    opened = [
        (
            "command",
            '$ firelens context --ref "$test_ref" --detail implementation --budget 800 --json',
        ),
        ("accent", body["range"]),
        ("normal", ""),
    ]
    for line in body["source"].splitlines():
        opened.append(("added" if "store.initialize()" in line else "normal", line))
    return [
        ("Review a change to SQLite column detection", changes),
        ("Trace the caller and an indirect test", trail),
        ("Open the test and check the call", opened),
    ]


def cast(pages):
    color = {
        "normal": "0",
        "command": "1;37",
        "added": "32",
        "removed": "31",
        "accent": "36",
        "dim": "90",
    }
    rows = [
        {
            "version": 2,
            "width": 112,
            "height": 36,
            "title": "FireLens | SQLite migration",
            "duration": sum(DURATIONS),
        }
    ]
    time = 0
    for (title, lines), delay in zip(pages, DURATIONS, strict=True):
        frame = "\x1b[2J\x1b[H\x1b[1;36m" + title + "\x1b[0m\r\n\r\n"
        frame += "\r\n".join(
            f"\x1b[{color[style]}m{text}\x1b[0m" for style, text in lines
        )
        rows.append([time, "o", frame])
        time += delay
    rows.append([time, "o", "\x1b[0m"])
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def render(pages, output, font_path):
    # Optional benchmark-only renderer. No font or rendering dependency ships with the runtime.
    from PIL import Image, ImageDraw, ImageFont

    colors = {
        "command": "#FFFFFF",
        "normal": "#C9D5DE",
        "added": "#80E4AE",
        "removed": "#FFA79D",
        "accent": "#8FD6F7",
        "dim": "#8EA8BA",
    }
    mono = ImageFont.truetype(str(font_path), 18)
    title_font = ImageFont.truetype(str(font_path), 23)
    small = ImageFont.truetype(str(font_path), 16)
    width = 1160
    frames = []
    for n, (title, lines) in enumerate(pages, 1):
        canvas = Image.new("RGB", (width, 818), "#0B151F")
        draw = ImageDraw.Draw(canvas)
        draw.rectangle((0, 0, width, 82), fill="#122535")
        draw.text(
            (30, 12), f"FIRELENS     /     0{n}   OF   03", font=small, fill="#82E3BB"
        )
        draw.text((29, 38), title, font=title_font, fill="#F5FAFD")
        draw.text(
            (width - 30, 38), "7a8b1db", font=mono, fill=colors["dim"], anchor="ra"
        )
        spacing = min(26, 664 // len(lines))
        y = 107 + max(0, (664 - len(lines) * spacing) // 4)
        for style, text in lines:
            if draw.textlength(text, font=mono) > width - 60:
                raise ValueError("Line is too long for the recording")
            if style in ("added", "removed"):
                draw.rectangle(
                    (22, y - 1, width - 22, y + spacing - 2),
                    fill="#10312B" if style == "added" else "#321E25",
                )
            draw.text((30, y), text, font=mono, fill=colors[style])
            y += spacing
        draw.text(
            (30, 777),
            "Local retrieval   ·   Selected CLI output   ·   No model requests",
            font=small,
            fill=colors["dim"],
        )
        draw.rectangle((0, 813, n * width // 3, 817), fill="#82E3BB")
        frames.append(canvas)
    frames[0].save(
        output,
        save_all=True,
        append_images=frames[1:],
        duration=[t * 1000 for t in DURATIONS],
        loop=0,
        disposal=2,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firelens", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--font",
        type=Path,
        help="Also render the captured frames as GIF with Pillow and a local monospace font",
    )
    args = parser.parse_args()
    pages = screens(*capture(args.firelens.resolve()))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "migration.cast").write_text(cast(pages), encoding="utf-8")
    if args.font:
        render(pages, args.output / "migration.gif", args.font)


if __name__ == "__main__":
    main()
