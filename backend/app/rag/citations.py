"""只规范化本次证据集合内的短编号，不把未知编号修补成合法引用。"""

import re


def restore_aliases(answer, aliases):
    def replace(match):
        content = match.group(1).strip()
        # [E1,E2]与[E1、E2]只是编号组合；每一项都存在时才能拆为独立引用。
        members = re.split(r"\s*[,，、;；]\s*", content)
        if members and all(member in aliases for member in members):
            return "".join("[" + aliases[member] + "]" for member in members)
        return match.group(0)

    return re.sub(r"\[([^\[\]\n]+)\]", replace, answer)
