"""키움 명세 대조 스크립트."""

from typing import Any

from scripts.kiwoom_spec import USED, check


def _spec() -> dict[str, dict[str, Any]]:
    def row(name: str, kind: str) -> dict[str, Any]:
        return {
            "itemId": name,
            "inptOutputTp": kind,
            "headBodyTp": "B",
            "esntYn": "Y" if kind == "I" else "N",
        }

    return {
        api: {"apiTrIo": [row(n, "I") for n in sent] + [row(f"- {n}", "O") for n in read]}
        for api, (sent, read) in USED.items()
    }


def test_check_passes_when_spec_matches() -> None:
    assert check(_spec()) == 0


def test_check_fails_on_renamed_field_or_new_required() -> None:
    renamed = _spec()
    renamed["kt00001"]["apiTrIo"] = [
        x for x in renamed["kt00001"]["apiTrIo"] if "ord_alow_amt" not in x["itemId"]
    ]
    assert check(renamed) == 1
    added = _spec()
    added["kt10000"]["apiTrIo"].append(
        {"itemId": "new", "inptOutputTp": "I", "headBodyTp": "B", "esntYn": "Y"}
    )
    assert check(added) == 1
