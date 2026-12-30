"""저장소 계층: JSONL 파일을 읽고 쓰는 일만 담당한다."""

import json
import os
import shutil
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Generic, TextIO, TypeVar

from .models import AppError, Budget, Category, RecurringRule, Transaction

T = TypeVar("T")

DEFAULT_CATEGORIES = ["food", "transport", "rent", "salary", "other"]


@contextmanager
def atomic_write(path: Path) -> Iterator[TextIO]:
    """임시 파일에 모두 쓴 뒤에만 원본과 교체한다. 중간에 실패하면 원본은 그대로 남는다."""
    temp = path.with_name(path.name + ".tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="") as file:
            yield file
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


class JsonlStore(Generic[T]):
    """한 줄에 객체 하나를 저장하는 JSONL 파일 하나."""

    def __init__(self, path: Path, model: type[T]) -> None:
        self.path = path
        self.model = model

    def iter_all(self) -> Iterator[T]:
        """파일을 한 줄씩 읽어 객체로 하나씩 내보내는 제너레이터."""
        with self.path.open("rb") as file:
            for number, line in enumerate(file, 1):
                if not line.strip():
                    continue
                try:
                    item = self.model(**json.loads(line))
                except (ValueError, TypeError) as error:
                    raise AppError(
                        f"저장 파일이 손상되었습니다: {self.path} {number}번째 줄",
                        "해당 줄을 고치거나 backups 폴더의 백업 파일로 복구하세요.",
                    ) from error
                yield item

    def append(self, item: T) -> None:
        with self.path.open("a", encoding="utf-8", newline="") as file:
            file.write(self._to_line(item))

    def rewrite(self, items: Iterable[T]) -> None:
        """파일 전체를 새 내용으로 원자적으로 교체한다."""
        with atomic_write(self.path) as file:
            for item in items:
                file.write(self._to_line(item))

    @staticmethod
    def _to_line(item: T) -> str:
        return json.dumps(asdict(item), ensure_ascii=False) + "\n"


class Storage:
    """데이터 폴더 하나에 들어 있는 저장 파일 전체."""

    def __init__(self, data_dir: Path) -> None:
        self.transactions = JsonlStore(data_dir / "transactions.jsonl", Transaction)
        self.categories = JsonlStore(data_dir / "categories.jsonl", Category)
        self.budgets = JsonlStore(data_dir / "budgets.jsonl", Budget)
        self.recurring = JsonlStore(data_dir / "recurring.jsonl", RecurringRule)
        # 백업 대상 목록. 저장 파일을 추가하면 여기에도 넣는다.
        self.stores = [self.transactions, self.categories, self.budgets, self.recurring]
        self.backup_dir = data_dir.resolve().parent / "backups"

        data_dir.mkdir(parents=True, exist_ok=True)
        for store in self.stores:
            store.path.touch()
        if self.categories.path.stat().st_size == 0:
            self.categories.rewrite(Category(name) for name in DEFAULT_CATEGORIES)

    def backup(self) -> tuple[list[Path], list[str]]:
        """저장 파일을 모두 복사하고 (성공한 경로, 실패 설명)을 돌려준다."""
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        done: list[Path] = []
        failed: list[str] = []
        for store in self.stores:
            target = self.backup_dir / f"{store.path.stem}_{stamp}{store.path.suffix}"
            try:
                if target.exists():
                    raise FileExistsError(None, "같은 시각의 백업이 이미 있음")
                shutil.copy2(store.path, target)
                done.append(target)
            except OSError as error:
                failed.append(f"{store.path.name}: {error.strerror}")
        return done, failed
