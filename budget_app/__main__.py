"""python -m budget_app 으로 실행할 때의 시작점."""

import sys

from .cli import main

# 터미널 인코딩에 없는 문자가 있어도 출력 중에 멈추지 않게 한다
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(errors="replace")

sys.exit(main())
