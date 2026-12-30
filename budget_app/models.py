"""모델 계층: 프로그램이 다루는 데이터의 모양만 정의한다."""

from dataclasses import dataclass, field


class AppError(Exception):
    """사용자에게 보여 줄 수 있는 오류. 원인(message)과 해결 힌트(hint)를 함께 담는다."""

    def __init__(self, message: str, hint: str) -> None:
        super().__init__(message)
        self.hint = hint


@dataclass
class Transaction:
    id: str
    type: str  # income 또는 expense
    date: str  # YYYY-MM-DD (이 형식은 문자열 비교 순서가 곧 날짜 순서다)
    amount: int
    category: str
    memo: str = ""
    tags: list[str] = field(default_factory=list)
    source: str = ""  # 반복 내역이 만든 거래면 "규칙ID:YYYY-MM", 직접 입력이면 빈 문자열


@dataclass
class Category:
    name: str


@dataclass
class Budget:
    month: str  # YYYY-MM
    amount: int


@dataclass
class RecurringRule:
    id: str
    type: str
    category: str
    amount: int
    day: int  # 매월 며칠에 생성할지 (1~31)
    start_month: str  # YYYY-MM
    memo: str = ""
    tags: list[str] = field(default_factory=list)
