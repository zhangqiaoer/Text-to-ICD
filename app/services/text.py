"""临床文本规范化、目标分段、相邻片段组合、相似度计算与证据连续性校验工具。"""

import re
import unicodedata
from itertools import islice, product
from app.models.schemas import Target

CONTEXT = re.compile(r'否认|未见|排除|无.{0,4}(?:病|癌|术|症)|疑似|考虑|待排|可能|既往|病史|术后|未行|拟行|计划|不伴')


def normalize(text):
    text=unicodedata.normalize('NFKC',text).replace('\r\n','\n').replace('\r','\n')
    return re.sub(r'[ \t\u3000]+',' ',text).strip()


# Observed classification numbers span 0–VII. NFKC folds Roman glyphs to ASCII.
_NUMBER_VARIANTS = (
    ('0', '零', '〇'),
    ('1', '一', 'I', '壹'),
    ('2', '二', '两', 'II', '贰'),
    ('3', '三', 'III', '叁'),
    ('4', '四', 'IV'),
    ('5', '五', 'V'),
    ('6', '六', 'VI'),
    ('7', '七', 'VII'),
)
_NUMBER_KEYS = {alias: forms[0] for forms in _NUMBER_VARIANTS for alias in forms}
_NUMBER_TOKEN = re.compile(
    r'(?<![A-Za-z0-9.\-~至零〇一二两三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾])('
    + '|'.join(sorted(_NUMBER_KEYS, key=lambda alias: (-len(alias), alias)))
    + r')[ \t]*(?=[型级期度])'
)


def numeric_name_key(text):
    return _NUMBER_TOKEN.sub(lambda match: _NUMBER_KEYS[match[1]], normalize(text))


def numeric_query_variants(text):
    """Generate explicit spellings for supported classification numbers."""
    normalized = normalize(text)
    matches = list(_NUMBER_TOKEN.finditer(normalized))
    if not matches:
        return []
    values = [int(_NUMBER_KEYS[match[1]]) for match in matches]

    def render(replacements):
        parts = []
        start = 0
        for match, replacement in zip(matches, replacements):
            parts.extend((normalized[start:match.start()], replacement))
            start = match.end()
        parts.append(normalized[start:])
        return ''.join(parts)

    chinese = '零一二三四五六七'
    roman = ('0', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII')
    glyphs = '0ⅠⅡⅢⅣⅤⅥⅦ'
    outputs = {}
    for style in ('01234567', chinese, glyphs, roman):
        outputs[render(style[value] for value in values)] = None
    choices = [tuple(dict.fromkeys((*_NUMBER_VARIANTS[value], glyphs[value]))) for value in values]
    # The equivalence index covers combinations beyond the explicit query budget.
    for combination in islice(product(*choices), 64):
        outputs[render(combination)] = None
    return list(outputs)


# Markdown escape backslashes before punctuation (e.g. \[) are not term characters.
_ESCAPE = re.compile(r'\\(?![A-Za-z0-9\u4e00-\u9fff])')
_WORD = re.compile(r'[A-Za-z0-9\u4e00-\u9fff]')


def evidence_key(value):
    """Comparison form tolerant to markdown escapes and bracket width."""
    return _ESCAPE.sub('', unicodedata.normalize('NFKC', value))


def _evidence_map(text):
    key, index, i = [], [], 0
    while i < len(text):
        ch = text[i]
        if ch == '\\' and i + 1 < len(text) and not _WORD.match(text[i + 1]):
            i += 1
            continue
        for c in unicodedata.normalize('NFKC', ch):
            key.append(c)
            index.append(i)
        i += 1
    return ''.join(key), index


def evidence_span(text, term):
    """Return the raw-text span matching term under evidence_key, else None."""
    k = evidence_key(term)
    if not k:
        return None
    key, index = _evidence_map(text)
    pattern = r'[ \t]+'.join(re.escape(part) for part in k.split(' '))
    match = re.search(pattern, key)
    if match is None:
        return None
    return text[index[match.start()]:index[match.end() - 1] + 1]


_BRACKETS = dict(zip('(（[［【{', ')）]］】}'))
_JOINING_SYMBOLS = frozenset("-－+＋/／\\")


def _bracket_mask(text):
    """Mask bracket spans without changing offsets into the original text."""
    stack = []
    result = []
    for char in text:
        if char in _BRACKETS:
            stack.append(_BRACKETS[char])
            result.append('\0')
        elif stack:
            result.append('\0')
            if char == stack[-1]:
                stack.pop()
        else:
            result.append(char)
    return ''.join(result)


def _outside_parts(text, separators, whitespace=False):
    parts = []
    start = 0
    mask = _bracket_mask(text)
    number_spaces = {i for match in _NUMBER_TOKEN.finditer(mask)
                     for i in range(match.end(1), match.end())} if whitespace else set()
    for i, char in enumerate(mask):
        if i in number_spaces:
            continue
        if whitespace and char.isspace():
            left, right = text[:i].rstrip(), text[i+1:].lstrip()
            if (left and left[-1] in _JOINING_SYMBOLS) or (right and right[0] in _JOINING_SYMBOLS):
                continue
        if char in separators or (whitespace and char.isspace()):
            if text[start:i].strip():
                parts.append(text[start:i].strip())
            start = i + 1
    if text[start:].strip():
        parts.append(text[start:].strip())
    return parts


def candidate_ranges(text):
    mask = _bracket_mask(text)
    # List markers may follow Chinese/ASCII punctuation, not only whitespace.
    # Keep decimal measurements/codes such as 1.5cm and 51.2300 intact.
    def replace_marker(match):
        prefix = match[1]
        if prefix and mask[match.start()] == '\0':
            return match[0]
        return prefix + '\n'

    marked = re.sub(r'(^|[\s；;。])(?:\d+[.．](?!\d)|\d+[、)]|[一二三四五六七八九十]+[、)]|\(\d+\))[ \t\u3000]*',
                    replace_marker, text)
    return _outside_parts(marked, '\n;；。')


_LIBRARY_PUNCTUATION = frozenset("，、,()（）[]［］-－+＋/\\\\'“”%~.;；·:<>?")
_LIST_MARKER = re.compile(r'^(?:(?:[•●○◦▪▫‣⁃∙■◆►▶])\s*|[-*+]\s+)')


def _mask_retrieval_punctuation(text):
    """Replace formatting symbols with spaces and preserve source offsets."""
    marker = _LIST_MARKER.match(text)
    marker_end = marker.end() if marker else 0
    mask = _bracket_mask(text)
    return ''.join(
        ' ' if i < marker_end or (
            mask[i] != chr(0) and unicodedata.category(char)[0] in 'PS'
            and char not in _LIBRARY_PUNCTUATION
        ) else char
        for i, char in enumerate(text)
    )


def clean_retrieval_text(text):
    return re.sub(r'[ \t]+', ' ', _mask_retrieval_punctuation(text.strip())).strip()


def _complete_term(value):
    # Bracket contents remain attached to the target; ignore trailing brackets
    # only for completeness checking, not in the emitted original text.
    base=_bracket_mask(value).replace('\0','').strip()
    if re.search(r'伴|合并|由于|继发|并发|考虑|诊断|患者|为|建议|\s',base):return False
    return bool(re.search(r'(?:病|炎|症|瘤|癌|梗死|不全|结石|溃疡|血压|贫血|造影|内镜检查|综合征|感染|结核|积液|水肿|征|液|术)$',base) or
                re.fullmatch(r'(?:[A-Z][0-9]{2}(?:\.[0-9A-Za-z.*+]+)?|[0-9]{2,3}\.[0-9A-Za-z.*+]+)',base))


_WEAK_SEPARATORS = '、,，及与和'
_RELATION_HEAD = re.compile(r'^(?:伴|并发|合并|由于|继发)')


def _numeric_qualifier(text):
    return re.fullmatch(r'[0-9]+\s*[型级期度]', numeric_name_key(text)) is not None


def incomplete_recall_queries(text):
    """Provide extra search views for incomplete pieces inside a merged target."""
    fragments = _outside_parts(text, _WEAK_SEPARATORS, whitespace=True)
    if len(fragments) < 2 or not any(map(_complete_term, fragments)):
        return []
    return list(dict.fromkeys(
        part for part in fragments
        if not _complete_term(part) and not _numeric_qualifier(part)
        and not _RELATION_HEAD.match(part) and _WORD.search(part)
    ))


def medical_ranges(text):
    """Return each target range and its bounded neighboring query ranges."""
    fragments = _outside_parts(text, _WEAK_SEPARATORS, whitespace=True)
    if len(fragments) < 2:
        return [(0, len(text), [])]

    state_head = re.compile(r'^(?:否认|未见|排除|疑似|考虑|待排|可能|既往|拟行|未行|计划)')
    has_context = CONTEXT.search(_bracket_mask(text))

    ranges = []
    gaps = []
    pending = None
    offset = 0
    gap_end = None
    for fragment in fragments:
        start = text.index(fragment, offset)
        end = start + len(fragment)
        offset = end
        core = state_head.sub('', fragment).strip() if has_context else fragment
        if fragment.startswith('既往'):
            core = re.sub(r'(?:病史|史)$', '', core)
        if _complete_term(core):
            if ranges and pending is not None:
                gaps.append((len(ranges) - 1, pending, gap_end))
            ranges.append([pending if not ranges and pending is not None else start, end])
            pending = None
        elif ranges and pending is None and (
            _RELATION_HEAD.match(fragment)
            or _numeric_qualifier(fragment)
        ):
            ranges[-1][1] = end
        else:
            if pending is None:
                pending = start
            gap_end = end

    if len(ranges) < 2:
        return [(0, len(text), [])]
    if pending is not None:
        ranges[-1][1] = offset

    contexts = [[] for _ in ranges]
    for left, gap_start, gap_end in gaps:
        contexts[left].append((ranges[left][0], gap_end))
        contexts[left + 1].append((gap_start, ranges[left + 1][1]))
    return [(start, end, queries) for (start, end), queries in zip(ranges, contexts)]


def split_targets(text,kind,original_text=None):
    output=[]
    for sentence in candidate_ranges(text):
        cleaned = _mask_retrieval_punctuation(sentence)
        container = cleaned.strip()
        offset = len(cleaned) - len(cleaned.lstrip())
        parts = medical_ranges(container)
        contexts = CONTEXT.search(_bracket_mask(sentence)) and len(parts)>1
        separate_states = all(re.match(
            r'^(?:否认|未见|排除|疑似|考虑|待排|可能|既往|拟行|未行|计划)',container[start:end]
        ) for start, end, _ in parts)
        for i, (start, end, queries) in enumerate(parts):
            term = clean_retrieval_text(container[start:end])
            if not term:
                continue
            left = min([start, *(a for a, _ in queries)])
            right = max([end, *(b for _, b in queries)])
            raw_part = sentence[0 if i == 0 else left+offset:len(sentence) if i == len(parts)-1 else right+offset]
            source = evidence_span(original_text, raw_part) if original_text is not None else None
            inferred='procedure' if re.search(r'切除|缝合|置换|穿刺|造口|消融|手术|术$|植入|成形|造影',_bracket_mask(term).replace(chr(0),'')) else 'disease'
            output.append(Target(text=term, source_span=source,
                                 scope_text=sentence if contexts and not separate_states else None,
                                 context_queries=tuple(clean_retrieval_text(container[a:b]) for a,b in queries),
                                 coding_type=inferred if kind=='auto' else kind))
    return output


def relation_queries(text, is_known=None):
    # Retrieval views only; components are not independent confirmed diagnoses.
    tokens=re.compile(r'继发于|伴有|合并|并发|由于|继发|伴')
    outside = _bracket_mask(text)
    positions = [m for m in tokens.finditer(outside)
                 if m.start() == 0 or outside[m.start()-1] != '不']
    if not positions:return [text]
    components=[];start=0
    for m in positions:
        components.append(text[start:m.start()].strip());start=m.end()
    components.append(text[start:].strip())
    if not all(_complete_term(v) or (is_known and is_known(v)) for v in components):return [text]
    return list(dict.fromkeys([text]+components))
