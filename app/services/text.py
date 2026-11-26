import re
import unicodedata
from app.models.schemas import Target

CONTEXT = re.compile(r'否认|未见|排除|无.{0,4}(?:病|癌|术|症)|疑似|考虑|待排|可能|既往|病史|术后|未行|拟行|计划|不伴')


def normalize(text):
    text=unicodedata.normalize('NFKC',text).replace('\r\n','\n').replace('\r','\n')
    return re.sub(r'[ \t\u3000]+',' ',text).strip()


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


def _outside_parts(text, separators, whitespace=False):
    """Return possible ranges; punctuation inside brackets is always retained."""
    matching={')':'(', '）':'（', ']':'[', '】':'【', '}':'{'}
    opens=set(matching.values());stack=[];parts=[];start=0
    for i,char in enumerate(text):
        if char in opens: stack.append(char)
        elif char in matching:
            if stack and stack[-1]==matching[char]:stack.pop()
        elif not stack and (char in separators or (whitespace and char.isspace())):
            if text[start:i].strip():parts.append(text[start:i].strip())
            start=i+1
    if text[start:].strip():parts.append(text[start:].strip())
    return parts


def candidate_ranges(text):
    # Numbering is recognized outside brackets; decimal codes such as 51.2300
    # and I10.x09 must not be treated as list markers.
    outside=set();depth=0
    for i,c in enumerate(text):
        if c in '(（[【{':depth+=1
        elif c in ')）]】}':depth=max(0,depth-1)
        elif depth==0:outside.add(i)
    # List markers may follow Chinese/ASCII punctuation, not only whitespace.
    # Keep decimal measurements/codes such as 1.5cm and 51.2300 intact.
    marked=re.sub(r'(^|[\s；;。])(?:\d+[.．](?!\d)|\d+[、)]|[一二三四五六七八九十]+[、)]|\(\d+\))[ \t\u3000]*',
                  lambda m:'\n' if m.start()==0 or m[1] else m[1]+'\n',text)
    return _outside_parts(marked, '\n;；。')


def _complete_term(value):
    # Bracket contents remain attached to the target; ignore trailing brackets
    # only for completeness checking, not in the emitted original text.
    base=re.sub(r'(?:\([^()]*\)|（[^（）]*）)\s*$','',value).strip()
    if re.search(r'伴|合并|由于|继发|并发|考虑|诊断|患者|为|建议|\s',base):return False
    return bool(re.search(r'(?:病|炎|症|瘤|癌|梗死|不全|结石|溃疡|血压|贫血|造影|内镜检查|综合征|感染|积液|水肿|征|液|术)$',base) or
                re.fullmatch(r'(?:[A-Z][0-9]{2}(?:\.[0-9A-Za-z.*+]+)?|[0-9]{2,3}\.[0-9A-Za-z.*+]+)',base))


def medical_ranges(text, is_known=None):
    """Conservatively divide a range only when every part is a complete term."""
    if is_known and is_known(text):return [text]
    fragments=_outside_parts(text, '、,，及与和', whitespace=True)
    complete=lambda v: bool(is_known and is_known(v)) or _complete_term(v)
    # Explicit state heads delimit independent scopes, without dropping their text.
    state_head=re.compile(r'^(?:否认|未见|排除|疑似|考虑|待排|可能|既往|拟行|未行|计划)')
    def state_term(value):
        core=state_head.sub('',value).strip()
        core=re.sub(r'(?:病史|史)$','',core) if value.startswith('既往') else core
        return complete(core)
    if CONTEXT.search(text):
        if len(fragments)>1 and all(state_term(v) for v in fragments):
            return fragments
        return [text]
    if len(fragments)>1 and all(complete(v) for v in fragments):return fragments
    return [text]


def split_targets(text,kind,is_known=None):
    output=[]
    for sentence in candidate_ranges(text):
        parts=medical_ranges(sentence,is_known)
        for part in parts:
            inferred='procedure' if re.search(r'切除|缝合|置换|穿刺|造口|消融|手术|术$|植入|成形|造影',part) else 'disease'
            ambiguous_scope=CONTEXT.search(sentence) and len(parts)>1 and not all(re.match(r'^(?:否认|未见|排除|疑似|考虑|待排|可能|既往|拟行|未行|计划)',v) for v in parts)
            output.append(Target(text=part,scope_text=sentence if ambiguous_scope else None,coding_type=inferred if kind=='auto' else kind))
    return output


def relation_queries(text, is_known=None):
    # Retrieval views only; components are not independent confirmed diagnoses.
    tokens=re.compile(r'继发于|伴有|合并|并发|由于|继发|伴')
    stack=[];positions=[]
    for m in tokens.finditer(text):
        prefix=text[:m.start()]
        depth=sum(prefix.count(c) for c in '(（[【{')-sum(prefix.count(c) for c in ')）]】}')
        if depth==0 and not (m.start()>0 and text[m.start()-1]=='不'):
            positions.append(m)
    if not positions:return [text]
    components=[];start=0
    for m in positions:
        components.append(text[start:m.start()].strip());start=m.end()
    components.append(text[start:].strip())
    complete=lambda value: bool(value) and (bool(is_known and is_known(value)) or _complete_term(value))
    if not all(complete(v) for v in components):return [text]
    return list(dict.fromkeys([text]+components))
