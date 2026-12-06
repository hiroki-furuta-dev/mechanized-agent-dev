from mechanized_agent_dev import lessons
from mechanized_agent_dev.model import Context, Result

NAME = "lessons"


def run(context: Context) -> Result:
    found = lessons.read(context.root)
    messages = tuple(f"{path}: {problem}" for path, problem in found if isinstance(problem, str))
    if not messages:
        return Result(NAME, True, len(found))
    fix = f"直し方: 教訓は1件を1ファイルで書く。{lessons.EXAMPLE}。書けない中身なら、ファイルを消す"
    return Result(NAME, False, len(found), (*messages, fix))
