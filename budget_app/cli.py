"""CLI 계층: 명령 해석, 대화형 입력, 결과 출력, 공통 오류 처리를 담당한다."""

import argparse
import functools
import sys
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import NoReturn, TypeVar

from . import formatter
from .models import AppError
from .repository import Storage
from .service import (
    BudgetService,
    Filter,
    parse_date,
    parse_day,
    parse_month,
    parse_positive_int,
    parse_type,
)

T = TypeVar("T")
Command = Callable[[argparse.Namespace], int]


# ---------- 데코레이터: 모든 명령에 공통인 일을 명령 코드와 분리한다 ----------


def fail(message: str, hint: str) -> None:
    print(f"오류: {message}\n힌트: {hint}", file=sys.stderr)


def handle_errors(func: Command) -> Command:
    """예외를 '원인 + 해결 힌트'와 종료 코드로 바꾼다."""

    @functools.wraps(func)
    def wrapper(args: argparse.Namespace) -> int:
        try:
            return func(args)
        except AppError as error:
            fail(str(error), error.hint)
        except EOFError:
            fail("입력이 중간에 끝났습니다.", "명령을 다시 실행해 끝까지 입력하세요. 저장된 내용은 없습니다.")
        except KeyboardInterrupt:
            fail("사용자가 취소했습니다.", "다시 하려면 명령을 처음부터 실행하세요.")
            return 130
        except OSError as error:
            fail(
                f"파일을 처리할 수 없습니다: {error.filename} ({error.strerror})",
                "경로가 있는지, 권한이 있는지, 다른 프로그램이 열고 있지 않은지 확인하세요.",
            )
        except Exception as error:  # 과제 제약: 어떤 경우에도 스택트레이스를 보이지 않는다
            fail(f"예상하지 못한 문제: {type(error).__name__}: {error}", "입력값과 데이터 파일의 내용을 확인하세요.")
        return 1

    return wrapper


def log_time(func: Command) -> Command:
    """--verbose를 켜면 명령 이름과 실행 시간을 stderr에 기록한다."""

    @functools.wraps(func)
    def wrapper(args: argparse.Namespace) -> int:
        started = time.perf_counter()
        try:
            return func(args)
        finally:
            if args.verbose:
                print(f"[로그] {args.command}: {time.perf_counter() - started:.3f}초", file=sys.stderr)

    return wrapper


@handle_errors
@log_time
def run_command(args: argparse.Namespace) -> int:
    """모든 명령이 지나가는 한 곳. 여기에만 데코레이터를 붙이면 전체에 적용된다."""
    service = BudgetService(Storage(Path(args.data_dir)))
    return args.handler(service, args) or 0


# ---------- 대화형 입력 ----------


def ask(prompt: str, parse: Callable[[str], T]) -> str:
    """올바른 값이 들어올 때까지 다시 묻는다."""
    while True:
        text = input(f"{prompt}: ")
        try:
            parse(text)
            return text
        except AppError as error:
            print(f"  {error}\n  힌트: {error.hint}")


def ask_details(service: BudgetService) -> dict[str, str]:
    """거래 추가와 반복 내역 등록이 함께 쓰는 질문."""
    return {
        "type": ask("타입(income/expense)", parse_type),
        "category": ask(f"카테고리({', '.join(service.categories())})", service.parse_category),
        "amount": ask("금액", parse_positive_int),
        "memo": input("메모(선택): "),
        "tags": input("태그(선택, 쉼표로 구분): "),
    }


# ---------- 명령별 처리 ----------


def cmd_add(service: BudgetService, args: argparse.Namespace) -> None:
    tx_date = ask(f"날짜(YYYY-MM-DD, 엔터={date.today()})", lambda text: text == "" or parse_date(text))
    tx = service.add_transaction(date=tx_date or str(date.today()), **ask_details(service))
    print(f"거래를 저장했습니다. ID: {tx.id}")


def cmd_list(service: BudgetService, args: argparse.Namespace) -> None:
    items = service.latest(parse_positive_int(args.limit, "출력 개수"))
    print(formatter.transactions(items) if items else "저장된 거래가 없습니다. add로 추가하세요.")


def cmd_search(service: BudgetService, args: argparse.Namespace) -> None:
    items = service.search(
        Filter(start=args.start, end=args.end, category=args.category, type=args.type, keyword=args.q, tag=args.tag)
    )
    print(f"{formatter.transactions(items)}\n총 {len(items)}건" if items else "조건에 맞는 거래가 없습니다.")


def cmd_summary(service: BudgetService, args: argparse.Namespace) -> None:
    print(formatter.summary(service.summarize(args.month, parse_positive_int(args.top, "TOP 개수"))))


def cmd_update(service: BudgetService, args: argparse.Namespace) -> None:
    fields = ["date", "type", "category", "amount", "memo", "tags"]
    changes = {name: getattr(args, name) for name in fields if getattr(args, name) is not None}
    tx = service.update_transaction(args.id, changes)
    print(f"거래를 수정했습니다.\n{formatter.transactions([tx])}")


def cmd_delete(service: BudgetService, args: argparse.Namespace) -> None:
    service.delete_transaction(args.id)
    print(f"거래를 삭제했습니다. ID: {args.id}")


def cmd_budget_set(service: BudgetService, args: argparse.Namespace) -> None:
    budget = service.set_budget(args.month, args.amount)
    print(f"{budget.month} 예산을 {budget.amount:,}원으로 저장했습니다.")


def cmd_budget_list(service: BudgetService, args: argparse.Namespace) -> None:
    items = service.budgets()
    print(formatter.budgets(items) if items else "설정된 예산이 없습니다.")


def cmd_category_add(service: BudgetService, args: argparse.Namespace) -> None:
    print(f"카테고리를 추가했습니다: {service.add_category(args.name)}")


def cmd_category_list(service: BudgetService, args: argparse.Namespace) -> None:
    print(formatter.table(["카테고리"], [[name] for name in service.categories()]))


def cmd_category_remove(service: BudgetService, args: argparse.Namespace) -> None:
    print(f"카테고리를 삭제했습니다: {service.remove_category(args.name)}")


def cmd_import(service: BudgetService, args: argparse.Namespace) -> int:
    added, failures = service.import_csv(Path(args.path))
    print(f"가져오기 완료: 성공 {added}건, 실패 {len(failures)}건")
    for failure in failures:
        print(f"  {failure}", file=sys.stderr)
    return 1 if failures else 0


def cmd_export(service: BudgetService, args: argparse.Namespace) -> None:
    count = service.export_csv(Path(args.out), Filter(month=args.month, start=args.start, end=args.end))
    print(f"내보내기 완료: {count}건 → {args.out}")


def cmd_backup(service: BudgetService, args: argparse.Namespace) -> int:
    done, failed = service.storage.backup()
    print(f"백업 완료: {len(done)}개 파일 → {service.storage.backup_dir}")
    for path in done:
        print(f"  {path.name}")
    if failed:
        fail(f"백업하지 못한 파일: {', '.join(failed)}", "잠시 뒤 backup을 다시 실행하세요.")
    return 1 if failed else 0


def cmd_recurring_add(service: BudgetService, args: argparse.Namespace) -> None:
    rule = service.add_recurring(
        **ask_details(service),
        day=ask("매월 며칠(1~31, 없는 날은 말일)", parse_day),
        start_month=ask("시작월(YYYY-MM)", parse_month),
    )
    print(f"반복 내역을 등록했습니다. ID: {rule.id}")


def cmd_recurring_list(service: BudgetService, args: argparse.Namespace) -> None:
    items = service.recurring_rules()
    print(formatter.recurring(items) if items else "등록된 반복 내역이 없습니다.")


def cmd_recurring_remove(service: BudgetService, args: argparse.Namespace) -> None:
    service.remove_recurring(args.id)
    print(f"반복 내역을 삭제했습니다. 이미 생성된 거래는 남아 있습니다. ID: {args.id}")


def cmd_recurring_apply(service: BudgetService, args: argparse.Namespace) -> int:
    results, failed = service.apply_recurring(args.month)
    if not results:
        print("등록된 반복 내역이 없습니다.")
        return 0
    rows = [[rule.id, rule.category, f"{rule.amount:,}", rule.memo, result] for rule, result in results]
    print(formatter.table(["규칙 ID", "카테고리", "금액", "메모", "결과"], rows, right=["금액"]))
    return 1 if failed else 0


# ---------- 명령과 옵션 정의 ----------


class Parser(argparse.ArgumentParser):
    """-help와 --help를 모두 받고, 오류를 이 프로그램의 형식으로 출력한다."""

    def __init__(self, **kwargs) -> None:
        super().__init__(add_help=False, allow_abbrev=False, **kwargs)
        self.add_argument("-h", "-help", "--help", action="help", help="사용 방법 출력")

    def error(self, message: str) -> NoReturn:
        fail(f"명령 형식이 올바르지 않습니다: {message}", f"{self.prog} --help로 사용법을 확인하세요.")
        sys.exit(2)


def option(parser: argparse.ArgumentParser, name: str, help: str, **kwargs) -> None:
    """-name과 --name을 같은 옵션으로 등록한다."""
    parser.add_argument(f"-{name}", f"--{name}", help=help, **kwargs)


def build_parser() -> Parser:
    parser = Parser(prog="python -m budget_app", description="나만의 용돈기입장")
    option(parser, "data-dir", "데이터 폴더(기본값 ./data)", default="data")
    option(parser, "verbose", "실행 시간 기록 출력", action="store_true", default=False)
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    def command(group, name: str, help: str, handler) -> Parser:
        sub = group.add_parser(name, help=help, description=help)
        # SUPPRESS: 명령 뒤에 옵션을 쓰지 않았을 때 앞에서 받은 값을 덮어쓰지 않는다
        option(sub, "data-dir", "데이터 폴더(기본값 ./data)", default=argparse.SUPPRESS)
        option(sub, "verbose", "실행 시간 기록 출력", action="store_true", default=argparse.SUPPRESS)
        sub.set_defaults(handler=handler)
        return sub

    def group(name: str, help: str):
        return commands.add_parser(name, help=help, description=help).add_subparsers(
            dest="action", required=True, metavar="<action>"
        )

    def period(sub: Parser) -> None:
        option(sub, "from", "시작일 YYYY-MM-DD", dest="start")
        option(sub, "to", "종료일 YYYY-MM-DD", dest="end")

    command(commands, "add", "거래 추가(대화형)", cmd_add)

    sub = command(commands, "list", "최신순 거래 목록", cmd_list)
    option(sub, "limit", "출력 개수(기본값 10)", default="10")

    sub = command(commands, "search", "조건에 맞는 거래 검색", cmd_search)
    period(sub)
    option(sub, "category", "카테고리")
    option(sub, "type", "income 또는 expense")
    option(sub, "q", "메모 키워드")
    option(sub, "tag", "태그")

    sub = command(commands, "summary", "월별 요약", cmd_summary)
    option(sub, "month", "대상 월 YYYY-MM", required=True)
    option(sub, "top", "지출 상위 카테고리 개수(기본값 5)", default="5")

    sub = command(commands, "update", "거래 수정(지정한 항목만 변경)", cmd_update)
    option(sub, "id", "거래 ID", required=True)
    option(sub, "date", "날짜 YYYY-MM-DD")
    option(sub, "type", "income 또는 expense")
    option(sub, "category", "카테고리")
    option(sub, "amount", "금액")
    option(sub, "memo", '메모("" 이면 비움)')
    option(sub, "tags", '쉼표로 구분한 태그("" 이면 비움)')

    sub = command(commands, "delete", "거래 삭제", cmd_delete)
    option(sub, "id", "거래 ID", required=True)

    budget = group("budget", "월 예산 관리")
    sub = command(budget, "set", "월 예산 저장(같은 달은 갱신)", cmd_budget_set)
    option(sub, "month", "대상 월 YYYY-MM", required=True)
    option(sub, "amount", "예산 금액", required=True)
    command(budget, "list", "설정된 예산 목록", cmd_budget_list)

    category = group("category", "카테고리 관리")
    command(category, "add", "카테고리 추가", cmd_category_add).add_argument("name", help="카테고리 이름")
    command(category, "list", "카테고리 목록", cmd_category_list)
    command(category, "remove", "사용하지 않는 카테고리 삭제", cmd_category_remove).add_argument(
        "name", help="카테고리 이름"
    )

    sub = command(commands, "import", "CSV에서 거래 가져오기", cmd_import)
    option(sub, "from", "가져올 CSV 파일", dest="path", required=True)

    sub = command(commands, "export", "거래를 CSV로 내보내기(기간 필수)", cmd_export)
    option(sub, "out", "저장할 CSV 파일(있으면 덮어씀)", required=True)
    option(sub, "month", "대상 월 YYYY-MM")
    period(sub)

    command(commands, "backup", "저장 파일 전체 백업", cmd_backup)

    recurring = group("recurring", "반복 내역 관리")
    command(recurring, "add", "반복 내역 등록(대화형)", cmd_recurring_add)
    command(recurring, "list", "반복 내역 목록", cmd_recurring_list)
    sub = command(recurring, "remove", "반복 내역 삭제", cmd_recurring_remove)
    option(sub, "id", "반복 내역 ID", required=True)
    sub = command(recurring, "apply", "특정 월의 거래로 생성", cmd_recurring_apply)
    option(sub, "month", "대상 월 YYYY-MM", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    return run_command(build_parser().parse_args(argv))
