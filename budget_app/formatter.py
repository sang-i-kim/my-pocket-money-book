"""출력 계층: 데이터를 정렬된 표 문자열로 바꾼다. 외부 라이브러리는 쓰지 않는다."""

import unicodedata
from collections.abc import Sequence

from .models import Budget, RecurringRule, Transaction
from .service import Summary

MAX_CELL_WIDTH = 30


def display_width(text: str) -> int:
    """터미널에서 차지하는 칸 수. 한글 같은 전각 문자는 두 칸이다."""
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def shorten(text: str, width: int = MAX_CELL_WIDTH) -> str:
    text = " ".join(text.split())  # 메모 속 줄바꿈이 표를 깨지 않게 한다
    if display_width(text) <= width:
        return text
    while display_width(text) > width - 3:
        text = text[:-1]
    return text + "..."


def table(headers: Sequence[str], rows: Sequence[Sequence[str]], right: Sequence[str] = ()) -> str:
    """right에 적은 제목의 열은 오른쪽, 나머지는 왼쪽으로 정렬한다."""
    lines = [list(headers)] + [[shorten(cell) for cell in row] for row in rows]
    widths = [max(display_width(cell) for cell in column) for column in zip(*lines)]

    def render(cells: Sequence[str]) -> str:
        padded = []
        for header, cell, width in zip(headers, cells, widths):
            space = " " * (width - display_width(cell))
            padded.append(space + cell if header in right else cell + space)
        return "  ".join(padded).rstrip()

    rule = "  ".join("-" * width for width in widths)
    return "\n".join([render(lines[0]), rule, *(render(line) for line in lines[1:])])


def transactions(items: Sequence[Transaction]) -> str:
    rows = [[t.id, t.date, t.type, t.category, f"{t.amount:,}", t.memo, ", ".join(t.tags)] for t in items]
    return table(["ID", "날짜", "타입", "카테고리", "금액", "메모", "태그"], rows, right=["금액"])


def recurring(items: Sequence[RecurringRule]) -> str:
    rows = [
        [r.id, r.type, r.category, f"{r.amount:,}", f"매월 {r.day}일", r.start_month, r.memo, ", ".join(r.tags)]
        for r in items
    ]
    return table(["ID", "타입", "카테고리", "금액", "생성일", "시작월", "메모", "태그"], rows, right=["금액"])


def budgets(items: Sequence[Budget]) -> str:
    return table(["월", "예산"], [[b.month, f"{b.amount:,}"] for b in items], right=["예산"])


def summary(data: Summary) -> str:
    lines = [f"[{data.month} 요약]"]
    if data.count == 0:
        lines.append("해당 월 데이터 없음")
    else:
        lines += [
            f"총수입: {data.income:,}원",
            f"총지출: {data.expense:,}원",
            f"잔액: {data.income - data.expense:,}원",
        ]
    if data.budget is not None:
        lines.append(f"예산: {data.budget:,}원 (사용률 {data.expense / data.budget * 100:.1f}%)")
        if data.expense > data.budget:
            lines.append(f"!!! 경고: 예산을 {data.expense - data.budget:,}원 초과했습니다 !!!")
    if data.top:
        rows = [[str(rank), name, f"{amount:,}"] for rank, (name, amount) in enumerate(data.top, 1)]
        lines += ["", f"지출 카테고리 TOP {len(rows)}", table(["순위", "카테고리", "지출"], rows, right=["순위", "지출"])]
    return "\n".join(lines)
