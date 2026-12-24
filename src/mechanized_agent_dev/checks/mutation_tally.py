from mechanized_agent_dev.model import Part

OVER = "1回に試す数の上限を超えた"
LATE = "時間切れ"
REFUSED = "変えるとビルドできない"
UNBUILDABLE = "変える前のコードをビルドできない"

Reasons = tuple[tuple[str, int], ...]


def detail(tried: int, reasons: Reasons) -> str:
    untried = sum(count for _why, count in reasons)
    listed = "、".join(f"{why} {count}" for why, count in reasons)
    return f"試した {tried}、試していない {untried}" + (f"({listed})" if reasons else "")


def tally(found: int, picked: int, assigned: int, reasons: Reasons, part: Part | None) -> tuple[str, ...]:
    over = ((OVER, found - picked),) if found > picked else ()
    own = tuple((why, count) for why, count in reasons if count > 0)
    tried = assigned - sum(count for _why, count in own)
    if part is None:
        return (f"変え方の候補 {found} 件: {detail(tried, (*over, *own))}",) if over or own else ()
    if not found:
        return ()
    share = f"この分({part.index}/{part.total})に割り当てた {assigned} 件: {detail(tried, own)}"
    rest = "".join(f"。{why} {count} 件は、どの分でも試していない" for why, count in over)
    return (f"変え方の候補は全体で {found} 件。{share}{rest}",)
