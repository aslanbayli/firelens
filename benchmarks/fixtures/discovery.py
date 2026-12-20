"""Small mixed-language distractors and assertions for evidence-level retrieval."""

from pathlib import Path


def create(root: Path) -> Path:
    files = {
        "billing/quotes.py": (
            "from .config import Policy\n"
            "from .helpers import unused_helper\n\n"
            "def estimate(amount):\n"
            "    return payout_round_amount(amount, Policy.payout_round_step)\n\n"
            + "padding = None\n"
            * 50
            + "def payout_round_amount(amount, step):\n"
            "    units = (amount + step // 2) // step\n"
            "    return units * step\n"
        ),
        "billing/config.py": "class Policy:\n    payout_round_step: int = 25\n",
        "billing/helpers.py": "def unused_helper(): return False\n",
        "billing/ingest.py": (
            "def receive(record):\n"
            "    trace_label = record.name\n"
            "    trace_label_backup = record.id\n"
            "    return {'trace_label': trace_label}\n"
        ),
        "tests/test_billing.py": (
            "import pytest\nfrom billing.quotes import estimate\n\n"
            "@pytest.mark.parametrize('amount, expected', [\n"
            "    (12, 0), (13, 25), (38, 50),\n"
            "])\n"
            "def test_payout_threshold(amount, expected):\n"
            + "    # Set up unrelated data.\n" * 18
            + "    actual = estimate(amount)\n"
            + "    # Additional checks occur here.\n" * 9
            + "    assert actual == expected\n"
        ),
        "docs/guide.md": (
            "# Payout rounding\n"
            "Open Admin settings to change payout rounding without a restart.\n"
        ),
        "ui/controls.ts": "export const hint = 'Rounding corners on the graph';\n",
        "ui/words.ts": "export function walletBalanceCents(n: number) { return n * 100 }\n",
        "other/identity.py": "def lookup_profile(key): return key\n",
        "other/accounts.py": "def lookup_profile(key): return str(key)\n",
    }
    for i in range(30):
        files[f"design/{i}.md"] = "# Migration proposal\nRounding for billing charts.\n"
    for name, contents in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
    return root


# Grade visible source and relationships, never just a path.
CASES = {
    "discovery": (
        {
            "query": "payout rounding billing",
            "task": "understand",
            "detail": "implementation",
        },
        ["return units * step", "caller billing/quotes.py:5", "test_payout_threshold"],
        ["ui/controls.ts", "Migration proposal"],
    ),
    "question": (
        {"query": "How are payouts rounded in billing?", "task": "understand"},
        ["units = (amount + step // 2)", "payout_round_step: int = 25"],
        ["unused_helper", "Rounding corners"],
    ),
    "exact": (
        {"symbol": "payout_round_amount", "task": "understand"},
        ["return units * step", "estimate", "(13, 25)", "assert actual == expected"],
        ["unused_helper"],
    ),
    "camel": (
        {"query": "wallet balance cents", "task": "understand"},
        ["walletBalanceCents", "return n * 100"],
        [],
    ),
    "docs": (
        {"query": "payout rounding admin settings", "task": "understand"},
        ["without a restart"],
        ["Rounding corners"],
    ),
    "occurrences": (
        {"query": "trace_label", "detail": "location"},
        ["billing/ingest.py:2,4"],
        ["trace_label_backup", "ui/"],
    ),
    "absent": (
        {"query": "missing_trace_label"},
        ["no_match"],
        ["ingest.py"],
    ),
    "ambiguity": (
        {"query": "lookup profile", "task": "understand"},
        ["other/identity.py", "other/accounts.py"],
        ["caller ", "callee "],
    ),
}
