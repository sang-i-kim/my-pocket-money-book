"""서비스 계층: 입력 검증과 가계부 규칙. 화면 출력과 파일 형식은 모른다."""

import calendar
import csv
import heapq
import uuid
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date
from itertools import chain
from pathlib import Path

from .models import AppError, Budget, Category, RecurringRule, Transaction
from .repository import Storage, atomic_write

CSV_COLUMNS = ["date", "type", "category", "amount", "memo", "tags"]
CSV_REQUIRED = CSV_COLUMNS[:4]


# ---------- 입력 검증: 대화형 입력, 옵션, CSV가 모두 같은 함수를 쓴다 ----------


def parse_date(text: str) -> str:
    text = text.strip()
    try:
        # 다시 문자열로 바꿔 비교해야 20260105 같은 다른 ISO 표기를 걸러낼 수 있다
        if date.fromisoformat(text).isoformat() == text:
            return text
    except ValueError:
        pass
    raise AppError(f"날짜가 올바르지 않습니다: '{text}'", "2026-01-05처럼 실제 있는 날짜를 YYYY-MM-DD로 입력하세요.")


def parse_month(text: str) -> str:
    try:
        return parse_date(text.strip() + "-01")[:7]
    except AppError:
        raise AppError(f"월이 올바르지 않습니다: '{text}'", "2026-01처럼 YYYY-MM으로 입력하세요.") from None


def parse_positive_int(text: str, label: str = "금액") -> int:
    text = text.strip()
    if text.isascii() and text.isdigit() and len(text) <= 15 and int(text) > 0:
        return int(text)
    raise AppError(f"{label}이(가) 올바르지 않습니다: '{text}'", "쉼표나 기호 없이 1 이상의 정수로 입력하세요(최대 15자리).")


def parse_day(text: str) -> int:
    day = parse_positive_int(text, "날짜(일)")
    if day > 31:
        raise AppError(f"날짜(일)이 올바르지 않습니다: '{text}'", "1부터 31 사이로 입력하세요.")
    return day


def parse_type(text: str) -> str:
    text = text.strip()
    if text not in ("income", "expense"):
        raise AppError(f"타입이 올바르지 않습니다: '{text}'", "income(수입) 또는 expense(지출)로 입력하세요.")
    return text


def parse_tags(text: str) -> list[str]:
    return [tag.strip() for tag in text.split(",") if tag.strip()]


@dataclass
class Filter:
    """거래 조회 조건. 지정한 조건을 모두 만족해야 한다."""

    month: str | None = None
    start: str | None = None
    end: str | None = None
    category: str | None = None
    type: str | None = None
    keyword: str | None = None
    tag: str | None = None

    def __post_init__(self) -> None:
        if self.month is not None:
            self.month = parse_month(self.month)
        if self.start is not None:
            self.start = parse_date(self.start)
        if self.end is not None:
            self.end = parse_date(self.end)
        if self.type is not None:
            self.type = parse_type(self.type)
        if self.start and self.end and self.start > self.end:
            raise AppError("시작일이 종료일보다 늦습니다.", "--from 날짜를 --to 날짜와 같거나 이르게 지정하세요.")

    def matches(self, tx: Transaction) -> bool:
        return (
            (self.month is None or tx.date.startswith(self.month))
            and (self.start is None or tx.date >= self.start)
            and (self.end is None or tx.date <= self.end)
            and (self.category is None or tx.category == self.category)
            and (self.type is None or tx.type == self.type)
            and (self.keyword is None or self.keyword.lower() in tx.memo.lower())
            and (self.tag is None or self.tag in tx.tags)
        )


@dataclass
class Summary:
    month: str
    count: int
    income: int
    expense: int
    top: list[tuple[str, int]]
    budget: int | None


class BudgetService:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    # ---------- 카테고리 ----------

    def categories(self) -> list[str]:
        return [category.name for category in self.storage.categories.iter_all()]

    def parse_category(self, text: str) -> str:
        name = text.strip()
        names = self.categories()
        if name not in names:
            raise AppError(
                f"등록되지 않은 카테고리입니다: '{name}'",
                f"사용 가능: {', '.join(names)} (추가: category add <이름>)",
            )
        return name

    def add_category(self, text: str) -> str:
        name = text.strip()
        if not name:
            raise AppError("카테고리 이름이 비어 있습니다.", "category add <이름>으로 이름을 입력하세요.")
        if name in self.categories():
            raise AppError(f"이미 있는 카테고리입니다: '{name}'", "category list로 목록을 확인하세요.")
        self.storage.categories.append(Category(name))
        return name

    def remove_category(self, text: str) -> str:
        name = self.parse_category(text)
        if any(tx.category == name for tx in self.storage.transactions.iter_all()):
            raise AppError(
                f"'{name}' 카테고리를 사용하는 거래가 있어 삭제할 수 없습니다.",
                f"search --category {name}으로 찾아 update로 카테고리를 바꾼 뒤 다시 시도하세요.",
            )
        if any(rule.category == name for rule in self.storage.recurring.iter_all()):
            raise AppError(
                f"'{name}' 카테고리를 사용하는 반복 내역이 있어 삭제할 수 없습니다.",
                "recurring list로 확인하고 recurring remove로 먼저 삭제하세요.",
            )
        self.storage.categories.rewrite(Category(n) for n in self.categories() if n != name)
        return name

    # ---------- 거래 ----------

    def build_transaction(
        self, date: str, type: str, category: str, amount: str, memo: str = "", tags: str = ""
    ) -> Transaction:
        """문자열 입력을 검증해 거래를 만든다. 저장은 하지 않는다."""
        return Transaction(
            id=uuid.uuid4().hex[:12],
            type=parse_type(type),
            date=parse_date(date),
            amount=parse_positive_int(amount),
            category=self.parse_category(category),
            memo=memo.strip(),
            tags=parse_tags(tags),
        )

    def add_transaction(self, **fields: str) -> Transaction:
        tx = self.build_transaction(**fields)
        self.storage.transactions.append(tx)
        return tx

    def iter_matching(self, condition: Filter) -> Iterator[Transaction]:
        return (tx for tx in self.storage.transactions.iter_all() if condition.matches(tx))

    def latest(self, limit: int) -> list[Transaction]:
        """전체를 정렬하지 않고, 훑는 동안 최신 limit건만 메모리에 남긴다."""
        numbered = enumerate(self.storage.transactions.iter_all())
        newest = heapq.nlargest(limit, numbered, key=lambda pair: (pair[1].date, pair[0]))
        return [tx for _, tx in newest]

    def search(self, condition: Filter) -> list[Transaction]:
        """조건에 맞는 거래만 모아 최신순으로 정렬한다. 같은 날짜면 나중에 저장한 거래가 먼저다."""
        matched = list(self.iter_matching(condition))
        matched.reverse()
        matched.sort(key=lambda tx: tx.date, reverse=True)
        return matched

    def update_transaction(self, tx_id: str, changes: dict[str, str]) -> Transaction:
        if not changes:
            raise AppError("변경할 내용이 없습니다.", "--amount 4500처럼 바꿀 항목을 하나 이상 지정하세요.")
        parsers = {
            "date": parse_date,
            "type": parse_type,
            "category": self.parse_category,
            "amount": parse_positive_int,
            "memo": str.strip,
            "tags": parse_tags,
        }
        values = {name: parsers[name](text) for name, text in changes.items()}
        updated: list[Transaction] = []

        def rows() -> Iterator[Transaction]:
            for tx in self.storage.transactions.iter_all():
                if tx.id == tx_id:
                    tx = replace(tx, **values)
                    updated.append(tx)
                yield tx
            if not updated:  # 교체 전에 예외가 나므로 원본은 바뀌지 않는다
                raise self._no_transaction(tx_id)

        self.storage.transactions.rewrite(rows())
        return updated[0]

    def delete_transaction(self, tx_id: str) -> None:
        def rows() -> Iterator[Transaction]:
            found = False
            for tx in self.storage.transactions.iter_all():
                if tx.id == tx_id:
                    found = True
                else:
                    yield tx
            if not found:
                raise self._no_transaction(tx_id)

        self.storage.transactions.rewrite(rows())

    @staticmethod
    def _no_transaction(tx_id: str) -> AppError:
        return AppError(f"해당 ID의 거래가 없습니다: '{tx_id}'", "list 또는 search로 ID를 확인하세요.")

    # ---------- 예산과 요약 ----------

    def budgets(self) -> list[Budget]:
        return sorted(self.storage.budgets.iter_all(), key=lambda budget: budget.month)

    def set_budget(self, month: str, amount: str) -> Budget:
        new = Budget(parse_month(month), parse_positive_int(amount))
        others = (b for b in self.storage.budgets.iter_all() if b.month != new.month)
        self.storage.budgets.rewrite(chain(others, [new]))
        return new

    def summarize(self, month: str, top: int) -> Summary:
        condition = Filter(month=month)
        count = income = 0
        spent: Counter[str] = Counter()
        for tx in self.iter_matching(condition):
            count += 1
            if tx.type == "income":
                income += tx.amount
            else:
                spent[tx.category] += tx.amount
        budget = next((b.amount for b in self.budgets() if b.month == condition.month), None)
        return Summary(condition.month, count, income, sum(spent.values()), spent.most_common(top), budget)

    # ---------- CSV ----------

    def import_csv(self, path: Path) -> tuple[int, list[str]]:
        """유효한 행만 등록하고 (성공 건수, 실패 설명)을 돌려준다."""
        added = 0
        failures: list[str] = []

        def rows(reader: csv.DictReader) -> Iterator[Transaction]:
            nonlocal added
            for row in reader:
                try:
                    if None in row:
                        raise AppError("열이 너무 많습니다.", '쉼표가 든 값은 "간식,친구"처럼 큰따옴표로 감싸세요.')
                    tx = self.build_transaction(**{name: row.get(name) or "" for name in CSV_COLUMNS})
                except AppError as error:
                    failures.append(f"{reader.line_num}행: {error} → {error.hint}")
                    continue
                added += 1
                yield tx

        try:
            # utf-8-sig는 엑셀이 앞에 붙이는 BOM이 있어도 없어도 읽는다
            with path.open(encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file)
                missing = [name for name in CSV_REQUIRED if name not in (reader.fieldnames or [])]
                if missing:
                    raise AppError(
                        f"CSV 첫 줄에 필수 열이 없습니다: {', '.join(missing)}",
                        f"첫 줄을 {','.join(CSV_COLUMNS)} 형식으로 작성하세요.",
                    )
                store = self.storage.transactions
                store.rewrite(chain(store.iter_all(), rows(reader)))
        except (UnicodeDecodeError, csv.Error) as error:
            raise AppError(f"CSV를 읽을 수 없습니다: {path}", "UTF-8 형식의 CSV로 다시 저장하세요.") from error
        return added, failures

    def export_csv(self, path: Path, condition: Filter) -> int:
        if not (condition.month or condition.start or condition.end):
            raise AppError("내보낼 기간이 없습니다.", "--month YYYY-MM 또는 --from/--to 날짜를 지정하세요.")
        if path.resolve() in [store.path.resolve() for store in self.storage.stores]:
            raise AppError("저장 파일 위에는 내보낼 수 없습니다.", "--out에 다른 파일 이름을 지정하세요.")
        count = 0
        with atomic_write(path) as file:
            writer = csv.writer(file)
            writer.writerow(CSV_COLUMNS)
            for tx in self.iter_matching(condition):
                writer.writerow([tx.date, tx.type, tx.category, tx.amount, tx.memo, ",".join(tx.tags)])
                count += 1
        return count

    # ---------- 반복 내역 ----------

    def recurring_rules(self) -> list[RecurringRule]:
        return list(self.storage.recurring.iter_all())

    def add_recurring(
        self, type: str, category: str, amount: str, day: str, start_month: str, memo: str = "", tags: str = ""
    ) -> RecurringRule:
        rule = RecurringRule(
            id=uuid.uuid4().hex[:12],
            type=parse_type(type),
            category=self.parse_category(category),
            amount=parse_positive_int(amount),
            day=parse_day(day),
            start_month=parse_month(start_month),
            memo=memo.strip(),
            tags=parse_tags(tags),
        )
        self.storage.recurring.append(rule)
        return rule

    def remove_recurring(self, rule_id: str) -> None:
        rules = self.recurring_rules()
        kept = [rule for rule in rules if rule.id != rule_id]
        if len(kept) == len(rules):
            raise AppError(f"해당 ID의 반복 내역이 없습니다: '{rule_id}'", "recurring list로 ID를 확인하세요.")
        self.storage.recurring.rewrite(kept)

    def apply_recurring(self, month: str) -> tuple[list[tuple[RecurringRule, str]], bool]:
        """규칙을 거래로 만들고 (규칙별 결과, 실패 여부)를 돌려준다. 여러 번 실행해도 중복되지 않는다."""
        month = parse_month(month)
        last_day = calendar.monthrange(int(month[:4]), int(month[5:]))[1]
        existing = {tx.source for tx in self.storage.transactions.iter_all() if tx.source}
        created: list[Transaction] = []
        results: list[tuple[RecurringRule, str]] = []
        failed = False
        for rule in self.storage.recurring.iter_all():
            key = f"{rule.id}:{month}"
            if month < rule.start_month:
                results.append((rule, f"건너뜀(시작월 {rule.start_month})"))
            elif key in existing:
                results.append((rule, "건너뜀(이미 생성됨)"))
            else:
                try:
                    tx = self.build_transaction(
                        date=f"{month}-{min(rule.day, last_day):02d}",
                        type=rule.type,
                        category=rule.category,
                        amount=str(rule.amount),
                        memo=rule.memo,
                        tags=",".join(rule.tags),
                    )
                except AppError as error:
                    failed = True
                    results.append((rule, f"실패: {error}"))
                    continue
                created.append(replace(tx, source=key))
                results.append((rule, f"생성됨({tx.id})"))
        if created:
            store = self.storage.transactions
            store.rewrite(chain(store.iter_all(), created))
        return results, failed
