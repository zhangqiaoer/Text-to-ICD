import pytest
from app.services.text import normalize,split_targets
from app.models.schemas import CodingRequest
from app.services.coding import CodingService
from app.core.errors import ServiceError

@pytest.mark.parametrize('text,expected',[
 ('(1) E11.9\r\n(2) I10',['E11.9','I10']),
 ('E11.9、I10',['E11.9','I10']),
 ('糖尿病及高血压病',['糖尿病','高血压病']),
 ('糖尿病与高血压病',['糖尿病','高血压病']),
 ('胃及十二指肠溃疡',['胃及十二指肠溃疡']),
 ('1.5cm肺结节',['1.5cm肺结节']),
 ('高血压病Ⅲ级　（极高危）',['高血压病III级 (极高危)']),
])
def test_phase12_ranges(text,expected):
 assert [t.text for t in split_targets(normalize(text),'auto')]==expected

def test_known_whole_name_protected():
 text='糖尿病及高血压病'
 assert [t.text for t in split_targets(text,'disease',is_known=lambda s:s==text)]==[text]

@pytest.mark.parametrize('text',['；，。','1.\n2.','(1)\n(2)'])
def test_no_medical_target_rejected(settings,repo,text):
 class Never:
  def search(self,*args):raise AssertionError('must reject before retrieval')
 with pytest.raises(ServiceError) as e:
  CodingService(settings,repo,Never(),None).run(CodingRequest(text=text))
 assert e.value.code=='no_valid_target'
