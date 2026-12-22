"""本地编码策略扩展点；默认提供保守的数据冲突检查。"""


def review_reasons(text, candidate):
    """根据本地策略返回候选记录需要人工审核的原因列表。

    Args:
        text: 原始临床文本（预留给后续本地规则扩展）。
        candidate: 候选映射字典。

    Returns:
        审核原因字符串列表。
    """
    reasons = []
    if candidate and candidate.get('conflict'):
        reasons.append('临床编码存在数据冲突')
    return reasons
