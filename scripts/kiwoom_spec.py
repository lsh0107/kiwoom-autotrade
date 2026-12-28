"""키움 홈페이지의 공식 API 명세를 내려받아 조회하고, 우리 코드가 쓰는 항목과 대조.

사용법:
    uv run python scripts/kiwoom_spec.py update          # docs/kiwoom-rest-api/api-full.json 갱신
    uv run python scripts/kiwoom_spec.py show kt00018    # API 하나 보기
    uv run python scripts/kiwoom_spec.py check           # 코드가 쓰는 항목이 명세에 있는지 확인

명세 파일은 커밋하지 않음 (.gitignore 대상).
"""

# ruff: noqa: T201
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import httpx

SPEC_URL = "https://openapi.kiwoom.com/guide/getApiInfoListAjax"
SPEC_FILE = Path(__file__).resolve().parents[1] / "docs" / "kiwoom-rest-api" / "api-full.json"

# API ID → (보내는 항목, 읽는 항목)
USED: dict[str, tuple[set[str], set[str]]] = {
    "au10001": ({"grant_type", "appkey", "secretkey"}, {"token", "expires_dt"}),
    "kt10000": (
        {"dmst_stex_tp", "stk_cd", "ord_qty", "ord_uv", "trde_tp", "cond_uv"},
        {"ord_no"},
    ),
    "kt10001": (
        {"dmst_stex_tp", "stk_cd", "ord_qty", "ord_uv", "trde_tp", "cond_uv"},
        {"ord_no"},
    ),
    "kt10003": ({"dmst_stex_tp", "orig_ord_no", "stk_cd", "cncl_qty"}, {"ord_no"}),
    "kt00001": ({"qry_tp"}, {"entr", "ord_alow_amt"}),
    "kt00018": (
        {"qry_tp", "dmst_stex_tp"},
        {
            "acnt_evlt_remn_indv_tot",
            "stk_cd",
            "rmnd_qty",
            "trde_able_qty",
            "cur_prc",
            "prsm_dpst_aset_amt",
            "tot_evlt_pl",
            "tot_prft_rt",
        },
    ),
    "ka10075": (
        {"all_stk_tp", "trde_tp", "stex_tp"},
        {"oso", "ord_no", "stk_cd", "oso_qty"},
    ),
    "ka10085": (
        {"stex_tp"},
        {"acnt_prft_rt", "stk_cd", "stk_nm", "rmnd_qty", "cur_prc", "pur_pric", "pur_amt"},
    ),
    "ka10004": ({"stk_cd"}, {"sel_fpr_bid", "sel_fpr_req", "buy_fpr_bid", "buy_fpr_req"}),
    "ka10007": (
        {"stk_cd"},
        {"stk_nm", "cur_prc", "pred_close_pric", "upl_pric", "trde_qty"},
    ),
    "ka10080": (
        {"stk_cd", "tic_scope", "upd_stkpc_tp", "base_dt"},
        {"stk_min_pole_chart_qry", "cntr_tm", "cur_prc", "trde_qty"},
    ),
    "ka10081": (
        {"stk_cd", "base_dt", "upd_stkpc_tp"},
        {"stk_dt_pole_chart_qry", "dt", "cur_prc", "trde_qty"},
    ),
    "ka10086": (
        {"stk_cd", "qry_dt", "indc_tp"},
        {"daly_stkpc", "date", "open_pric", "high_pric", "low_pric", "close_pric", "trde_qty"},
    ),
}


def load() -> dict[str, dict[str, Any]]:
    """저장된 명세를 API ID로 묶어 반환."""
    if not SPEC_FILE.exists():
        raise SystemExit("명세 파일 없음. 먼저 update 실행")
    data = json.loads(SPEC_FILE.read_text(encoding="utf-8"))["resp_data"]
    return {a["apiId"]: a for a in data}


def fields(api: dict[str, Any], kind: str) -> dict[str, dict[str, Any]]:
    """본문 항목. kind: I=요청, O=응답."""
    return {
        re.sub(r"^[\s\-]+", "", x["itemId"]).strip(): x
        for x in api["apiTrIo"]
        if x["headBodyTp"] == "B" and x["inptOutputTp"] == kind
    }


def update() -> int:
    """명세 다운로드."""
    resp = httpx.post(
        SPEC_URL,
        headers={"X-Requested-With": "XMLHttpRequest", "User-Agent": "Mozilla/5.0"},
        timeout=60,
    )
    resp.raise_for_status()
    if resp.json().get("resp_code") != "0":
        raise SystemExit("명세 응답 이상")
    SPEC_FILE.write_bytes(resp.content)
    print(f"API {len(load())}개 저장")
    return 0


def show(api_id: str) -> int:
    """API 하나의 요청·응답 항목 출력."""
    api = load().get(api_id)
    if not api:
        raise SystemExit(f"명세에 없음: {api_id}")
    info = api["apiInfo"]
    print(f"{info['apiNm']} ({api_id}) {info['svcUri']} | 호출 한도: {info['cntrInfo']}")
    for kind, title in (("I", "요청"), ("O", "응답")):
        print(f"\n[{title}]")
        for name, x in fields(api, kind).items():
            desc = re.sub(r"<br/?>|\s+", " ", x["itemDc"] or "")
            print(f"  {name} | {x['itemNm']} | 필수 {x['esntYn'] or '-'} | {desc}")
    return 0


def check(spec: dict[str, dict[str, Any]] | None = None) -> int:
    """USED 항목이 명세에 있고 필수 요청 항목을 모두 보내는지 확인."""
    spec = spec if spec is not None else load()
    bad = 0
    for api_id, (sent, read) in USED.items():
        if api_id not in spec:
            print(f"{api_id}: 명세에 없음")
            bad += 1
            continue
        req, res = fields(spec[api_id], "I"), fields(spec[api_id], "O")
        required = {n for n, x in req.items() if x["esntYn"] == "Y"}
        problems = {
            "명세에 없는 요청": sent - set(req),
            "빠진 필수 요청": required - sent,
            "명세에 없는 응답": read - set(res),
        }
        for title, names in problems.items():
            if names:
                print(f"{api_id}: {title} {sorted(names)}")
                bad += 1
    print("일치" if not bad else f"불일치 {bad}건")
    return int(bool(bad))


def main(argv: list[str]) -> int:
    """CLI 진입점."""
    if argv == ["update"]:
        return update()
    if len(argv) == 2 and argv[0] == "show":
        return show(argv[1])
    if argv == ["check"]:
        return check()
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
