import pytest
from app.services.text import normalize,split_targets

@pytest.mark.parametrize('text,expected',[
 ('糖尿病；高血压',['糖尿病','高血压']),
 ('糖尿病\n高血压',['糖尿病','高血压']),
 ('1.糖尿病 2.高血压',['糖尿病','高血压']),
 ('1、糖尿病 2)高血压',['糖尿病','高血压']),
 ('诊断糖尿病。拟行手术。',['诊断糖尿病','拟行手术']),
 ('糖尿病、高血压',['糖尿病','高血压']),
 ('糖尿病，高血压',['糖尿病','高血压']),
 ('胃、十二指肠溃疡',['胃、十二指肠溃疡']),
 ('高血压病3级（极高危）',['高血压病3级(极高危)']),
 ('高血压病（3级，极高危）；糖尿病',['高血压病(3级,极高危)','糖尿病']),
 ('2型糖尿病 肠胃炎',['2型糖尿病','肠胃炎']),
 ('糖尿病，伴肾脏并发症',['糖尿病,伴肾脏并发症']),
 ('否认糖尿病，高血压',['否认糖尿病','高血压']),
 ('I10.x09；51.2300',['I10.x09','51.2300']),
 ('肿瘤（1.分型，2.分期）',['肿瘤(1.分型,2.分期)']),
 ('1.肾病综合征 膜性肾病；2.肺部感染；3.多浆膜腔积液；4.肝囊肿；5.低蛋白血症；6.高脂血症',['肾病综合征','膜性肾病','肺部感染','多浆膜腔积液','肝囊肿','低蛋白血症','高脂血症']),
])
def test_conservative_target_ranges(text,expected):
 assert [t.text for t in split_targets(normalize(text),'auto')]==expected


def test_incomplete_fragments_do_not_block_independent_targets():
    text = normalize('糖尿病、胃、十二指肠溃疡、高血压；结核性肺炎，痰培养阳性')
    assert [target.text for target in split_targets(text, 'auto')] == [
        '糖尿病', '十二指肠溃疡', '高血压', '结核性肺炎,痰培养阳性',
    ]



@pytest.mark.parametrize('qualifier', ['3级', 'Ⅱ 期', '二型', '4度'])
def test_standalone_numeric_qualifier_follows_previous_target(qualifier):
    text = normalize(f'高血压病、{qualifier}、糖尿病')
    assert [target.text for target in split_targets(text, 'auto')] == [
        normalize(f'高血压病、{qualifier}'), '糖尿病',
    ]


def test_retrieval_cleaning_keeps_raw_bulleted_evidence_and_bracket_contents():
    raw = '• 糖尿病；● 伤寒\\[分型！；复发\\]；- 《高血压》'
    targets = split_targets(normalize(raw), 'auto', raw)
    assert [target.text for target in targets] == [
        '糖尿病', r'伤寒\[分型!；复发\]'.replace('；', ';'), '高血压',
    ]
    assert [target.source_span for target in targets] == raw.split('；', 1)[:1] + [
        r'● 伤寒\[分型！；复发\]', '- 《高血压》',
    ]



def test_incomplete_parts_are_recall_views_but_numeric_qualifiers_are_not():
    from app.services.text import incomplete_recall_queries
    text = normalize('糖尿病、胃、十二指肠溃疡、甲减、高血压、3级')
    targets = split_targets(text, 'auto')
    assert [target.text for target in targets] == [
        '糖尿病', '十二指肠溃疡', '高血压、3级',
    ]
    assert [target.context_queries for target in targets] == [
        ('糖尿病、胃',),
        ('胃、十二指肠溃疡', '十二指肠溃疡、甲减'),
        ('甲减、高血压、3级',),
    ]
    assert incomplete_recall_queries(normalize('高血压、Ⅱ 级')) == []


@pytest.mark.parametrize('middle', [
    '未做细菌学和组织学检查',
    '细菌学和组织学检查都没做',
    '尚无细菌学或组织学检查结果',
])
def test_uncertain_middle_context_is_available_to_both_adjacent_targets(middle):
    raw = f'肺结核，{middle}，糖尿病'
    left, right = split_targets(normalize(raw), 'auto', raw)
    assert (left.text, right.text) == ('肺结核', '糖尿病')
    assert left.source_span == f'肺结核，{middle}'
    assert right.source_span == f'{middle}，糖尿病'
    assert left.context_queries == (normalize(left.source_span),)
    assert right.context_queries == (normalize(right.source_span),)
