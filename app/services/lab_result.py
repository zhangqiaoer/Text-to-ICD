"""Conservative lab-result equivalence for smart coding, not clinical inference."""
import re

from app.services.text import normalize

# Restrict symbols to an immediately adjacent, identifiable test name. Bare
# +/- and graded results such as (++) are not synonyms for a binary result.
_METHOD = r'(?:细菌学|组织病理学|组织学|病原学|病理学|病理)'
_TEST = (rf'(?:痰(?:液)?(?:培养|镜检|涂片(?:检查)?)|(?:血|尿|粪便|组织|细菌|真菌|分泌物)培养|'
         rf'{_METHOD}(?:(?:和|或|及|与){_METHOD})?(?:检查)?|'
         r'培养|涂片(?:检查)?|核酸(?:检测|检查)?|抗体(?:检测|检查)?|抗原(?:检测|检查)?|检测|检查|试验)')
_STATUS = re.compile(rf'(?P<before>未做|未行|未进行|没有做)\s*(?P<unperformed>{_TEST})|(?P<test>{_TEST})\s*(?:结果\s*)?[: ,]*\s*(?P<state>阳性|阴性|\(\s*[+\-−]\s*\)|未证实|(?:都|均)?(?:没做|未做|未行|未进行))')
_AMBIGUOUS_PREFIX = re.compile(r'(?:非|不呈|未见|不是|疑似|可能|曾|既往)\s*$')


def _matches(text):
    for match in _STATUS.finditer(text):
        # e.g. “未见痰培养阳性” is not a positive test assertion.
        if _AMBIGUOUS_PREFIX.search(text[:match.start()]):
            continue
        suffix = text[match.end():]
        if suffix.startswith(('结果待定', '待定', '待排', '待确认', '不详', '或阴性', '或阳性', '率')):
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
    """Auxiliary whole-name lookup key; never used to alter a library record."""
    text = normalize(value)
    matches = list(_matches(text))
    if not any(state in ('positive', 'negative') for _, _, state in matches):
        return None
    for match, test, state in reversed(matches):
        if state in ('positive', 'negative'):
            text = text[:match.start()] + test + ('阳性' if state == 'positive' else '阴性') + text[match.end():]
    return re.sub(r'[,\s]+', '', text)


def result_queries(*values):
    """Generate text and symbol retrieval views only for explicit binary results."""
    queries = {}
    for value in filter(None, values):
        form = normalize(value)
        queries.setdefault(form, None)
        matches = list(_matches(form))
        for symbolic in (False, True):
            variant = form
            for match, test, state in reversed(matches):
                if state not in ('positive', 'negative'):
                    continue
                label = ('(+)' if symbolic else '阳性') if state == 'positive' else ('(-)' if symbolic else '阴性')
                variant = variant[:match.start()] + test + label + variant[match.end():]
            queries.setdefault(variant, None)
    return list(queries)


def _states(value):
    states = {}
    for _, test, state in _matches(normalize(value or '')):
        test = test.replace('痰液培养', '痰培养').removesuffix('检查') or '检查'
        # An explicitly unperformed combined check supplies the status of each
        # named method. Do not infer this for a positive/negative combined result.
        methods = re.split(r'和|或|及|与', test) if state == 'not_done' else [test]
        for method in methods:
            states.setdefault(method, set()).add(state)
    return states


def result_conflicts(source, candidate):
    """Reject differing explicit results for the same test; don't infer a result."""
    left, right = _states(source), _states(candidate)
    if any(len(left[test]) == len(right[test]) == 1 and left[test] != right[test]
           for test in left.keys() & right.keys()):
        return True
    # A recorded sputum culture/smear result conflicts with a qualifier that
    # explicitly says bacteriological testing was not performed, and vice versa.
    def culture_vs_unperformed(result, unperformed):
        return unperformed.get('细菌学') == {'not_done'} and any(
            result.get(test) in ({'positive'}, {'negative'})
            for test in ('痰培养', '痰镜检', '痰涂片'))
    return culture_vs_unperformed(left, right) or culture_vs_unperformed(right, left)


def result_not_preserved(source, term):
    """Don't use a normalized rewrite that drops or changes a recognized result."""
    left, right = _states(source), _states(term)
    return left != right
