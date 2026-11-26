"""Extension point for local coding policies; conservative default fact checks."""

def review_reasons(text,candidate):
    reasons=[]
    if candidate and candidate.get('conflict'): reasons.append('临床编码存在数据冲突')
    return reasons
