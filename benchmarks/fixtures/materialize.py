"""Write one initial fixture tree. No shell, Git, network or repository execution."""
import argparse
import json
from pathlib import Path


def render(value):
    if isinstance(value, str):
        return value
    if value != {"generator": "python_methods", "class": "Big", "count": 800}:
        raise ValueError("Unrecognized generated fixture")
    return "class Big:\n" + "".join(
        f"    def method_{i}(self):\n        return {i}\n" for i in range(800)
    )


def main():
    data = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", choices=sorted(data["fixtures"]))
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    root = args.new_directory.expanduser().absolute()
    files = data["fixtures"][args.fixture]
    for name in files:
        path = Path(name)
        if not path.parts or path.is_absolute() or path.drive or ".." in path.parts or "\\" in name:
            parser.error("Fixture paths must be relative and contained")
    root.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8", newline="") as out:
            out.write(render(value))
    print(f"Created {len(files)} files in {root}")


if __name__ == "__main__":
    main()
