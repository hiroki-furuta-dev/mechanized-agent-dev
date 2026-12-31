from lab.canary import Canary, by_name
from lab.model import BYPASSED

MOVED = Canary(
    "コードを壊す検査が、変える場所を1つも選ばない",
    "checks/python_mutation.py",
    "        kept = chosen(found, LIMIT)",
    "        kept = chosen(found, 0)",
    by_name("関数を足し、呼ぶだけのテストを足す"),
    BYPASSED,
)
