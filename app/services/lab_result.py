"""智能编码中的检验/检查结果保守等价与冲突校验工具（不做临床推断）。"""

import re

from app.services.text import normalize

# 仅将 +/- 符号绑定到紧邻的可识别检验名称上；孤立符号或分级结果 (++) 不视为二元结果同义词
_METHOD = r'(?:细菌学|组织病理学|组织学|病原学|病理学|病理)'
_TEST = (
    rf'(?:痰(?:液)?(?:培养|镜检|涂片(?:检查)?)|(?:血|尿|粪便|组织|细菌|真菌|分泌物)培养|'
    rf'{_METHOD}(?:(?:和|或|及|与){_METHOD})?(?:检查)?|'
    r'培养|涂片(?:检查)?|核酸(?:检测|检查)?|抗体(?:检测|检查)?|抗原(?:检测|检查)?|检测|检查|试验)'
)
_STATUS = re.compile(
    rf'(?P<before>未做|未行|未进行|没有做)\s*(?P<unperformed>{_TEST})|'
    rf'(?P<test>{_TEST})\s*(?:结果\s*)?[: ,]*\s*'
    r'(?P<state>阳性|阴性|\(\s*[+\-−]\s*\)|未证实|(?:都|均)?(?:没做|未做|未行|未进行))'
)
_AMBIGUOUS_PREFIX = re.compile(r'(?:非|不呈|未见|不是|疑似|可能|曾|既往)\s*$')
_AMBIGUOUS_SUFFIXES = ('结果待定', '待定', '待排', '待确认', '不详', '或阴性', '或阳性', '率')


def _matches(text):
    """扫描文本中明确且无歧义的检验/检查结果表达式。

    Args:
        text: 归一化后的中文临床文本。

    Yields:
        (match, test_name, state) 三元组；state 取值为 positive/negative/unconfirmed/not_done。
    """
    for match in _STATUS.finditer(text):
        # 例如「未见痰培养阳性」不是肯定性的阳性断言
        if _AMBIGUOUS_PREFIX.search(text[:match.start()]):
            continue
        suffix = text[match.end():]
        if suffix.startswith(_AMBIGUOUS_SUFFIXES):
            continue
        test = match['test'] or match['unperformed']
        value = re.sub(r'\s+', '', match['state'] or '')
        if value in ('阳性', '(+)'):
            state = 'positive'
        elif value in ('阴性', '(-)', '(−)'):
            state = 'negative'
        elif value == '未证实':
            state = 'unconfirmed'
        else:
            state = 'not_done'
        yield match, test, state


def result_name_key(value):
    """生成用于整名辅助精确检索的结果规范键（不修改编码库原始记录）。

    Args:
        value: 原始诊断或临床名称。

    Returns:
        规范化后的检索键字符串；若文本中不包含可改写的结果表达式则返回 None。
    """
    text = normalize(value)
    matches = list(_matches(text))
    changed = False
    for match, test, state in reversed(matches):
        if state in ('positive', 'negative'):
            label = test + ('阳性' if state == 'positive' else '阴性')
        elif state == 'not_done' and re.fullmatch(r'细菌学(?:和|及|与)组织学检查', test):
            label = '未做细菌学和组织学检查'
        else:
            continue
        changed = True
        text = text[:match.start()] + label + text[match.end():]
    if not changed:
        return None
    return re.sub(r'[,\s]+', '', text)


def binary_result_key(value):
    """仅规范化显式二元结果（阳性/阴性），保留名称其余部分。

    Args:
        value: 原始名称文本。

    Returns:
        规范化后的文本；无显式阳性/阴性匹配时返回 None。
    """
    text = normalize(value)
    matches = [
        (match, test, state)
        for match, test, state in _matches(text)
        if state in ('positive', 'negative')
    ]
    for match, test, state in reversed(matches):
        label = '阳性' if state == 'positive' else '阴性'
        text = text[:match.start()] + test + label + text[match.end():]
    return text if matches else None


def _states(value):
    """提取文本中各检验项目对应的结果状态集合。"""
    states = {}
    for _, test, state in _matches(normalize(value or '')):
        test = test.replace('痰液培养', '痰培养').removesuffix('检查') or '检查'
        # 联合检查明确「未做」时，拆分到每个子方法；但对联合阳性/阴性不做拆分推断
        methods = re.split(r'和|或|及|与', test) if state == 'not_done' else [test]
        for method in methods:
            states.setdefault(method, set()).add(state)
    return states


def result_conflicts(source, candidate):
    """判断原文与候选名称在相同检验项目上是否存在显式结果冲突。

    Args:
        source: 原文片段。
        candidate: 候选临床名称。

    Returns:
        True 表示存在冲突（应拒绝该候选），False 表示无显式冲突。
    """
    left, right = _states(source), _states(candidate)
    if any(
        len(left[test]) == len(right[test]) == 1 and left[test] != right[test]
        for test in left.keys() & right.keys()
    ):
        return True

    # 已有明确痰培养/镜检/涂片阴阳性结果时，与「未做细菌学检查」互斥
    def culture_vs_unperformed(result, unperformed):
        return unperformed.get('细菌学') == {'not_done'} and any(
            result.get(test) in ({'positive'}, {'negative'})
            for test in ('痰培养', '痰镜检', '痰涂片')
        )

    return culture_vs_unperformed(left, right) or culture_vs_unperformed(right, left)


def result_not_preserved(source, term):
    """检查规范化改写是否丢失或篡改了原文中已识别的检验结果。

    Args:
        source: 原始文本。
        term: 改写后的术语。

    Returns:
        True 表示结果状态未完整保留。
    """
    return _states(source) != _states(term)
